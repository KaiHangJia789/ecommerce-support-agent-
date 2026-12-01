"""作用：验证人工审批真正暂停并在同一线程恢复，不信任恢复载荷中的批准。"""

from contextlib import contextmanager
from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from sqlalchemy import select
from test_approvals import setup_proposal

from support_agent.after_sales.approvals import decide
from support_agent.after_sales.models import SimulatedAction
from support_agent.after_sales.workflow import build_approval_graph


def test_pause_reject_and_forged_resume(factory):
    """功能：伪造恢复无法批准，拒绝后无副作用。输入：数据库。输出：暂停及拒绝。"""
    proposal = setup_proposal(factory)
    graph = build_approval_graph(InMemorySaver(), factory=factory)
    config = {"configurable": {"thread_id": str(uuid4())}}
    first = graph.invoke({"proposal_id": proposal["proposal_id"]}, config)
    assert first["__interrupt__"]
    again = graph.invoke(Command(resume={"approved": True}), config)
    assert again["__interrupt__"]
    decide(
        factory,
        proposal_id=proposal["proposal_id"],
        proposal_hash=proposal["proposal_hash"],
        decision="reject",
        reason="不批准",
        request_key=str(uuid4()),
        actor="approver",
    )
    result = graph.invoke(Command(resume=True), config)
    assert result["decision"] == "reject"
    with factory() as session:
        assert not list(session.scalars(select(SimulatedAction)))


def test_approve_resume_and_duplicate_resume_have_one_effect(factory):
    """功能：批准后恢复同一线程。输入：数据库。输出：稳定编号及一次效果。"""
    proposal = setup_proposal(factory)
    spans = []

    class Recorder:
        """作用：仅记录本地观测元数据以验证事件，不连接远端。"""

        @contextmanager
        def span(self, name, kind="span", **metadata):
            """功能：记录安全跨度。输入：名称、类型和元数据。输出：空上下文。"""
            spans.append((name, kind, metadata))
            yield None

    graph = build_approval_graph(InMemorySaver(), factory=factory, observer=Recorder())
    config = {"configurable": {"thread_id": str(uuid4())}}
    graph.invoke({"proposal_id": proposal["proposal_id"]}, config)
    decide(
        factory,
        proposal_id=proposal["proposal_id"],
        proposal_hash=proposal["proposal_hash"],
        decision="approve",
        reason="核对通过",
        request_key=str(uuid4()),
        actor="approver",
    )
    result = graph.invoke(Command(resume=True), config)
    assert result["operation"]["operation_id"] == proposal["operation_id"]
    graph.invoke(None, config)
    with factory() as session:
        assert len(list(session.scalars(select(SimulatedAction)))) == 1
    assert {span[0] for span in spans} == {"approval-pause-resume", "simulate-execution"}
    assert "核对通过" not in str(spans)
