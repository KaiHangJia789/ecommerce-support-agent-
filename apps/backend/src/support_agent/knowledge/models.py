"""作用：持久化不可变政策、独立索引身份、条款向量与活动目录。"""

from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from support_agent.domain.models import Base


class PolicyVersion(Base):
    __tablename__ = "policy_versions"
    __table_args__ = (UniqueConstraint("policy_id", "version"),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    policy_id: Mapped[str] = mapped_column(String(64))
    version: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(150))
    source: Mapped[str] = mapped_column(String(160))
    markdown: Mapped[str] = mapped_column(Text)
    manifest: Mapped[dict] = mapped_column(JSON)
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PolicyChunk(Base):
    __tablename__ = "policy_chunks"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    version_id: Mapped[str] = mapped_column(ForeignKey("policy_versions.id"), index=True)
    section: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(100))
    text: Mapped[str] = mapped_column(Text)
    keywords: Mapped[list] = mapped_column(JSON)
    rule: Mapped[dict] = mapped_column(JSON)


class PolicyIndex(Base):
    __tablename__ = "policy_indexes"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    version_id: Mapped[str] = mapped_column(ForeignKey("policy_versions.id"))
    model_id: Mapped[str] = mapped_column(String(255))
    dimension: Mapped[int] = mapped_column(Integer)
    ready: Mapped[bool] = mapped_column(Boolean, default=False)


class PolicyEmbedding(Base):
    __tablename__ = "policy_embeddings"
    __table_args__ = (UniqueConstraint("index_id", "chunk_id"),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    index_id: Mapped[str] = mapped_column(ForeignKey("policy_indexes.id"), index=True)
    chunk_id: Mapped[str] = mapped_column(ForeignKey("policy_chunks.id"))
    vector: Mapped[list] = mapped_column(Vector().with_variant(JSON(), "sqlite"))


class PolicyCatalog(Base):
    __tablename__ = "policy_catalog"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    version_id: Mapped[str | None] = mapped_column(ForeignKey("policy_versions.id"))
    index_id: Mapped[str | None] = mapped_column(ForeignKey("policy_indexes.id"))
    mode: Mapped[str] = mapped_column(String(16), default="lexical")
