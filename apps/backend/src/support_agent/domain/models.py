"""作用：定义订单、工单、输入快照、会话消息及事务 outbox 的持久化模型。"""

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def new_id() -> str:
    """功能：生成业务记录默认使用的随机 UUID。

    输入：无。
    输出：str：标准带连字符的 UUID4 字符串。
    """
    return str(uuid4())


def utc_now() -> datetime:
    """功能：获取带时区的当前 UTC 时间，供业务记录和投递窗口使用。

    输入：无显式参数；读取系统时钟。
    输出：datetime：带 UTC 时区的当前时间。
    """
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        CheckConstraint("paid_minor IS NULL OR paid_minor >= 0", name="ck_order_paid"),
        CheckConstraint(
            "refunded_minor >= 0 AND (paid_minor IS NULL OR refunded_minor <= paid_minor)",
            name="ck_order_refunded",
        ),
    )
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    shipment_status: Mapped[str] = mapped_column(String(32))
    paid_minor: Mapped[int | None] = mapped_column(Integer)
    currency: Mapped[str | None] = mapped_column(String(3))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    category: Mapped[str | None] = mapped_column(String(32))
    returnable: Mapped[bool | None] = mapped_column(Boolean)
    item_condition: Mapped[str | None] = mapped_column(String(32))
    refunded_minor: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    return_status: Mapped[str] = mapped_column(String(24), default="none", server_default="none")
    fact_version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")


class Ticket(Base):
    __tablename__ = "tickets"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    client_request_id: Mapped[str | None] = mapped_column(String(36), unique=True)
    message: Mapped[str] = mapped_column(Text)
    order_id: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class Run(Base):
    __tablename__ = "agent_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    ticket_id: Mapped[str] = mapped_column(ForeignKey("tickets.id"), index=True)
    thread_id: Mapped[str] = mapped_column(String(36), unique=True, default=new_id)
    status: Mapped[str] = mapped_column(String(24), default="queued")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    graph_version: Mapped[str] = mapped_column(String(32), default="p0-mock-v1")
    result: Mapped[dict | None] = mapped_column(JSON)
    input_data: Mapped[dict | None] = mapped_column(JSON)
    model_config_snapshot: Mapped[dict | None] = mapped_column(JSON)
    metrics: Mapped[list | None] = mapped_column(JSON)
    error_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TicketMessage(Base):
    __tablename__ = "ticket_messages"
    __table_args__ = (UniqueConstraint("ticket_id", "client_message_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    ticket_id: Mapped[str] = mapped_column(ForeignKey("tickets.id"), index=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("agent_runs.id"))
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text)
    order_id: Mapped[str | None] = mapped_column(String(64))
    client_message_id: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class OutboxEvent(Base):
    __tablename__ = "outbox_events"
    __table_args__ = (Index("ix_outbox_pending", "completed_at", "last_sent_at"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(ForeignKey("agent_runs.id"), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
