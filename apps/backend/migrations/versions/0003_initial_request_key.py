"""作用：为首条提交添加数据库唯一幂等键；P0 历史由持锁服务按需补齐。"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    """功能：添加可选的首条请求唯一键。输入：迁移上下文。输出：None，更新数据库结构。"""
    op.add_column("tickets", sa.Column("client_request_id", sa.String(36), nullable=True))
    op.create_unique_constraint("uq_tickets_client_request_id", "tickets", ["client_request_id"])


def downgrade():
    """功能：移除首条请求幂等键。输入：迁移上下文。输出：None，移除列与约束。"""
    op.drop_constraint("uq_tickets_client_request_id", "tickets", type_="unique")
    op.drop_column("tickets", "client_request_id")
