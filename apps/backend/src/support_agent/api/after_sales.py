"""作用：提供政策原文、方案历史与独立审批接口，客户身份不能作出授权决定。"""

from secrets import compare_digest
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from support_agent.after_sales.approvals import decide
from support_agent.after_sales.audit import AuditEvent, audit
from support_agent.after_sales.models import Operation, Proposal
from support_agent.after_sales.proposals import (
    check_snapshot,
    lock_context,
    proposal_view,
    supersede_pending,
)
from support_agent.api.routes import authenticate, bearer
from support_agent.domain.models import OutboxEvent, Run, Ticket, TicketMessage, utc_now
from support_agent.knowledge.models import PolicyVersion
from support_agent.knowledge.retrieval import active_policy
from support_agent.services.tickets import create_round

customer = APIRouter(prefix="/api/v1", dependencies=[Depends(authenticate)])


def approver(
    request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]
):
    """功能：校验独立审批凭据。输入：请求与 Bearer。输出：服务端身份或 401。"""
    settings = request.app.state.settings
    expected = settings.approver_api_token.get_secret_value()
    if (
        not settings.after_sales_enabled
        or not expected
        or credentials is None
        or not compare_digest(expected.encode(), credentials.credentials.encode())
    ):
        raise HTTPException(401, "approver_unauthorized")
    return settings.approver_id


approval = APIRouter(prefix="/api/v1/approvals", dependencies=[Depends(approver)])


class DecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    proposal_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    decision: Literal["approve", "reject"]
    reason: str = Field(min_length=1, max_length=1000)
    request_key: UUID


class RevisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_key: UUID
    action: Literal["simulate_refund", "simulate_return"]
    order_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    amount_minor: int | None = Field(default=None, strict=True, ge=0, le=50000)
    message: str = Field(default="申请调整售后方案", min_length=1, max_length=4000)


@customer.get("/policies/{policy_hash}")
def get_policy(policy_hash: str, request: Request):
    """功能：读取历史政策原文。输入：摘要与请求。输出：原文/版本，未知返回404。"""
    with request.app.state.factory() as session:
        version = session.get(PolicyVersion, policy_hash)
        if not version:
            raise HTTPException(404, "policy_not_found")
        return {
            "policy_hash": version.id,
            "title": version.title,
            "source": version.source,
            "version": version.version,
            "markdown": version.markdown,
        }


@customer.get("/tickets/{ticket_id}/proposals")
def proposals(ticket_id: UUID, request: Request):
    """功能：查看工单历次方案。输入：工单。输出：不可变快照列表。"""
    with request.app.state.factory() as session:
        return {
            "proposals": [
                proposal_view(item)
                for item in session.scalars(
                    select(Proposal)
                    .where(Proposal.ticket_id == str(ticket_id))
                    .order_by(Proposal.revision)
                )
            ]
        }


@customer.post("/tickets/{ticket_id}/proposals", status_code=202)
def revise(ticket_id: UUID, body: RevisionBody, request: Request):
    """功能：创建新方案运行并使旧批准失效。输入：客户修改及请求键。输出：稳定运行编号。"""
    factory, settings = request.app.state.factory, request.app.state.settings
    if not settings.after_sales_enabled:
        raise HTTPException(409, "after_sales_disabled")
    with factory.begin() as session:
        active_policy(session, lock=True)
        ticket = session.scalar(select(Ticket).where(Ticket.id == str(ticket_id)).with_for_update())
        if ticket is None:
            raise HTTPException(404, "ticket_not_found")
        existing = session.scalar(
            select(TicketMessage).where(
                TicketMessage.ticket_id == ticket.id,
                TicketMessage.client_message_id == str(body.request_key),
            )
        )
        expected = {
            "requested_action": body.action,
            "requested_amount_minor": body.amount_minor,
            "order_id": body.order_id,
            "latest_message": body.message,
        }
        if existing:
            run = session.get(Run, existing.run_id)
            if any(run.input_data.get(key) != value for key, value in expected.items()):
                raise HTTPException(409, "idempotency_conflict")
            return {"ticket_id": ticket.id, "run_id": run.id}
        busy = session.scalar(
            select(Run.id).where(Run.ticket_id == ticket.id, Run.status.in_(("running", "queued")))
        )
        if busy or ticket.status == "closed":
            raise HTTPException(409, "ticket_busy_or_closed")
        supersede_pending(session, ticket)
        ids = create_round(
            session,
            ticket,
            body.message,
            body.order_id,
            str(body.request_key),
            settings,
            client_order_id=body.order_id,
        )
        run = session.get(Run, ids["run_id"])
        run.input_data = run.input_data | expected
        return ids


def audit_view(session, ticket_id, *, internal):
    """功能：过滤客户审计中的内部审批理由。输入：会话/工单/角色。输出：有序时间线。"""
    events = session.scalars(
        select(AuditEvent).where(AuditEvent.ticket_id == ticket_id).order_by(AuditEvent.id)
    ).all()
    return {
        "events": [
            {
                "id": item.id,
                "created_at": item.created_at,
                "event": item.event,
                "actor": item.actor,
                "data": item.data
                if internal
                else {key: value for key, value in item.data.items() if key != "reason"},
            }
            for item in events
        ]
    }


@customer.get("/tickets/{ticket_id}/audit")
def customer_audit(ticket_id: UUID, request: Request):
    """功能：查看公开业务轨迹。输入：工单。输出：不含内部备注的审计。"""
    with request.app.state.factory() as session:
        return audit_view(session, str(ticket_id), internal=False)


@approval.get("")
def list_approvals(request: Request):
    """功能：列出待批及近期方案。输入：已认证请求。输出：按时间逆序的方案。"""
    with request.app.state.factory() as session:
        return {
            "proposals": [
                proposal_view(item) | {"run_status": run_status}
                for item, run_status in session.execute(
                    select(Proposal, Run.status)
                    .join(Run, Proposal.run_id == Run.id)
                    .order_by(Proposal.created_at.desc())
                    .limit(100)
                )
            ]
        }


@approval.post("/{proposal_id}/decisions")
def submit_decision(
    proposal_id: UUID, body: DecisionBody, request: Request, actor: str = Depends(approver)
):
    """功能：以认证主体批准/拒绝快照。输入：摘要与决定。输出：回执，冲突返回409。"""
    try:
        return decide(
            request.app.state.factory,
            proposal_id=str(proposal_id),
            proposal_hash=body.proposal_hash,
            decision=body.decision,
            reason=body.reason,
            request_key=str(body.request_key),
            actor=actor,
            request_id=request.state.request_id,
        )
    except LookupError:
        raise HTTPException(404, "proposal_not_found") from None
    except ValueError as error:
        raise HTTPException(409, str(error)) from None


@approval.get("/tickets/{ticket_id}/audit")
def internal_audit(ticket_id: UUID, request: Request):
    """功能：供审批主体读取完整业务轨迹。输入：工单。输出：含审批理由的审计。"""
    with request.app.state.factory() as session:
        return audit_view(session, str(ticket_id), internal=True)


@approval.post("/{proposal_id}/retry")
def retry_operation(proposal_id: UUID, request: Request, actor: str = Depends(approver)):
    """功能：重试仍有效的批准操作。输入：方案。输出：复用原操作及运行号。"""
    try:
        with request.app.state.factory.begin() as session:
            _, version, ticket, order, proposal = lock_context(session, str(proposal_id))
            operation = session.get(Operation, proposal.operation_id)
            if operation.status != "succeeded":
                if proposal.status != "approved":
                    raise ValueError("approval_required")
                check_snapshot(session, version, order, proposal, utc_now())
            run = session.get(Run, proposal.run_id)
            if run.status == "failed":
                run.status, run.attempts, run.error_code = "queued", 0, None
                run.finished_at = None
                ticket.status = "processing"
                if operation.status != "succeeded":
                    operation.status = "pending"
                event = session.scalar(select(OutboxEvent).where(OutboxEvent.run_id == run.id))
                event.completed_at, event.last_sent_at = None, None
                audit(
                    session,
                    "operation_retry_requested",
                    actor=actor,
                    ticket_id=ticket.id,
                    data={"operation_id": operation.id, "request_id": request.state.request_id},
                )
            return {"operation_id": operation.id, "run_id": run.id}
    except LookupError:
        raise HTTPException(404, "proposal_not_found") from None
    except ValueError as error:
        from support_agent.after_sales.invalidation import record_blocked

        record_blocked(
            request.app.state.factory, str(proposal_id), str(error), actor=actor, stage="retry"
        )
        raise HTTPException(409, str(error)) from None
