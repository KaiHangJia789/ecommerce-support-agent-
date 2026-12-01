"""作用：验证初始化重启不会重置订单日期、模拟资金或已发布政策。"""

from support_agent.domain.models import Order
from support_agent.initialize import seed_orders


def test_restart_preserves_order_facts_and_simulated_effects(factory):
    """功能：重复初始化保留事实和效果。输入：已有演示数据。输出：完全相同的事实。"""
    seed_orders(factory, after_sales_enabled=True)
    with factory.begin() as session:
        order = session.get(Order, "DEMO-2001")
        original_paid_at = order.paid_at
        order.refunded_minor, order.fact_version = 1000, 2
    seed_orders(factory, after_sales_enabled=True)
    with factory() as session:
        order = session.get(Order, "DEMO-2001")
        assert order.paid_at == original_paid_at
        assert (order.refunded_minor, order.fact_version) == (1000, 2)
        assert session.get(Order, "DEMO-2003").paid_at < original_paid_at
        assert session.get(Order, "DEMO-2004").refunded_minor == 10000
