"""作用：追加业务审计事件，业务接口不提供审计修改或删除。"""

from datetime import datetime

from sqlalchemy import JSON, DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from support_agent.domain.models import Base, utc_now


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    ticket_id: Mapped[str | None] = mapped_column(String(36), index=True)
    actor: Mapped[str] = mapped_column(String(100))
    event: Mapped[str] = mapped_column(String(64))
    data: Mapped[dict] = mapped_column(JSON)


def audit(session, event, *, ticket_id=None, actor="system", data=None):
    """功能：在调用者事务中追加审计。输入：会话、事件、对象与安全数据。输出：None。"""
    session.add(AuditEvent(ticket_id=ticket_id, actor=actor, event=event, data=data or {}))
