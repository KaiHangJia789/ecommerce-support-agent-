"""作用：验证不可变方案审批、拒绝与安全快照绑定。"""

from uuid import uuid4

import pytest
from sqlalchemy import select
from test_after_sales import eligible_order
from test_policies import POLICY

from support_agent.after_sales.approvals import decide
from support_agent.after_sales.models import ApprovalDecision, Proposal
from support_agent.after_sales.proposals import create_proposal
from support_agent.domain.models import Order, Run
from support_agent.knowledge.ingestion import import_bundle, load_bundle
from support_agent.knowledge.retrieval import retrieve
from support_agent.services.tickets import create_ticket


def setup_proposal(factory):
    """功能：准备合格订单和运行。输入：数据库。输出：不可变待审批方案。"""
    import_bundle(factory, load_bundle(POLICY), mode="lexical", actor="test")
    with factory.begin() as session:
        session.add(eligible_order())
        ids = create_ticket(session, "申请退款", "DEMO-REFUND")
        session.get(Run, ids["run_id"]).graph_version = "p2-after-sales-v1"
    with factory() as session:
        evidence = retrieve(session, "申请退款", mode="lexical")
    return create_proposal(
        factory, run_id=ids["run_id"], action="simulate_refund", evidence=evidence
    )


def test_approval_is_bound_and_idempotent(factory):
    """功能：验证相同决定复用、异载荷冲突。输入：数据库。输出：单条审批决定。"""
    proposal = setup_proposal(factory)
    kwargs = dict(
        proposal_id=proposal["proposal_id"],
        proposal_hash=proposal["proposal_hash"],
        decision="approve",
        reason="核对政策与订单",
        request_key=str(uuid4()),
        actor="demo-approver",
    )
    first = decide(factory, **kwargs)
    assert decide(factory, **kwargs) == first
    with pytest.raises(ValueError, match="idempotency_conflict"):
        decide(factory, **(kwargs | {"decision": "reject"}))
    with factory() as session:
        assert len(list(session.scalars(select(ApprovalDecision)))) == 1


def test_rejection_cannot_be_reversed(factory):
    """功能：拒绝不可重投改同意。输入：数据库。输出：冲突且保持拒绝。"""
    proposal = setup_proposal(factory)
    kwargs = dict(
        proposal_id=proposal["proposal_id"],
        proposal_hash=proposal["proposal_hash"],
        reason="不批准",
        actor="demo-approver",
    )
    decide(factory, **kwargs, decision="reject", request_key=str(uuid4()))
    with pytest.raises(ValueError, match="proposal_not_pending"):
        decide(factory, **kwargs, decision="approve", request_key=str(uuid4()))


def test_changed_order_and_forged_hash_cannot_be_approved(factory):
    """功能：批准前重查订单摘要。输入：数据库。输出：拒绝过时或伪造方案。"""
    proposal = setup_proposal(factory)
    kwargs = dict(
        proposal_id=proposal["proposal_id"],
        reason="同意",
        decision="approve",
        actor="demo-approver",
        request_key=str(uuid4()),
    )
    with pytest.raises(ValueError, match="proposal_hash_mismatch"):
        decide(factory, **kwargs, proposal_hash="0" * 64)
    with factory.begin() as session:
        session.get(Order, "DEMO-REFUND").fact_version += 1
    with pytest.raises(ValueError, match="proposal_stale"):
        decide(factory, **kwargs, proposal_hash=proposal["proposal_hash"])
    with factory() as session:
        assert session.get(Proposal, proposal["proposal_id"]).status == "superseded"
