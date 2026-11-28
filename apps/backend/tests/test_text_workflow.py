"""作用：验证文本 Agent 路由、订单事实约束及断点恢复，无付费调用。"""

import json

import httpx
import pytest
from langgraph.checkpoint.memory import InMemorySaver
from test_provider import config, response

from support_agent.agents.text_workflow import build_text_graph
from support_agent.providers.text import TextClient


def invoke(message="查询物流", order_id="DEMO-1001", client=None, saver=None, lookup=None):
    """功能：执行隔离图。输入：消息/订单/依赖。输出：最终状态。"""
    graph = build_text_graph(saver or InMemorySaver(), client=client, lookup=lookup or orders)
    return graph.invoke(
        {"message": message, "order_id": order_id}, {"configurable": {"thread_id": "synthetic"}}
    )


def orders(order_id):
    """功能：提供固定合成订单。输入：订单号。输出：物流事实或 None。"""
    return {"order_id": order_id, "shipment_status": "delayed"} if order_id == "DEMO-1001" else None


@pytest.mark.parametrize(
    "message,order_id,intent,status,action",
    [
        ("我的快递还没到", "DEMO-1001", "logistics", "resolved", "explain_logistics"),
        ("帮我退款", "DEMO-1001", "refund", "awaiting_agent", "handoff"),
        ("需要退货", "DEMO-1001", "return", "awaiting_agent", "handoff"),
        ("杯子破损要退款", "DEMO-1001", "damage", "awaiting_agent", "handoff"),
        ("查询物流", None, "logistics", "waiting_customer", "ask_customer"),
        ("查询物流", "UNKNOWN", "logistics", "waiting_customer", "ask_customer"),
        ("你好", "DEMO-1001", "other", "waiting_customer", "ask_customer"),
    ],
)
def test_mock_routes_are_explicit_and_safe(message, order_id, intent, status, action):
    """功能：防止错误自动处置/错误状态。输入：表驱动案例。输出：None。"""
    result = invoke(message, order_id)
    assert result["mode"] == "mock"
    assert result["intent"] == intent
    assert result["ticket_status"] == status
    assert result["action"] == action
    assert "模拟" in result["reply"]
    assert result["steps"] == ["classify", "lookup_order", "recommend", "reply"]


def test_model_extracted_order_must_exist_in_customer_message():
    """功能：阻止幻觉订单查库。输入：无。输出：None。"""
    outputs = iter(
        [
            '{"intent":"logistics","order_id":"DEMO-1001","needs_details":false}',
            '{"action":"ask_customer","reason":"请补充订单"}',
            '{"reply":"请补充订单号"}',
        ]
    )
    calls = []

    def lookup(order_id):
        """功能：记录是否调用订单工具。输入：订单号。输出：订单事实。"""
        calls.append(order_id)
        return orders(order_id)

    client = TextClient(config(), transport=httpx.MockTransport(lambda _: response(next(outputs))))
    result = invoke("物流一直没更新", None, client, lookup=lookup)
    assert calls == []
    assert result["order_id"] is None
    assert result["ticket_status"] == "waiting_customer"
    assert result["mode"] == "openai_compatible"
    assert len(result["model_calls"]) == 3


def test_extracted_order_and_forbidden_recommendation_are_guarded():
    """功能：允许输入中的订单并阻止模型越权建议。输入：无。输出：None。"""
    outputs = iter(
        [
            '{"intent":"refund","order_id":"DEMO-1001","needs_details":false}',
            '{"action":"explain_logistics","reason":"已完成退款"}',
            '{"reply":"已退款100元"}',
        ]
    )
    client = TextClient(config(), transport=httpx.MockTransport(lambda _: response(next(outputs))))
    result = invoke("订单 DEMO-1001 想退款", None, client)
    assert result["order_id"] == "DEMO-1001"
    assert result["action"] == "handoff"
    assert result["ticket_status"] == "awaiting_agent"
    assert "已退款" not in result["reply"]
    assert result["reply_guarded"] is True


def test_pending_checkpoint_resumes_without_repeating_completed_model_calls():
    """功能：防止失败恢复重跑已保存的模型节点。输入：无。输出：None。"""
    outputs = iter(
        [
            response('{"intent":"logistics","order_id":null,"needs_details":false}'),
            httpx.Response(401),
            response('{"action":"explain_logistics","reason":"运输延迟"}'),
            response('{"reply":"合成订单处于运输延迟，请稍后查询。"}'),
        ]
    )
    client = TextClient(config(), transport=httpx.MockTransport(lambda _: next(outputs)))
    saver = InMemorySaver()
    graph = build_text_graph(saver, client=client, lookup=orders)
    run_config = {"configurable": {"thread_id": "resume"}}
    with pytest.raises(Exception, match="model_auth_failed"):
        graph.invoke({"message": "查询物流", "order_id": "DEMO-1001"}, run_config)
    result = graph.invoke(None, run_config)
    assert result["ticket_status"] == "resolved"
    assert [m["stage"] for m in client.metrics] == ["classify", "recommend", "recommend", "reply"]


@pytest.mark.parametrize("message", ["订单 DEMO-10010 查询物流", "订单 XDEMO-1001 查询物流"])
def test_model_order_must_match_complete_identifier(message):
    """功能：阻止订单子串绕过。输入：包含相似编号的消息。输出：None。"""
    outputs = iter(
        [
            '{"intent":"logistics","order_id":"DEMO-1001","needs_details":false}',
            '{"action":"ask_customer","reason":"请补充订单"}',
            '{"reply":"请补充订单号"}',
        ]
    )
    calls = []
    client = TextClient(config(), transport=httpx.MockTransport(lambda _: response(next(outputs))))
    result = invoke(message, None, client, lookup=lambda order: calls.append(order))
    assert calls == []
    assert result["ticket_status"] == "waiting_customer"


def test_contradictory_draft_is_never_shown():
    """功能：防止草稿同时含正确关键词与虚假事实。输入：无。输出：None。"""
    outputs = iter(
        [
            '{"intent":"logistics","order_id":null,"needs_details":false}',
            '{"action":"explain_logistics","reason":"包裹丢失，需要赔付"}',
            '{"reply":"虽然运输延迟，但包裹实际已经丢失。"}',
        ]
    )
    client = TextClient(config(), transport=httpx.MockTransport(lambda _: response(next(outputs))))
    result = invoke("查询物流", "DEMO-1001", client)
    assert "丢失" not in result["reply"]
    assert "丢失" not in result["reason"]
    assert result["reply_guarded"]


def test_classification_receives_confirmed_order_context():
    """功能：防止真实分类在正文缺号时忽略表单已知订单。输入：无。输出：None。"""
    bodies = []
    outputs = iter(
        [
            '{"intent":"logistics","order_id":null,"needs_details":false}',
            '{"action":"explain_logistics","reason":"仅解释已查询的合成物流状态。"}',
            '{"reply":"运输延迟"}',
        ]
    )

    def serve(request):
        """功能：记录模型接收的业务上下文。输入：HTTP 请求。输出：固定模型响应。"""
        bodies.append(json.loads(json.loads(request.content)["messages"][1]["content"]))
        return response(next(outputs))

    invoke(client=TextClient(config(), transport=httpx.MockTransport(serve)))
    assert bodies[0]["known_order_id"] == "DEMO-1001"
