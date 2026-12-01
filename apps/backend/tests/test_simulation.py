"""作用：验证模拟副作用的事务回滚与稳定操作编号重放。"""

from uuid import uuid4

import pytest
from sqlalchemy import select
from test_approvals import setup_proposal

from support_agent.after_sales.approvals import decide
from support_agent.after_sales.audit import AuditEvent
from support_agent.after_sales.execution import execute_operation
from support_agent.after_sales.models import SimulatedAction
from support_agent.domain.models import Order


def approved(factory):
    """功能：准备批准方案。输入：工厂。输出：不可变方案。"""
    proposal = setup_proposal(factory)
    decide(
        factory,
        proposal_id=proposal["proposal_id"],
        proposal_hash=proposal["proposal_hash"],
        decision="approve",
        reason="已核对",
        request_key=str(uuid4()),
        actor="demo-approver",
    )
    return proposal


def test_retry_is_one_effect_even_after_commit_crash(factory):
    """功能：模拟提交后进程失效。输入：已批准方案。输出：重试只有一次效果。"""
    proposal = approved(factory)

    def crash(stage):
        """功能：在副作用提交后注入崩溃。输入：阶段。输出：抛出故障。"""
        if stage == "after_commit":
            raise RuntimeError("injected")

    with pytest.raises(RuntimeError, match="injected"):
        execute_operation(factory, proposal["proposal_id"], fault=crash)
    result = execute_operation(factory, proposal["proposal_id"])
    assert result["operation_id"] == proposal["operation_id"]
    with factory() as session:
        assert session.get(Order, "DEMO-REFUND").refunded_minor == 12900
        assert len(list(session.scalars(select(SimulatedAction)))) == 1
        assert (
            len(
                list(
                    session.scalars(
                        select(AuditEvent).where(AuditEvent.event == "operation_succeeded")
                    )
                )
            )
            == 1
        )


def test_crash_before_commit_rolls_back_every_effect(factory):
    """功能：模拟提交前失效。输入：已批准方案。输出：效果与审计原子回滚。"""
    proposal = approved(factory)

    def crash(stage):
        """功能：提交前注入故障。输入：阶段。输出：抛出故障。"""
        if stage == "before_commit":
            raise RuntimeError("injected")

    with pytest.raises(RuntimeError):
        execute_operation(factory, proposal["proposal_id"], fault=crash)
    with factory() as session:
        assert session.get(Order, "DEMO-REFUND").refunded_minor == 0
        assert not list(session.scalars(select(SimulatedAction)))
    assert execute_operation(factory, proposal["proposal_id"])["simulated"]


def test_execution_without_approval_and_after_fact_change_is_blocked(factory):
    """功能：执行再次核验授权事实。输入：待批/过时方案。输出：没有模拟效果。"""
    proposal = setup_proposal(factory)
    with pytest.raises(ValueError, match="approval_required"):
        execute_operation(factory, proposal["proposal_id"])
    decide(
        factory,
        proposal_id=proposal["proposal_id"],
        proposal_hash=proposal["proposal_hash"],
        decision="approve",
        reason="核对",
        request_key=str(uuid4()),
        actor="demo-approver",
    )
    with factory.begin() as session:
        session.get(Order, "DEMO-REFUND").paid_minor += 100
    with pytest.raises(ValueError, match="proposal_stale"):
        execute_operation(factory, proposal["proposal_id"])
