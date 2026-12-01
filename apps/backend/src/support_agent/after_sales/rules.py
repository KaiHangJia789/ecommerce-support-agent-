"""作用：仅使用订单事实与结构化政策计算资格、整数金额及精确截止时间。"""

import re
from datetime import timedelta

from support_agent.knowledge.retrieval import as_utc

RULE_VERSION = "p2-rules-v1"
FACT_FIELDS = (
    "id",
    "shipment_status",
    "paid_minor",
    "currency",
    "paid_at",
    "delivered_at",
    "category",
    "returnable",
    "item_condition",
    "refunded_minor",
    "return_status",
    "fact_version",
)
REASONS = {
    "facts_unknown": "订单事实不完整，需要人工核实。",
    "currency_mismatch": "当前合成政策只支持匹配的 CNY 订单。",
    "not_eligible": "订单状态或商品条件不满足该模拟操作资格。",
    "deadline_expired": "已超过政策允许的申请期限。",
    "future_timestamp": "订单时间矛盾，需要人工核实。",
    "amount_invalid": "申请金额必须是有效整数分且不超过剩余额度及单次上限。",
    "rule_missing": "现有政策没有覆盖该动作。",
    "manual_review_required": "存在破损或签收争议，需要人工核实。",
}


def requires_manual_review(order, message):
    """功能：阻止争议或破损诉求自动生成方案。输入：订单与客户消息历史。输出：是否须人工核实。"""
    if re.search(r"破损|损坏|争议|damaged|broken|disput", message, re.I):
        return True
    return bool(
        order
        and order.shipment_status == "delivered"
        and re.search(
            r"没(?:有)?收(?:到|货)|未收(?:到|货)|没(?:有)?拿到|未签收|"
            r"not received|didn.t receive",
            message,
            re.I,
        )
    )


def order_facts(order):
    """功能：规范化资格相关事实。输入：订单。输出：可计算摘要的事实字典。"""
    result = {field: getattr(order, field) for field in FACT_FIELDS}
    for field in ("paid_at", "delivered_at"):
        if result[field] is not None:
            result[field] = as_utc(result[field]).isoformat()
    return result


def evaluate_order(order, rule, action, requested_amount_minor, now):
    """功能：确定性判断售后资格。输入：订单/规则/动作/请求分金额/UTC 时间。输出：结果字典。"""

    def refuse(code):
        """功能：构造无执行参数的拒绝。输入：安全原因码。输出：资格结果。"""
        return {"eligible": False, "reason_code": code, "reason": REASONS[code]}

    if (
        not rule
        or rule.get("action") != action
        or action not in ("simulate_refund", "simulate_return")
    ):
        return refuse("rule_missing")
    if order is None or order.paid_minor is None or order.paid_at is None:
        return refuse("facts_unknown")
    if order.currency != "CNY" or order.currency != rule["currency"]:
        return refuse("currency_mismatch")
    if order.refunded_minor is None or order.paid_minor <= 0:
        return refuse("facts_unknown")
    now = as_utc(now)
    if as_utc(order.paid_at) > now:
        return refuse("future_timestamp")
    remaining = order.paid_minor - order.refunded_minor
    if remaining <= 0 or order.return_status != "none":
        return refuse("not_eligible")
    if action == "simulate_refund":
        if order.shipment_status != "not_shipped":
            return refuse("not_eligible")
        start = as_utc(order.paid_at)
        amount = remaining if requested_amount_minor is None else requested_amount_minor
        if type(amount) is not int or not 0 < amount <= min(remaining, rule["max_amount_minor"]):
            return refuse("amount_invalid")
        expected = amount
    else:
        if order.delivered_at is None or order.returnable is None or order.category is None:
            return refuse("facts_unknown")
        if (
            order.shipment_status != "delivered"
            or order.returnable is not True
            or order.category != "ordinary"
            or order.item_condition != "unused"
        ):
            return refuse("not_eligible")
        start = as_utc(order.delivered_at)
        if start < as_utc(order.paid_at):
            return refuse("future_timestamp")
        if requested_amount_minor is not None and (
            type(requested_amount_minor) is not int or requested_amount_minor != 0
        ):
            return refuse("amount_invalid")
        amount, expected = 0, remaining
    if start > now:
        return refuse("future_timestamp")
    deadline = start + timedelta(days=rule["window_days"])
    if now > deadline:
        return refuse("deadline_expired")
    return {
        "eligible": True,
        "action": action,
        "amount_minor": amount,
        "expected_refund_minor": expected,
        "currency": "CNY",
        "deadline_at": deadline.isoformat(),
        "rule_version": RULE_VERSION,
        "reason": "资格与金额已经代码核验，尚未批准或执行。",
    }
