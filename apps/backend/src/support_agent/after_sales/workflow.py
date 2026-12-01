"""作用：在独立审批节点持久化中断，恢复后从业务库重读决定并执行幂等模拟操作。"""

from contextlib import nullcontext
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from sqlalchemy import select

from support_agent.after_sales.execution import execute_operation
from support_agent.after_sales.models import ApprovalDecision, Proposal


class ApprovalState(TypedDict, total=False):
    proposal_id: str
    decision: str
    operation: dict


def build_approval_graph(checkpointer, *, factory, observer=None):
    """功能：构建真实可恢复审批图。输入：持久化检查点和工厂。输出：编译图。"""

    def read_approval(state):
        """功能：暂停并重读数据库决定。输入：方案 ID。输出：决定，不信任 resume 值。"""
        with factory() as session:
            proposal = session.get(Proposal, state["proposal_id"])
            if proposal.status in ("superseded", "expired"):
                return {"decision": "superseded"}
            value = session.scalar(
                select(ApprovalDecision).where(ApprovalDecision.proposal_id == proposal.id)
            )
            pending = value is None
            decision = value.decision if value else None
        if pending:
            interrupt({"proposal_id": state["proposal_id"], "status": "waiting_approval"})
            with factory() as session:
                value = session.scalar(
                    select(ApprovalDecision).where(
                        ApprovalDecision.proposal_id == state["proposal_id"]
                    )
                )
                decision = value.decision if value else None
        return {"decision": decision or "pending"}

    def approval(state):
        """功能：以仅含安全编号的跨度记录暂停恢复。输入：方案状态。输出：数据库决定。"""
        with (
            observer.span("approval-pause-resume", "chain", proposal_id=state["proposal_id"])
            if observer
            else nullcontext()
        ):
            return read_approval(state)

    def route(state):
        """功能：选择执行、重新暂停或结束。输入：数据库决定。输出：节点名称。"""
        return (
            "execute"
            if state["decision"] == "approve"
            else ("approval" if state["decision"] == "pending" else END)
        )

    def execute(state):
        """功能：调用事务幂等模拟器。输入：方案 ID。输出：模拟回执。"""
        with (
            observer.span("simulate-execution", "tool", proposal_id=state["proposal_id"])
            if observer
            else nullcontext()
        ):
            return {"operation": execute_operation(factory, state["proposal_id"])}

    graph = StateGraph(ApprovalState)
    graph.add_node("approval", approval)
    graph.add_node("execute", execute)
    graph.add_edge(START, "approval")
    graph.add_conditional_edges("approval", route)
    graph.add_edge("execute", END)
    return graph.compile(checkpointer=checkpointer)
