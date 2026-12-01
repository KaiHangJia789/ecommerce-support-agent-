"""作用：在失败事务之外保存被阻止的授权尝试，使过期与过时方案有可见审计。"""

from sqlalchemy import select

from support_agent.after_sales.audit import audit
from support_agent.after_sales.proposals import lock_context
from support_agent.domain.models import OutboxEvent, Run, utc_now


def record_blocked(factory, proposal_id, code, *, actor="system", stage="execution"):
    """功能：记录受控冲突并使过时对象终止。输入：工厂/方案/原因/身份/阶段。输出：None。"""
    with factory.begin() as session:
        _, _, ticket, _, proposal = lock_context(session, proposal_id)
        audit(
            session,
            stage + "_blocked",
            actor=actor,
            ticket_id=ticket.id,
            data={
                "proposal_id": proposal.id,
                "operation_id": proposal.operation_id,
                "reason_code": code,
            },
        )
        if code in ("proposal_stale", "proposal_expired") and proposal.status in (
            "pending",
            "approved",
        ):
            proposal.status = "expired" if code == "proposal_expired" else "superseded"
            run = session.get(Run, proposal.run_id)
            run.status, run.finished_at = "superseded", utc_now()
            ticket.status = "awaiting_agent"
            event = session.scalar(select(OutboxEvent).where(OutboxEvent.run_id == run.id))
            event.completed_at = utc_now()
