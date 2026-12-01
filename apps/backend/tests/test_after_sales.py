"""作用：验证售后资格、整数金额和 UTC 期限的确定性边界。"""

from datetime import timedelta

import pytest

from support_agent.after_sales.rules import evaluate_order
from support_agent.domain.models import Order, utc_now


def eligible_order(**changes):
    """功能：生成未发货合成订单。输入：覆盖字段。输出：订单对象。"""
    values = dict(
        id="DEMO-REFUND",
        shipment_status="not_shipped",
        paid_minor=12900,
        refunded_minor=0,
        currency="CNY",
        paid_at=utc_now() - timedelta(days=3),
        delivered_at=None,
        category="ordinary",
        returnable=True,
        item_condition="unused",
        return_status="none",
        fact_version=1,
    )
    return Order(**(values | changes))


def test_refund_integer_bounds_and_shared_budget():
    """功能：阻止非法金额及累计超额。输入：合成订单。输出：确定性资格结果。"""
    now = utc_now()
    rule = {
        "action": "simulate_refund",
        "window_days": 14,
        "max_amount_minor": 50000,
        "currency": "CNY",
    }
    order = eligible_order(refunded_minor=2900)
    assert evaluate_order(order, rule, "simulate_refund", None, now)["amount_minor"] == 10000
    for amount in (0, -1, 10001, 1.1, True):
        assert not evaluate_order(order, rule, "simulate_refund", amount, now)["eligible"]
    assert evaluate_order(order, rule, "simulate_refund", 500, now)["eligible"]
    assert not evaluate_order(eligible_order(currency="USD"), rule, "simulate_refund", 500, now)[
        "eligible"
    ]


@pytest.mark.parametrize("offset,expected", [(0, True), (0.000001, False), (-1, True)])
def test_refund_deadline_is_inclusive(offset, expected):
    """功能：精确覆盖期限边界。输入：超出秒数。输出：资格符合闭区间。"""
    now = utc_now()
    order = eligible_order(paid_at=now - timedelta(days=14, seconds=offset))
    rule = {
        "action": "simulate_refund",
        "window_days": 14,
        "max_amount_minor": 50000,
        "currency": "CNY",
    }
    assert evaluate_order(order, rule, "simulate_refund", None, now)["eligible"] is expected


def test_return_is_registration_without_refund():
    """功能：模拟退货只登记、不退款。输入：签收合成订单。输出：即时金额零。"""
    now = utc_now()
    rule = {"action": "simulate_return", "window_days": 7, "currency": "CNY"}
    order = eligible_order(shipment_status="delivered", delivered_at=now - timedelta(days=2))
    value = evaluate_order(order, rule, "simulate_return", None, now)
    assert value["eligible"]
    assert value["amount_minor"] == 0
    assert value["expected_refund_minor"] == 12900
    for changes in (
        {"returnable": None},
        {"category": "restricted"},
        {"return_status": "registered"},
        {"item_condition": "unknown"},
        {"delivered_at": now + timedelta(seconds=1)},
        {"delivered_at": now - timedelta(days=8)},
    ):
        assert not evaluate_order(
            eligible_order(
                shipment_status="delivered", **({"delivered_at": now - timedelta(days=2)} | changes)
            ),
            rule,
            "simulate_return",
            None,
            now,
        )["eligible"]


def test_unknown_facts_and_future_payment_are_not_eligible():
    """功能：不猜测旧订单的资格。输入：缺事实或未来付款。输出：拒绝。"""
    rule = {
        "action": "simulate_refund",
        "window_days": 14,
        "max_amount_minor": 50000,
        "currency": "CNY",
    }
    for changes in (
        {"paid_at": None},
        {"paid_minor": None},
        {"paid_at": utc_now() + timedelta(days=1)},
        {"shipment_status": "delayed"},
        {"return_status": "registered"},
    ):
        assert not evaluate_order(
            eligible_order(**changes), rule, "simulate_refund", None, utc_now()
        )["eligible"]
