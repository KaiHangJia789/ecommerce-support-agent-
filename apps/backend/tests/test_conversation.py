"""作用：验证持久化文本轮次、补充信息的幂等性和旧运行兼容。"""

from uuid import uuid4

import httpx
import pytest
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import select
from test_provider import config, response

from support_agent.agents.text_workflow import build_text_graph
from support_agent.domain.models import OutboxEvent, Run, Ticket, TicketMessage
from support_agent.providers.text import ModelError, TextClient
from support_agent.services.tickets import ConversationConflict, add_message, create_ticket
from support_agent.tasks.execution import execute_run


def test_followup_preserves_ticket_and_creates_snapshot(factory):
    """功能：验证补充消息继续原工单，输入快照不变。输入：factory。输出：None。"""
    with factory.begin() as session:
        first = create_ticket(session, "查询物流", None)
    saver = InMemorySaver()
    execute_run(first["run_id"], factory, saver)
    key = str(uuid4())
    with factory.begin() as session:
        second = add_message(session, first["ticket_id"], "我的订单 DEMO-1001", "DEMO-1001", key)
    with factory.begin() as session:
        duplicate = add_message(session, first["ticket_id"], "我的订单 DEMO-1001", "DEMO-1001", key)
    assert duplicate == second
    assert first["ticket_id"] == second["ticket_id"]
    assert first["run_id"] != second["run_id"]
    execute_run(second["run_id"], factory, saver)
    with factory() as session:
        assert session.get(Ticket, first["ticket_id"]).status == "resolved"
        old = session.get(Run, first["run_id"])
        new = session.get(Run, second["run_id"])
        assert old.input_data["order_id"] is None
        assert new.input_data["order_id"] == "DEMO-1001"
        assert old.thread_id != new.thread_id
        assert len(session.scalars(select(TicketMessage)).all()) == 4


def test_active_run_rejects_followup_and_changed_idempotency_payload(factory):
    """功能：防止并发覆盖及同键不同内容。输入：factory。输出：None。"""
    with factory.begin() as session:
        first = create_ticket(session, "查询物流", None)
    with factory.begin() as session, pytest.raises(ConversationConflict):
        add_message(session, first["ticket_id"], "补充", None, str(uuid4()))
    execute_run(first["run_id"], factory, InMemorySaver())
    key = str(uuid4())
    with factory.begin() as session:
        add_message(session, first["ticket_id"], "补充订单", "DEMO-1001", key)
    with factory.begin() as session, pytest.raises(ConversationConflict):
        add_message(session, first["ticket_id"], "不同内容", "DEMO-1001", key)


def test_completed_checkpoint_reused_after_business_transaction_rollback(factory):
    """功能：防止检查点完成后重新收费调用。输入：factory。输出：None。"""
    with factory.begin() as session:
        first = create_ticket(session, "查询物流", "DEMO-1001")
    saver = InMemorySaver()
    execute_run(first["run_id"], factory, saver)
    with factory.begin() as session:
        run = session.get(Run, first["run_id"])
        run.status, run.result, run.attempts = "queued", None, 0
        session.scalar(select(OutboxEvent)).completed_at = None
        session.delete(
            session.scalar(select(TicketMessage).where(TicketMessage.role == "assistant"))
        )
    execute_run(first["run_id"], factory, saver)
    with factory() as session:
        assert session.get(Run, first["run_id"]).result["steps"] == [
            "classify",
            "lookup_order",
            "recommend",
            "reply",
        ]


def test_legacy_p0_run_is_still_supported(factory):
    """功能：防止升级遗弃 P0 队列。输入：factory。输出：None。"""
    with factory.begin() as session:
        ticket = Ticket(message="查询物流", order_id="DEMO-1001")
        session.add(ticket)
        session.flush()
        run = Run(ticket_id=ticket.id)
        session.add(run)
        session.flush()
        run_id = run.id
        session.add(OutboxEvent(run_id=run_id))
    execute_run(run_id, factory, InMemorySaver())
    with factory() as session:
        assert session.get(Run, run_id).result["state_schema_version"] == 1


def test_followup_without_order_can_be_retried_idempotently(factory):
    """功能：验证继承订单时比较原始幂等载荷。输入：factory。输出：None。"""
    with factory.begin() as session:
        first = create_ticket(session, "查物流", "DEMO-1001")
    execute_run(first["run_id"], factory, InMemorySaver())
    key = str(uuid4())
    with factory.begin() as session:
        second = add_message(session, first["ticket_id"], "请再查询一下", None, key)
    with factory.begin() as session:
        duplicate = add_message(session, first["ticket_id"], "请再查询一下", None, key)
    assert duplicate == second


def test_latest_explicit_intent_overrides_previous_topic(factory):
    """功能：验证追问可切换诉求。输入：factory。输出：None。"""
    with factory.begin() as session:
        first = create_ticket(session, "我要退款", "DEMO-1001")
    saver = InMemorySaver()
    execute_run(first["run_id"], factory, saver)
    with factory.begin() as session:
        second = add_message(session, first["ticket_id"], "现在只查询物流", None, str(uuid4()))
    execute_run(second["run_id"], factory, saver)
    with factory() as session:
        assert session.get(Run, second["run_id"]).result["intent"] == "logistics"


def test_checkpoint_recovers_metrics_after_result_transaction_rollback(factory):
    """功能：恢复结果时保留已收费成功节点的用量。输入：factory。输出：None。"""
    settings = config()
    with factory.begin() as session:
        first = create_ticket(session, "查物流", "DEMO-1001", settings)
        run = session.get(Run, first["run_id"])
        thread = run.thread_id
        data = run.input_data
    outputs = iter(
        [
            '{"intent":"logistics","order_id":null,"needs_details":false}',
            '{"action":"explain_logistics","reason":"仅解释已查询的合成物流状态。"}',
            '{"reply":"运输延迟"}',
        ]
    )
    client = TextClient(settings, transport=httpx.MockTransport(lambda _: response(next(outputs))))
    saver = InMemorySaver()
    build_text_graph(saver, client=client, lookup=lambda _: {"shipment_status": "delayed"}).invoke(
        data, {"configurable": {"thread_id": thread}}
    )
    # The graph committed checkpoints; the business transaction never committed.
    execute_run(first["run_id"], factory, saver, settings=settings)
    with factory() as session:
        metrics = session.get(Run, first["run_id"]).metrics
        assert len(metrics) == 3
        assert sum(item["input_tokens"] for item in metrics) == 60


def test_incompatible_checkpoint_schema_is_rejected(factory):
    """功能：阻止恢复未知状态结构。输入：factory。输出：None。"""
    with factory.begin() as session:
        first = create_ticket(session, "查物流", "DEMO-1001")
        thread = session.get(Run, first["run_id"]).thread_id
    saver = InMemorySaver()
    build_text_graph(saver).update_state(
        {"configurable": {"thread_id": thread}}, {"state_schema_version": 999}
    )
    with pytest.raises(ModelError, match="checkpoint_version_mismatch"):
        execute_run(first["run_id"], factory, saver)


def test_explicit_order_correction_does_not_conflict_with_historical_order(factory):
    """功能：防止历史订单阻挡当前显式更正。输入：factory。输出：None。"""
    with factory.begin() as session:
        first = create_ticket(session, "查询 DEMO-1001 的物流", "DEMO-1001")
    saver = InMemorySaver()
    execute_run(first["run_id"], factory, saver)
    with factory.begin() as session:
        second = add_message(
            session, first["ticket_id"], "更正订单，请查询物流", "DEMO-1002", str(uuid4())
        )
    execute_run(second["run_id"], factory, saver)
    with factory() as session:
        result = session.get(Run, second["run_id"]).result
        assert result["order_conflict"] is False


def test_verified_extracted_order_is_inherited_by_next_round(factory):
    """功能：验证已核实的抽取订单延续到下轮。输入：factory。输出：None。"""
    with factory.begin() as session:
        first = create_ticket(session, "查询 DEMO-1001 的物流", None)
    execute_run(first["run_id"], factory, InMemorySaver())
    with factory() as session:
        assert session.get(Ticket, first["ticket_id"]).order_id == "DEMO-1001"
