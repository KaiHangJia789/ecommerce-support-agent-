"""作用：增加 P1 输入/模型快照、调用指标和会话消息；保留旧运行的空快照兼容。"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    """功能：迁移 P1 运行和消息结构。输入：Alembic 上下文。输出：None，添加表/列。"""
    for name in ("input_data", "model_config_snapshot", "metrics"):
        op.add_column("agent_runs", sa.Column(name, sa.JSON(), nullable=True))
    op.create_table(
        "ticket_messages",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("ticket_id", sa.String(36), sa.ForeignKey("tickets.id"), nullable=False),
        sa.Column("run_id", sa.String(36), sa.ForeignKey("agent_runs.id"), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("order_id", sa.String(64)),
        sa.Column("client_message_id", sa.String(36)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("ticket_id", "client_message_id"),
    )
    op.create_index("ix_ticket_messages_ticket_id", "ticket_messages", ["ticket_id"])


def downgrade():
    """功能：移除 P1 新增结构。输入：迁移上下文。输出：None；会删除消息与快照。"""
    op.drop_table("ticket_messages")
    for name in ("input_data", "model_config_snapshot", "metrics"):
        op.drop_column("agent_runs", name)
