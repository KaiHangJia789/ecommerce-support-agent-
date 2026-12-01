"""作用：覆盖方案变更、政策过期和恢复时容易遗漏的业务边界。"""

from datetime import timedelta
from uuid import uuid4

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import select
from test_approvals import setup_proposal
from test_simulation import approved

from support_agent.after_sales.approvals import decide
from support_agent.after_sales.execution import execute_operation
from support_agent.after_sales.models import Operation, Proposal
from support_agent.after_sales.orchestration import execute_after_sales_run
from support_agent.after_sales.proposals import create_proposal
from support_agent.core.config import Settings
from support_agent.domain.models import Run, utc_now
from support_agent.knowledge.ingestion import DEFAULT_POLICY, import_bundle, load_bundle
from support_agent.knowledge.models import PolicyCatalog, PolicyVersion
from support_agent.knowledge.retrieval import retrieve
from support_agent.services.tickets import add_message, create_ticket
from support_agent.tasks.execution import record_failure


def settings():
    """功能：生成不联网测试配置。输入：无。输出：P2 Mock + lexical。"""
    return Settings(
        app_env="test",
        database_url="sqlite://",
        redis_url="redis://localhost/0",
        demo_api_token="customer_" + "a" * 40,
        approver_api_token="approver_" + "b" * 40,
        after_sales_enabled=True,
        rag_mode="lexical",
    )


def test_successful_operation_remains_replayable_after_policy_expires(factory):
    """功能：历史成功回执不依赖现行政策。输入：数据库。输出：同一成功回执。"""
    proposal = approved(factory)
    result = execute_operation(factory, proposal["proposal_id"])
    with factory.begin() as session:
        version = session.get(PolicyVersion, session.get(PolicyCatalog, 1).version_id)
        version.valid_until = utc_now() - timedelta(seconds=1)
    assert execute_operation(factory, proposal["proposal_id"]) == result


def test_new_customer_message_invalidates_waiting_proposal(factory):
    """功能：补充消息新建运行、旧批准对象失效。输入：数据库。输出：旧方案不可批。"""
    proposal = setup_proposal(factory)
    with factory.begin() as session:
        session.get(Run, proposal["snapshot"]["run_id"]).status = "waiting_approval"
        ids = add_message(
            session,
            proposal["snapshot"]["ticket_id"],
            "改为部分退款",
            None,
            str(uuid4()),
            settings(),
        )
    assert ids["run_id"] != proposal["snapshot"]["run_id"]
    with pytest.raises(ValueError, match="proposal_not_pending"):
        decide(
            factory,
            proposal_id=proposal["proposal_id"],
            proposal_hash=proposal["proposal_hash"],
            decision="approve",
            reason="旧方案",
            request_key=str(uuid4()),
            actor="approver",
        )


def test_policy_question_shows_evidence_without_executable_order(factory):
    """功能：政策问答无订单也能展示出处。输入：政策与问题。输出：有来源说明而非假方案。"""
    setup_proposal(factory)
    with factory.begin() as session:
        ids = create_ticket(session, "退货政策的期限和条件是什么？", None, settings())
    execute_after_sales_run(ids["run_id"], factory, InMemorySaver(), settings())
    with factory() as session:
        result = session.get(Run, ids["run_id"]).result
        assert "7 天" in result["reply"]
        assert result["citations"][0]["version"] in result["reply"]
        assert not session.scalar(select(Proposal).where(Proposal.run_id == ids["run_id"]))


def test_proposal_requires_matching_retrieved_evidence(factory):
    """功能：缺乏检索依据不能生成执行方案。输入：有规则但无命中。输出：保守转人工。"""
    proposal = setup_proposal(factory)
    with factory.begin() as session:
        ids = create_ticket(session, "申请退款", "DEMO-REFUND", settings())
    result = create_proposal(factory, run_id=ids["run_id"], action="simulate_refund", evidence=[])
    assert result["reason_code"] == "policy_evidence_missing"
    assert "proposal_id" not in result
    with factory() as session:
        evidence = retrieve(session, "退货", mode="lexical", top_k=1)
    result = create_proposal(
        factory, run_id=ids["run_id"], action="simulate_refund", evidence=evidence
    )
    assert "proposal_id" not in result
    assert proposal["proposal_id"]


def test_operation_failure_is_audited_and_automatic_retries_stop(factory):
    """功能：故障重试保留稳定编号及审计。输入：三次失败。输出：失败账本和运行终态。"""
    proposal = approved(factory)
    run_id = proposal["snapshot"]["run_id"]
    for _attempt in range(3):
        record_failure(run_id, factory, "workflow_failed")
    with factory() as session:
        operation = session.get(Operation, proposal["operation_id"])
        assert operation.status == "failed"
        assert operation.attempts == 3
        assert session.get(Run, run_id).status == "failed"


@pytest.mark.parametrize("change", ["amount", "action", "order", "policy", "expiry"])
def test_changed_approval_object_cannot_execute(factory, change):
    """功能：任何关键批准字段变化必须重新审批。输入：变更种类。输出：旧方案无副作用。"""
    proposal = approved(factory)
    with factory.begin() as session:
        value = session.get(Proposal, proposal["proposal_id"])
        if change in ("amount", "action", "order"):
            value.snapshot = value.snapshot | {
                {"amount": "amount_minor", "action": "action", "order": "order_id"}[change]: {
                    "amount": 1,
                    "action": "simulate_return",
                    "order": "DEMO-1001",
                }[change]
            }
        elif change == "expiry":
            value.expires_at = utc_now() - timedelta(seconds=1)
    if change == "policy":
        bundle = load_bundle(DEFAULT_POLICY).model_copy(update={"version": "demo-test-v2"})
        import_bundle(factory, bundle, mode="lexical", actor="test")
    with pytest.raises(ValueError, match="proposal_hash_mismatch|proposal_stale|proposal_expired"):
        execute_operation(factory, proposal["proposal_id"])


def test_simulated_return_registers_without_refund(factory):
    """功能：退货批准只创建登记。输入：已签收可退订单。输出：金额为零且余额不变。"""
    from support_agent.domain.models import Order

    setup_proposal(factory)
    with factory.begin() as session:
        order = session.get(Order, "DEMO-REFUND")
        order.shipment_status, order.delivered_at = "delivered", utc_now()
        ids = create_ticket(session, "申请退货", order.id, settings())
    with factory() as session:
        evidence = retrieve(session, "申请退货", mode="lexical")
    proposal = create_proposal(
        factory, run_id=ids["run_id"], action="simulate_return", evidence=evidence
    )
    decide(
        factory,
        proposal_id=proposal["proposal_id"],
        proposal_hash=proposal["proposal_hash"],
        decision="approve",
        reason="核对商品未使用",
        actor="approver",
        request_key=str(uuid4()),
    )
    receipt = execute_operation(factory, proposal["proposal_id"])
    assert receipt["amount_minor"] == 0
    with factory() as session:
        order = session.get(Order, "DEMO-REFUND")
        assert order.refunded_minor == 0
        assert order.return_status == "registered"
