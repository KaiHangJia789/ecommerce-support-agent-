"""作用：绑定服务端审批身份与方案摘要，原子保存决定及同运行恢复事件。"""

from sqlalchemy import select

from support_agent.after_sales.audit import audit
from support_agent.after_sales.models import ApprovalDecision
from support_agent.after_sales.proposals import check_snapshot, decision_view, lock_context
from support_agent.domain.models import OutboxEvent, Run, new_id, utc_now
from support_agent.knowledge.schemas import digest


def decide(
    factory, *, proposal_id, proposal_hash, decision, reason, request_key, actor, request_id="local"
):
    """功能：幂等批准/拒绝固定方案。输入：身份、摘要、决定、理由与请求键。输出：稳定回执。"""
    try:
        return save_decision(
            factory,
            proposal_id=proposal_id,
            proposal_hash=proposal_hash,
            decision=decision,
            reason=reason,
            request_key=request_key,
            actor=actor,
            request_id=request_id,
        )
    except ValueError as error:
        from support_agent.after_sales.invalidation import record_blocked

        record_blocked(factory, proposal_id, str(error), actor=actor, stage="approval")
        raise


def save_decision(
    factory, *, proposal_id, proposal_hash, decision, reason, request_key, actor, request_id
):
    """功能：在原子事务内保存决定与恢复事件。输入：固定批准对象及身份。输出：稳定回执。"""
    if decision not in ("approve", "reject") or not reason.strip() or len(reason) > 1000:
        raise ValueError("approval_invalid")
    payload_hash = digest([proposal_id, proposal_hash, decision, reason, actor])
    with factory.begin() as session:
        _, version, ticket, order, proposal = lock_context(session, proposal_id)
        existing = session.scalar(
            select(ApprovalDecision).where(ApprovalDecision.request_key == request_key)
        )
        if existing:
            if existing.payload_hash != payload_hash:
                raise ValueError("idempotency_conflict")
            return decision_view(existing)
        if proposal.proposal_hash != proposal_hash:
            raise ValueError("proposal_hash_mismatch")
        if proposal.status != "pending":
            raise ValueError("proposal_not_pending")
        check_snapshot(session, version, order, proposal, utc_now())
        value = ApprovalDecision(
            id=new_id(),
            proposal_id=proposal.id,
            request_key=request_key,
            payload_hash=payload_hash,
            proposal_hash=proposal_hash,
            decision=decision,
            reason=reason,
            actor=actor,
            request_id=request_id,
        )
        session.add(value)
        proposal.status = "approved" if decision == "approve" else "rejected"
        run = session.get(Run, proposal.run_id)
        if run.status in ("superseded", "failed", "succeeded"):
            raise ValueError("run_not_waiting")
        run.status = "queued"
        run.attempts = 0
        event = session.scalar(select(OutboxEvent).where(OutboxEvent.run_id == run.id))
        event.completed_at, event.last_sent_at = None, None
        ticket.status = "processing" if decision == "approve" else "rejected"
        audit(
            session,
            "proposal_" + proposal.status,
            ticket_id=ticket.id,
            actor=actor,
            data={
                "proposal_id": proposal.id,
                "proposal_hash": proposal_hash,
                "decision_id": value.id,
                "reason": reason,
                "request_id": request_id,
            },
        )
        return decision_view(value)
