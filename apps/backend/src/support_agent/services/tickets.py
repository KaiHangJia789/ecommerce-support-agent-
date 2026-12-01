"""作用：原子创建工单/消息/输入快照/outbox，限制重复请求和并发轮次。"""

from datetime import timedelta
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from support_agent.agents.prompts import PROMPT_VERSION
from support_agent.agents.text_workflow import GRAPH_VERSION
from support_agent.domain.models import OutboxEvent, Run, Ticket, TicketMessage


class ConversationConflict(ValueError):
    """作用：表示工单忙、轮次超限或幂等键冲突，由 API 转为 409。"""


def model_snapshot(settings=None) -> dict:
    """功能：保存可公开的模型身份。输入：可选 Settings。输出：不含密钥的配置快照。"""
    return {
        "provider": settings.model_provider if settings else "mock",
        "model": settings.text_model if settings and settings.model_provider != "mock" else "mock",
        "base_url": settings.model_base_url
        if settings and settings.model_provider != "mock"
        else None,
        "prompt_version": PROMPT_VERSION,
    }


def create_round(
    session, ticket, message, order_id, client_message_id=None, settings=None, client_order_id=None
):
    """功能：创建固定输入的一轮运行。输入：会话、工单、正文、订单、幂等键、配置。输出：ID。"""
    previous = session.scalars(
        select(TicketMessage)
        .where(TicketMessage.ticket_id == ticket.id, TicketMessage.role == "customer")
        .order_by(TicketMessage.created_at, TicketMessage.id)
    ).all()
    history = [item.content for item in previous] or (
        [ticket.message] if ticket.message != message else []
    )
    combined = "\n".join(history + [message])
    if len(previous) >= 10 or len(combined) > 16000:
        raise ConversationConflict("conversation_limit")
    run = Run(
        ticket_id=ticket.id,
        graph_version="p2-after-sales-v1"
        if settings and settings.after_sales_enabled
        else GRAPH_VERSION,
        input_data={
            "message": combined,
            "latest_message": message,
            "order_id": order_id,
            "explicit_order_id": client_order_id if client_message_id else order_id,
        },
        model_config_snapshot=model_snapshot(settings),
        metrics=[],
    )
    session.add(run)
    session.flush()
    session.add(
        TicketMessage(
            ticket_id=ticket.id,
            run_id=run.id,
            role="customer",
            content=message,
            order_id=client_order_id if client_message_id else order_id,
            client_message_id=client_message_id,
        )
    )
    session.add(OutboxEvent(run_id=run.id))
    ticket.status = "processing"
    return {"ticket_id": ticket.id, "run_id": run.id}


def create_ticket(
    session: Session, message: str, order_id: str | None, settings=None, client_request_id=None
) -> dict[str, str]:
    """功能：在调用方事务内创建工单、执行记录和对应 outbox 事件。

    输入：session：事务；message：问题；order_id：订单号；settings：配置；client_request_id：可选幂等键。
    输出：dict[str, str]：ticket_id/run_id；flush 分配 ID，但不自行提交事务。
    """
    ticket = Ticket(message=message, order_id=order_id, client_request_id=client_request_id)
    try:
        with session.begin_nested():
            session.add(ticket)
            session.flush()
    except IntegrityError:
        if not client_request_id:
            raise
        existing = session.scalar(
            select(Ticket).where(Ticket.client_request_id == client_request_id)
        )
        if existing is None:
            raise
        first = session.scalar(
            select(TicketMessage)
            .where(TicketMessage.ticket_id == existing.id, TicketMessage.role == "customer")
            .order_by(TicketMessage.created_at, TicketMessage.id)
        )
        if first is None or first.content != message or first.order_id != order_id:
            raise ConversationConflict("idempotency_conflict") from None
        return {"ticket_id": existing.id, "run_id": first.run_id}
    return create_round(session, ticket, message, order_id, settings=settings)


def backfill_legacy_messages(session, ticket):
    """功能：在持有工单锁时幂等补齐 P0 问答。输入：会话、工单。输出：None，补齐历史。"""
    legacy = session.scalars(
        select(Run)
        .where(Run.ticket_id == ticket.id, Run.graph_version == "p0-mock-v1")
        .order_by(Run.created_at, Run.id)
    ).all()
    for run in legacy:
        existing = set(
            session.scalars(select(TicketMessage.role).where(TicketMessage.run_id == run.id))
        )
        if "customer" not in existing:
            session.add(
                TicketMessage(
                    id=str(uuid5(NAMESPACE_URL, f"p0:{run.id}:customer")),
                    ticket_id=ticket.id,
                    run_id=run.id,
                    role="customer",
                    content=ticket.message,
                    order_id=ticket.order_id,
                    created_at=run.created_at,
                )
            )
        if (
            "assistant" not in existing
            and run.status == "succeeded"
            and (run.result or {}).get("reply")
        ):
            session.add(
                TicketMessage(
                    id=str(uuid5(NAMESPACE_URL, f"p0:{run.id}:assistant")),
                    ticket_id=ticket.id,
                    run_id=run.id,
                    role="assistant",
                    content=run.result["reply"],
                    created_at=run.finished_at or run.created_at + timedelta(microseconds=1),
                )
            )
    session.flush()


def add_message(session, ticket_id, message, order_id, client_message_id, settings=None):
    """功能：串行补充消息并创建新运行。输入：会话、工单、消息、订单、幂等键、配置。输出：ID。"""
    if settings and settings.after_sales_enabled:
        from support_agent.knowledge.retrieval import active_policy

        active_policy(session, lock=True)
    ticket = session.scalar(
        select(Ticket).where(Ticket.id == ticket_id).with_for_update(nowait=True)
    )
    if ticket is None:
        raise LookupError("not_found")
    existing = session.scalar(
        select(TicketMessage).where(
            TicketMessage.ticket_id == ticket_id,
            TicketMessage.client_message_id == client_message_id,
        )
    )
    if existing:
        if existing.content != message or existing.order_id != order_id:
            raise ConversationConflict("idempotency_conflict")
        return {"ticket_id": ticket_id, "run_id": existing.run_id}
    active = session.scalar(
        select(Run.id).where(Run.ticket_id == ticket_id, Run.status.in_(("queued", "running")))
    )
    if active or ticket.status == "closed":
        raise ConversationConflict("ticket_busy_or_closed")
    backfill_legacy_messages(session, ticket)
    if settings and settings.after_sales_enabled:
        from support_agent.after_sales.proposals import supersede_pending

        supersede_pending(session, ticket)
    return create_round(
        session,
        ticket,
        message,
        order_id or ticket.order_id,
        client_message_id,
        settings,
        client_order_id=order_id,
    )
