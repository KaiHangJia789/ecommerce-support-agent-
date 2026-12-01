"""作用：添加订单售后事实、不可变政策、审批方案、模拟账本和业务审计表。"""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    """功能：升级 P2 业务结构。输入：Alembic 上下文。输出：None，保留既有订单与运行。"""
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    for column in (
        sa.Column("paid_minor", sa.Integer()),
        sa.Column("currency", sa.String(3)),
        sa.Column("paid_at", sa.DateTime(timezone=True)),
        sa.Column("delivered_at", sa.DateTime(timezone=True)),
        sa.Column("category", sa.String(32)),
        sa.Column("returnable", sa.Boolean()),
        sa.Column("item_condition", sa.String(32)),
        sa.Column("refunded_minor", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("return_status", sa.String(24), nullable=False, server_default="none"),
        sa.Column("fact_version", sa.Integer(), nullable=False, server_default="1"),
    ):
        op.add_column("orders", column)
    op.create_check_constraint("ck_order_paid", "orders", "paid_minor IS NULL OR paid_minor >= 0")
    op.create_check_constraint(
        "ck_order_refunded",
        "orders",
        "refunded_minor >= 0 AND (paid_minor IS NULL OR refunded_minor <= paid_minor)",
    )
    op.create_table(
        "policy_versions",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("policy_id", sa.String(64), nullable=False),
        sa.Column("version", sa.String(64), nullable=False),
        sa.Column("title", sa.String(150), nullable=False),
        sa.Column("source", sa.String(160), nullable=False),
        sa.Column("markdown", sa.Text(), nullable=False),
        sa.Column("manifest", sa.JSON(), nullable=False),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_until", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("policy_id", "version"),
    )
    op.create_table(
        "policy_chunks",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("version_id", sa.String(64), sa.ForeignKey("policy_versions.id"), nullable=False),
        sa.Column("section", sa.String(64), nullable=False),
        sa.Column("title", sa.String(100), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("keywords", sa.JSON(), nullable=False),
        sa.Column("rule", sa.JSON(), nullable=False),
    )
    op.create_index("ix_policy_chunks_version_id", "policy_chunks", ["version_id"])
    op.create_table(
        "policy_indexes",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("version_id", sa.String(64), sa.ForeignKey("policy_versions.id"), nullable=False),
        sa.Column("model_id", sa.String(255), nullable=False),
        sa.Column("dimension", sa.Integer(), nullable=False),
        sa.Column("ready", sa.Boolean(), nullable=False),
    )
    op.create_table(
        "policy_embeddings",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("index_id", sa.String(64), sa.ForeignKey("policy_indexes.id"), nullable=False),
        sa.Column("chunk_id", sa.String(64), sa.ForeignKey("policy_chunks.id"), nullable=False),
        sa.Column("vector", Vector(), nullable=False),
        sa.UniqueConstraint("index_id", "chunk_id"),
    )
    op.create_index("ix_policy_embeddings_index_id", "policy_embeddings", ["index_id"])
    op.create_table(
        "policy_catalog",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("version_id", sa.String(64), sa.ForeignKey("policy_versions.id")),
        sa.Column("index_id", sa.String(64), sa.ForeignKey("policy_indexes.id")),
        sa.Column("mode", sa.String(16), nullable=False),
    )
    op.execute("INSERT INTO policy_catalog (id, mode) VALUES (1, 'lexical')")
    op.create_table(
        "after_sales_proposals",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "run_id", sa.String(36), sa.ForeignKey("agent_runs.id"), nullable=False, unique=True
        ),
        sa.Column("ticket_id", sa.String(36), sa.ForeignKey("tickets.id"), nullable=False),
        sa.Column("order_id", sa.String(64), sa.ForeignKey("orders.id"), nullable=False),
        sa.Column("previous_id", sa.String(36), sa.ForeignKey("after_sales_proposals.id")),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("operation_id", sa.String(36), nullable=False, unique=True),
        sa.Column("proposal_hash", sa.String(64), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_after_sales_proposals_ticket_id", "after_sales_proposals", ["ticket_id"])
    op.create_index("ix_after_sales_proposals_order_id", "after_sales_proposals", ["order_id"])
    op.create_table(
        "approval_decisions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "proposal_id",
            sa.String(36),
            sa.ForeignKey("after_sales_proposals.id"),
            nullable=False,
            unique=True,
        ),
        sa.Column("request_key", sa.String(36), nullable=False, unique=True),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("proposal_hash", sa.String(64), nullable=False),
        sa.Column("decision", sa.String(16), nullable=False),
        sa.Column("actor", sa.String(100), nullable=False),
        sa.Column("reason", sa.String(1000), nullable=False),
        sa.Column("request_id", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "after_sales_operations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "proposal_id",
            sa.String(36),
            sa.ForeignKey("after_sales_proposals.id"),
            nullable=False,
            unique=True,
        ),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("result", sa.JSON()),
        sa.Column("error_code", sa.String(64)),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "simulated_actions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "operation_id",
            sa.String(36),
            sa.ForeignKey("after_sales_operations.id"),
            nullable=False,
            unique=True,
        ),
        sa.Column("order_id", sa.String(64), sa.ForeignKey("orders.id"), nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("amount_minor", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("amount_minor >= 0", name="ck_simulated_amount"),
    )
    op.create_index("ix_simulated_actions_order_id", "simulated_actions", ["order_id"])
    op.create_table(
        "audit_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ticket_id", sa.String(36)),
        sa.Column("actor", sa.String(100), nullable=False),
        sa.Column("event", sa.String(64), nullable=False),
        sa.Column("data", sa.JSON(), nullable=False),
    )
    op.create_index("ix_audit_events_ticket_id", "audit_events", ["ticket_id"])


def downgrade():
    """功能：移除 P2 表与事实列。输入：迁移上下文。输出：None，显式回滚会删除 P2 数据。"""
    for table in (
        "audit_events",
        "simulated_actions",
        "after_sales_operations",
        "approval_decisions",
        "after_sales_proposals",
        "policy_catalog",
        "policy_embeddings",
        "policy_indexes",
        "policy_chunks",
        "policy_versions",
    ):
        op.drop_table(table)
    op.drop_constraint("ck_order_refunded", "orders")
    op.drop_constraint("ck_order_paid", "orders")
    for column in (
        "fact_version",
        "return_status",
        "refunded_minor",
        "item_condition",
        "returnable",
        "category",
        "delivered_at",
        "paid_at",
        "currency",
        "paid_minor",
    ):
        op.drop_column("orders", column)
