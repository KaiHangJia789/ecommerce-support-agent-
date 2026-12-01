"""作用：批准后在同一数据库事务内执行唯一模拟操作并保存结果、额度和成功审计。"""

from sqlalchemy import select

from support_agent.after_sales.audit import audit
from support_agent.after_sales.models import ApprovalDecision, Operation, SimulatedAction
from support_agent.after_sales.proposals import check_snapshot, lock_context
from support_agent.domain.models import new_id, utc_now


def execute_operation(factory, proposal_id, *, fault=None):
    """功能：幂等执行已批准模拟操作。输入：工厂/方案及测试故障点。输出：稳定模拟回执。"""
    try:
        return transact_operation(factory, proposal_id, fault=fault)
    except ValueError as error:
        from support_agent.after_sales.invalidation import record_blocked

        record_blocked(factory, proposal_id, str(error))
        raise


def transact_operation(factory, proposal_id, *, fault=None):
    """功能：原子提交唯一副作用。输入：工厂/已批方案/测试故障点。输出：稳定回执。"""
    with factory.begin() as session:
        _, version, ticket, order, proposal = lock_context(session, proposal_id)
        operation = session.scalar(
            select(Operation).where(Operation.id == proposal.operation_id).with_for_update()
        )
        if operation.status == "succeeded":
            return operation.result
        approval = session.scalar(
            select(ApprovalDecision).where(ApprovalDecision.proposal_id == proposal.id)
        )
        if proposal.status != "approved" or approval is None or approval.decision != "approve":
            raise ValueError("approval_required")
        if approval.proposal_hash != proposal.proposal_hash:
            raise ValueError("proposal_hash_mismatch")
        check_snapshot(session, version, order, proposal, utc_now())
        snapshot = proposal.snapshot
        audit(
            session,
            "operation_attempted",
            ticket_id=ticket.id,
            data={"operation_id": operation.id, "proposal_hash": proposal.proposal_hash},
        )
        operation.attempts += 1
        receipt_id = new_id()
        session.add(
            SimulatedAction(
                id=receipt_id,
                operation_id=operation.id,
                order_id=order.id,
                action=snapshot["action"],
                amount_minor=snapshot["amount_minor"],
                currency=snapshot["currency"],
            )
        )
        if snapshot["action"] == "simulate_refund":
            order.refunded_minor += snapshot["amount_minor"]
            reply = (
                f"模拟退款已登记：{snapshot['amount_minor'] / 100:.2f} CNY；未发生真实资金转移。"
            )
        else:
            order.return_status = "registered"
            reply = "模拟退货单已登记；尚未实物退回或验货，即时退款为 0，未发生真实退款。"
        order.fact_version += 1
        result = {
            "operation_id": operation.id,
            "receipt_id": receipt_id,
            "proposal_id": proposal.id,
            "order_id": order.id,
            "action": snapshot["action"],
            "amount_minor": snapshot["amount_minor"],
            "currency": snapshot["currency"],
            "simulated": True,
            "reply": reply,
        }
        operation.result, operation.status, operation.error_code = result, "succeeded", None
        proposal.status, ticket.status = "executed", "simulated_completed"
        audit(
            session,
            "operation_succeeded",
            ticket_id=ticket.id,
            data={
                "operation_id": operation.id,
                "proposal_id": proposal.id,
                "proposal_hash": proposal.proposal_hash,
                "result": result,
            },
        )
        if fault:
            fault("before_commit")
    if fault:
        fault("after_commit")
    return result
