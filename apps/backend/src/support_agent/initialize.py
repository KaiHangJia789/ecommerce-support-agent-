"""作用：执行数据库迁移、检查点建表与合成订单初始化。"""

from datetime import timedelta
from pathlib import Path

from alembic import command
from alembic.config import Config
from langgraph.checkpoint.postgres import PostgresSaver

from support_agent.core.config import get_settings
from support_agent.domain.models import Order, utc_now
from support_agent.knowledge.ingestion import DEFAULT_POLICY, import_bundle, load_bundle
from support_agent.knowledge.models import PolicyCatalog, PolicyVersion
from support_agent.knowledge.schemas import PolicyBundle
from support_agent.repositories.database import create_factory


def seed_orders(factory, *, after_sales_enabled):
    """功能：幂等补齐合成订单，重启不刷新日期或效果。输入：工厂/P2开关。输出：None。"""
    now = utc_now()
    with factory.begin() as session:
        for order_id, status in (("DEMO-1001", "delayed"), ("DEMO-1002", "delivered")):
            if session.get(Order, order_id) is None:
                session.add(Order(id=order_id, shipment_status=status))
        if after_sales_enabled:
            for (
                order_id,
                status,
                paid_minor,
                category,
                delivered,
                returnable,
                condition,
                age,
                refunded,
            ) in (
                ("DEMO-1001", "delayed", 12900, "ordinary", None, True, "unused", 1, 0),
                ("DEMO-1002", "delivered", 9900, "ordinary", now, True, "unused", 1, 0),
                ("DEMO-2001", "not_shipped", 29900, "ordinary", None, True, "unused", 1, 0),
                ("DEMO-2002", "delivered", 15900, "restricted", now, False, "unused", 1, 0),
                ("DEMO-2003", "not_shipped", 10000, "ordinary", None, True, "unused", 30, 0),
                ("DEMO-2004", "not_shipped", 10000, "ordinary", None, True, "unused", 1, 10000),
            ):
                order = session.get(Order, order_id)
                if order is not None and order.paid_minor is not None:
                    continue
                if order is None:
                    order = Order(id=order_id, shipment_status=status)
                    session.add(order)
                order.shipment_status = status
                order.paid_minor, order.currency = paid_minor, "CNY"
                order.paid_at = now - timedelta(days=age)
                order.delivered_at = delivered
                order.category, order.returnable = category, returnable
                order.item_condition, order.return_status = condition, "none"
                order.refunded_minor, order.fact_version = refunded, 1
        session.flush()


def main():
    """功能：迁移数据库并准备政策及合成事实。输入：环境配置。输出：初始化提示或异常。"""
    settings = get_settings()
    command.upgrade(Config(str(Path.cwd() / "alembic.ini")), "head")
    with PostgresSaver.from_conn_string(settings.checkpoint_url) as saver:
        saver.setup()
    factory = create_factory(settings)
    try:
        seed_orders(factory, after_sales_enabled=settings.after_sales_enabled)
        if settings.after_sales_enabled:
            bundle = load_bundle(DEFAULT_POLICY)
            embedder = None
            if settings.rag_mode == "hybrid":
                from support_agent.knowledge.embeddings import get_embedder

                embedder = get_embedder(settings)
            with factory() as session:
                catalog = session.get(PolicyCatalog, 1)
                needs_import = not catalog or not catalog.version_id
                if not needs_import:
                    bundle = PolicyBundle.model_validate(
                        session.get(PolicyVersion, catalog.version_id).manifest
                    )
            if needs_import or settings.rag_mode == "hybrid":
                import_bundle(
                    factory,
                    bundle,
                    mode=settings.rag_mode,
                    actor="system-bootstrap",
                    embedder=embedder,
                )
    finally:
        factory.kw["bind"].dispose()
    print("Business migrations, graph checkpoint tables and synthetic orders initialized")


if __name__ == "__main__":
    main()
