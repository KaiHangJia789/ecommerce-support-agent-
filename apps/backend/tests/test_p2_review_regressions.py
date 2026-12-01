"""作用：覆盖签收争议不得自动出方案、已成功操作收尾恢复及过期重试失效。"""

from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import select
from test_approvals import setup_proposal
from test_p2_regressions import settings

from support_agent.after_sales.approvals import decide
from support_agent.after_sales.audit import AuditEvent
from support_agent.after_sales.execution import execute_operation
from support_agent.after_sales.models import Operation, Proposal, SimulatedAction
from support_agent.after_sales.orchestration import execute_after_sales_run
from support_agent.domain.models import Order, OutboxEvent, Run, utc_now
from support_agent.main import create_app
from support_agent.services.tickets import create_ticket
from support_agent.tasks.execution import record_failure


@pytest.mark.parametrize("revision", [False, True])
def test_delivery_dispute_never_creates_executable_proposal(factory, revision):
    """功能：普通提交与结构化修订保留签收争议转人工。输入：入口类型。输出：无执行方案。"""
    proposal = setup_proposal(factory)
    config = settings()
    with factory.begin() as session:
        order = session.get(Order, "DEMO-REFUND")
        order.shipment_status, order.delivered_at = "delivered", utc_now()
        session.get(Run, proposal["snapshot"]["run_id"]).status = "succeeded"
    if revision:
        with TestClient(create_app(config, factory)) as client:
            response = client.post(
                f"/api/v1/tickets/{proposal['snapshot']['ticket_id']}/proposals",
                headers={"Authorization": "Bearer " + config.demo_api_token.get_secret_value()},
                json={
                    "request_key": str(uuid4()),
                    "action": "simulate_return",
                    "order_id": "DEMO-REFUND",
                    "message": "已签收但没收到，申请退货",
                },
            )
            assert response.status_code == 202
            ids = response.json()
    else:
        with factory.begin() as session:
            ids = create_ticket(session, "已签收但没收到，申请退货", "DEMO-REFUND", config)
    execute_after_sales_run(ids["run_id"], factory, InMemorySaver(), config)
    with factory() as session:
        run = session.get(Run, ids["run_id"])
        assert run.status == "succeeded"
        assert run.result["ticket_status"] == "awaiting_agent"
        assert run.result["eligibility"]["reason_code"] == "manual_review_required"
        assert not session.scalar(select(Proposal).where(Proposal.run_id == run.id))


def test_committed_effect_retry_finishes_same_run_after_exhausted_failures(factory, monkeypatch):
    """功能：提交后检查点连续失败仍可显式收尾。输入：故障注入。输出：原运行成功且一个效果。"""
    setup_proposal(factory)
    config, saver = settings(), InMemorySaver()
    with factory.begin() as session:
        ids = create_ticket(session, "申请退款", "DEMO-REFUND", config)
    execute_after_sales_run(ids["run_id"], factory, saver, config)
    with factory() as session:
        proposal = session.scalar(select(Proposal).where(Proposal.run_id == ids["run_id"]))
        proposal_id, proposal_hash = proposal.id, proposal.proposal_hash
    decide(
        factory,
        proposal_id=proposal_id,
        proposal_hash=proposal_hash,
        decision="approve",
        reason="已核对",
        request_key=str(uuid4()),
        actor="approver",
    )

    def commit_then_crash(factory, proposal_id):
        """功能：效果提交后阻断检查点保存。输入：原方案。输出：抛出故障。"""
        execute_operation(factory, proposal_id)
        raise RuntimeError("after_effect")

    monkeypatch.setattr("support_agent.after_sales.workflow.execute_operation", commit_then_crash)
    for _attempt in range(3):
        with pytest.raises(RuntimeError, match="after_effect"):
            execute_after_sales_run(ids["run_id"], factory, saver, config)
        record_failure(ids["run_id"], factory, "workflow_failed")
    with factory.begin() as session:
        assert session.get(Run, ids["run_id"]).status == "failed"
        proposal = session.get(Proposal, proposal_id)
        proposal.expires_at = utc_now() - timedelta(seconds=1)
        operation_id = proposal.operation_id
        assert session.get(Operation, operation_id).status == "succeeded"
    monkeypatch.setattr("support_agent.after_sales.workflow.execute_operation", execute_operation)
    with TestClient(create_app(config, factory)) as client:
        headers = {"Authorization": "Bearer " + config.approver_api_token.get_secret_value()}
        plans = client.get("/api/v1/approvals", headers=headers).json()["proposals"]
        failed = next(plan for plan in plans if plan["proposal_id"] == proposal_id)
        assert failed["status"] == "executed"
        assert failed["run_status"] == "failed"
        response = client.post(
            f"/api/v1/approvals/{proposal_id}/retry",
            headers=headers,
        )
        assert response.status_code == 200
        assert response.json() == {"operation_id": operation_id, "run_id": ids["run_id"]}
    with factory() as session:
        assert session.get(Run, ids["run_id"]).status == "queued"
        assert (
            session.scalar(
                select(OutboxEvent).where(OutboxEvent.run_id == ids["run_id"])
            ).completed_at
            is None
        )
    execute_after_sales_run(ids["run_id"], factory, saver, config)
    with factory() as session:
        run = session.get(Run, ids["run_id"])
        assert run.status == "succeeded"
        assert run.result["operation"]["operation_id"] == operation_id
        assert len(list(session.scalars(select(SimulatedAction)))) == 1
        assert session.get(Order, "DEMO-REFUND").refunded_minor == 12900


@pytest.mark.parametrize(
    "change,code,status",
    [
        ("expiry", "proposal_expired", "expired"),
        ("facts", "proposal_stale", "superseded"),
    ],
)
def test_retry_persists_invalid_approval_and_audit(factory, change, code, status):
    """功能：重试入口保留过期/过时失效事实。输入：已批失败方案。输出：409、失效和审计。"""
    from test_simulation import approved

    proposal = approved(factory)
    config = settings()
    with factory.begin() as session:
        session.get(Run, proposal["snapshot"]["run_id"]).status = "failed"
        if change == "expiry":
            session.get(Proposal, proposal["proposal_id"]).expires_at = utc_now() - timedelta(
                seconds=1
            )
        else:
            session.get(Order, "DEMO-REFUND").fact_version += 1
    with TestClient(create_app(config, factory)) as client:
        response = client.post(
            f"/api/v1/approvals/{proposal['proposal_id']}/retry",
            headers={"Authorization": "Bearer " + config.approver_api_token.get_secret_value()},
        )
        assert response.status_code == 409
    with factory() as session:
        assert session.get(Proposal, proposal["proposal_id"]).status == status
        assert session.get(Run, proposal["snapshot"]["run_id"]).status == "superseded"
        event = session.scalar(select(AuditEvent).where(AuditEvent.event == "retry_blocked"))
        assert event.data["reason_code"] == code
        assert event.actor == config.approver_id
        assert not list(session.scalars(select(SimulatedAction)))
