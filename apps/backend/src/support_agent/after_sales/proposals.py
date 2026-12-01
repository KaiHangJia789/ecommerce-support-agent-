"""作用：创建审批不可变快照，并在批准和执行前核对政策、订单、期限与摘要。"""

from datetime import datetime, timedelta
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import select

from support_agent.after_sales.audit import audit
from support_agent.after_sales.models import Operation, Proposal
from support_agent.after_sales.rules import (
    REASONS,
    RULE_VERSION,
    evaluate_order,
    order_facts,
    requires_manual_review,
)
from support_agent.domain.models import Order, OutboxEvent, Run, Ticket, utc_now
from support_agent.knowledge.models import PolicyCatalog, PolicyChunk, PolicyVersion
from support_agent.knowledge.retrieval import active_policy, as_utc, citation
from support_agent.knowledge.schemas import digest


def proposal_view(proposal):
    """功能：输出不可变方案及状态。输入：ORM 方案。输出：API 安全字典。"""
    return {
        "proposal_id": proposal.id,
        "proposal_hash": proposal.proposal_hash,
        "operation_id": proposal.operation_id,
        "status": proposal.status,
        "snapshot": proposal.snapshot,
        "expires_at": as_utc(proposal.expires_at).isoformat(),
    }


def lock_context(session, proposal_id):
    """功能：按固定顺序锁定授权上下文。输入：会话/方案号。输出：目录/版本/工单/订单/方案。"""
    catalog = session.scalar(select(PolicyCatalog).where(PolicyCatalog.id == 1).with_for_update())
    version = session.get(PolicyVersion, catalog.version_id) if catalog else None
    preliminary = session.get(Proposal, proposal_id)
    if preliminary is None:
        raise LookupError("proposal_not_found")
    ticket = session.scalar(
        select(Ticket).where(Ticket.id == preliminary.ticket_id).with_for_update()
    )
    order = session.scalar(select(Order).where(Order.id == preliminary.order_id).with_for_update())
    proposal = session.scalar(
        select(Proposal)
        .where(Proposal.id == proposal_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return catalog, version, ticket, order, proposal


def check_snapshot(session, version, order, proposal, now):
    """功能：核验不可变批准对象仍适用。输入：事务事实与方案。输出：None或安全冲突码。"""
    snapshot = proposal.snapshot
    if digest(snapshot) != proposal.proposal_hash:
        raise ValueError("proposal_hash_mismatch")
    if (
        version is None
        or as_utc(version.valid_from) > now
        or (version.valid_until and as_utc(version.valid_until) < now)
    ):
        raise ValueError("proposal_stale")
    if now > as_utc(proposal.expires_at):
        raise ValueError("proposal_expired")
    if version.id != snapshot["policy_hash"] or snapshot["rule_version"] != RULE_VERSION:
        raise ValueError("proposal_stale")
    if order is None or digest(order_facts(order)) != snapshot["order_facts_hash"]:
        raise ValueError("proposal_stale")
    chunk = session.get(PolicyChunk, snapshot["evidence"]["chunk_id"])
    if not chunk or chunk.version_id != version.id or digest(chunk.rule) != snapshot["rule_hash"]:
        raise ValueError("proposal_stale")
    result = evaluate_order(order, chunk.rule, snapshot["action"], snapshot["amount_minor"], now)
    if not result["eligible"]:
        raise ValueError("proposal_stale")
    if any(
        result[field] != snapshot[field]
        for field in ("amount_minor", "expected_refund_minor", "currency", "action")
    ):
        raise ValueError("proposal_stale")


def create_proposal(
    factory, *, run_id, action, requested_amount_minor=None, order_id=None, evidence=None
):
    """功能：幂等保存代码核验方案。输入：工厂/run/动作/请求金额/检索证据。输出：方案或资格拒绝。"""
    with factory.begin() as session:
        _, version = active_policy(session, lock=True)
        run = session.get(Run, run_id)
        if run is None:
            raise LookupError("run_not_found")
        ticket = session.scalar(select(Ticket).where(Ticket.id == run.ticket_id).with_for_update())
        order_id = order_id or (run.input_data or {}).get("order_id") or ticket.order_id
        order = session.scalar(select(Order).where(Order.id == order_id).with_for_update())
        existing = session.scalar(select(Proposal).where(Proposal.run_id == run_id))
        if existing:
            return proposal_view(existing)
        chunks = session.scalars(
            select(PolicyChunk).where(PolicyChunk.version_id == version.id)
        ).all()
        chunk = next((item for item in chunks if item.rule["action"] == action), None)
        now = utc_now()
        result = evaluate_order(
            order, chunk.rule if chunk else None, action, requested_amount_minor, now
        )
        if requires_manual_review(order, (run.input_data or {}).get("message", ticket.message)):
            result = {
                "eligible": False,
                "reason_code": "manual_review_required",
                "reason": REASONS["manual_review_required"],
            }
        if not result["eligible"]:
            audit(
                session,
                "proposal_ineligible",
                ticket_id=ticket.id,
                data={"run_id": run_id, "reason_code": result["reason_code"]},
            )
            return result
        candidate_evidence = evidence or []
        matched_evidence = next(
            (
                item
                for item in candidate_evidence
                if item.get("chunk_id") == chunk.id
                and item.get("policy_hash") == version.id
                and item.get("section") == chunk.section
            ),
            None,
        )
        if matched_evidence is None:
            result = {
                "eligible": False,
                "reason_code": "policy_evidence_missing",
                "reason": "未检索到当前版本对应的政策条款，转人工核实。",
            }
            audit(
                session,
                "proposal_ineligible",
                ticket_id=ticket.id,
                data={"run_id": run_id, "reason_code": result["reason_code"]},
            )
            return result
        previous = session.scalar(
            select(Proposal)
            .where(Proposal.ticket_id == ticket.id)
            .order_by(Proposal.revision.desc())
            .limit(1)
        )
        proposal_id = str(uuid5(NAMESPACE_URL, f"support:p2:proposal:{run_id}"))
        operation_id = str(uuid5(NAMESPACE_URL, f"support:p2:operation:{proposal_id}"))
        deadline = datetime.fromisoformat(result["deadline_at"])
        expires = min(now + timedelta(hours=24), deadline)
        facts = order_facts(order)
        snapshot = {
            "proposal_id": proposal_id,
            "operation_id": operation_id,
            "ticket_id": ticket.id,
            "run_id": run_id,
            "order_id": order.id,
            "revision": previous.revision + 1 if previous else 1,
            "previous_id": previous.id if previous else None,
            "action": action,
            "amount_minor": result["amount_minor"],
            "expected_refund_minor": result["expected_refund_minor"],
            "currency": "CNY",
            "order_facts": facts,
            "order_facts_hash": digest(facts),
            "policy_hash": version.id,
            "evidence": citation(chunk, version),
            "rule_hash": digest(chunk.rule),
            "rule_version": RULE_VERSION,
            "deadline_at": result["deadline_at"],
            "expires_at": expires.isoformat(),
        }
        proposal = Proposal(
            id=proposal_id,
            run_id=run_id,
            ticket_id=ticket.id,
            order_id=order.id,
            previous_id=previous.id if previous else None,
            revision=snapshot["revision"],
            operation_id=operation_id,
            proposal_hash=digest(snapshot),
            snapshot=snapshot,
            expires_at=expires,
        )
        session.add(proposal)
        session.flush()
        session.add(Operation(id=operation_id, proposal_id=proposal.id))
        ticket.status = "waiting_approval"
        audit(
            session,
            "proposal_created",
            ticket_id=ticket.id,
            data={
                "proposal_id": proposal.id,
                "proposal_hash": proposal.proposal_hash,
                "operation_id": operation_id,
            },
        )
        return proposal_view(proposal)


def supersede_pending(session, ticket):
    """功能：使旧待批/已批方案及运行失效。输入：已锁工单。输出：None，保留历史决定。"""
    proposals = session.scalars(
        select(Proposal)
        .where(Proposal.ticket_id == ticket.id, Proposal.status.in_(("pending", "approved")))
        .with_for_update()
    ).all()
    for proposal in proposals:
        proposal.status = "superseded"
        run = session.get(Run, proposal.run_id)
        run.status, run.finished_at = "superseded", utc_now()
        event = session.scalar(select(OutboxEvent).where(OutboxEvent.run_id == run.id))
        event.completed_at = utc_now()
        audit(
            session,
            "proposal_superseded",
            ticket_id=ticket.id,
            data={"proposal_id": proposal.id, "old_hash": proposal.proposal_hash},
        )


def decision_view(decision):
    """功能：返回稳定审批回执。输入：决定。输出：不含令牌的回执。"""
    return {
        "decision_id": decision.id,
        "proposal_id": decision.proposal_id,
        "decision": decision.decision,
        "actor": decision.actor,
        "proposal_hash": decision.proposal_hash,
    }
