"""作用：锁定 P1 审查发现的订单来源、业务路由、失败恢复和旧会话回归。"""

from uuid import uuid4

import httpx
import pytest
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import select
from test_provider import config, response

from support_agent.agents.text_workflow import build_text_graph
from support_agent.domain.models import OutboxEvent, Run, Ticket, TicketMessage
from support_agent.providers.text import ModelError, TextClient
from support_agent.services.tickets import add_message, create_ticket
from support_agent.tasks.execution import execute_run, record_failure


def test_null_model_order_cannot_hide_conflicting_customer_identifier():
    """功能：独立校验正文中的订单冲突。输入：无。输出：None。"""
    outputs = iter(
        [
            '{"intent":"logistics","order_id":null,"needs_details":false}',
            '{"action":"ask_customer","reason":"订单或问题信息不足，需要客户确认。"}',
            '{"reply":"请核对订单"}',
        ]
    )
    client = TextClient(config(), transport=httpx.MockTransport(lambda _: response(next(outputs))))
    looked_up = []
    result = build_text_graph(InMemorySaver(), client=client, lookup=looked_up.append).invoke(
        {"message": "查 DEMO-1002 的物流", "order_id": "DEMO-1001"},
        {"configurable": {"thread_id": "conflict"}},
    )
    assert result["order_conflict"] is True
    assert result["ticket_status"] == "waiting_customer"
    assert looked_up == []


@pytest.mark.parametrize("real", [False, True])
@pytest.mark.parametrize(
    "message,status",
    [
        ("DEMO-1002", "waiting_customer"),
        ("物流显示已签收，但我没收到包裹", "awaiting_agent"),
    ],
)
def test_missing_question_and_disputed_delivery_never_resolve(message, status, real):
    """功能：约束模拟及真实分类后的安全路由。输入：消息/预期状态/模式。输出：None。"""
    outputs = iter(
        [
            '{"intent":"'
            + ("other" if message == "DEMO-1002" else "logistics")
            + '","order_id":null,"needs_details":false}',
            '{"action":"explain_logistics","reason":"仅解释物流"}',
            '{"reply":"已签收"}',
        ]
    )
    client = (
        TextClient(config(), transport=httpx.MockTransport(lambda _: response(next(outputs))))
        if real
        else None
    )
    result = build_text_graph(
        InMemorySaver(), client=client, lookup=lambda _: {"shipment_status": "delivered"}
    ).invoke(
        {"message": message, "order_id": "DEMO-1002"},
        {"configurable": {"thread_id": "routing"}},
    )
    assert result["ticket_status"] == status


def test_completed_checkpoint_can_commit_after_model_configuration_changes(factory):
    """功能：已完成图无需新模型即可提交业务结果。输入：factory。输出：None。"""
    with factory.begin() as session:
        ids = create_ticket(session, "查询物流", "DEMO-1001")
        run = session.get(Run, ids["run_id"])
        thread, data = run.thread_id, run.input_data
    saver = InMemorySaver()
    build_text_graph(saver, lookup=lambda _: {"shipment_status": "delayed"}).invoke(
        data, {"configurable": {"thread_id": thread}}
    )
    execute_run(ids["run_id"], factory, saver, settings=config())
    with factory() as session:
        assert session.get(Run, ids["run_id"]).status == "succeeded"


def test_terminal_failure_retains_precrash_metrics_and_releases_ticket(factory):
    """功能：失败终态保留旧节点费用并转人工，允许追问。输入：factory。输出：None。"""
    settings = config()
    with factory.begin() as session:
        ids = create_ticket(session, "查询物流", "DEMO-1001", settings)
        run = session.get(Run, ids["run_id"])
        thread, data = run.thread_id, run.input_data
    outputs = iter(
        [
            response('{"intent":"logistics","order_id":null,"needs_details":false}'),
            httpx.Response(401),
        ]
    )
    original = TextClient(settings, transport=httpx.MockTransport(lambda _: next(outputs)))
    saver = InMemorySaver()
    with pytest.raises(ModelError):
        build_text_graph(
            saver, client=original, lookup=lambda _: {"shipment_status": "delayed"}
        ).invoke(data, {"configurable": {"thread_id": thread}})
    # Simulate a killed worker: its in-memory failed-call metric cannot be recovered.
    for _ in range(3):
        client = TextClient(settings, transport=httpx.MockTransport(lambda _: httpx.Response(401)))
        with pytest.raises(ModelError) as failure:
            execute_run(ids["run_id"], factory, saver, settings=settings, client=client)
        record_failure(ids["run_id"], factory, "model_auth_failed", failure.value.call_metrics)
    with factory() as session:
        run = session.get(Run, ids["run_id"])
        assert [m["stage"] for m in run.metrics].count("classify") == 1
        assert len(run.metrics) == 4
        assert run.status == "failed"
        assert session.get(Ticket, ids["ticket_id"]).status == "awaiting_agent"
        assert session.scalar(select(OutboxEvent)).completed_at is not None
    with factory.begin() as session:
        add_message(session, ids["ticket_id"], "请再查询物流", None, str(uuid4()), settings)


def test_p0_history_remains_through_multiple_p1_followups(factory):
    """功能：旧工单初始问答在多次追问后仍可展示和作为输入。输入：factory。输出：None。"""
    with factory.begin() as session:
        ticket = Ticket(message="原始问题：查询物流", order_id="DEMO-1001")
        session.add(ticket)
        session.flush()
        run = Run(ticket_id=ticket.id, status="succeeded", result={"reply": "原始回复"})
        session.add(run)
        session.flush()
        ticket_id = ticket.id
    saver = InMemorySaver()
    for message in ["第一次补充查询物流", "第二次补充查询物流"]:
        with factory.begin() as session:
            ids = add_message(session, ticket_id, message, None, str(uuid4()))
        execute_run(ids["run_id"], factory, saver)
    with factory() as session:
        latest = session.get(Run, ids["run_id"])
        assert latest.input_data["message"].count("原始问题：查询物流") == 1
        history = session.scalars(select(TicketMessage).order_by(TicketMessage.created_at)).all()
        assert [m.content for m in history[:2]] == ["原始问题：查询物流", "原始回复"]
        assert len(history) == 6
