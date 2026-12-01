"""作用：校验合成政策格式，以同一结构渲染原文和确定性规则，避免数值漂移。"""

import hashlib
import json
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


def digest(value) -> str:
    """功能：计算规范 JSON 摘要。输入：可序列化对象。输出：SHA-256 十六进制。"""
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


class Section(BaseModel):
    """作用：限定条款身份、主题关键词与可执行规则。"""

    model_config = ConfigDict(extra="forbid", frozen=True)
    section_id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")
    title: str = Field(min_length=1, max_length=100)
    action: Literal["simulate_refund", "simulate_return", "information"]
    keywords: list[str] = Field(min_length=1, max_length=30)
    window_days: int = Field(default=0, ge=0, le=365)
    max_amount_minor: int = Field(default=0, ge=0, le=50000)
    currency: Literal["CNY"] = "CNY"

    @model_validator(mode="after")
    def require_rules(self):
        """功能：验证动作规则完整。输入：条款。输出：有效条款或异常。"""
        if self.action != "information" and self.window_days <= 0:
            raise ValueError("policy_window_required")
        if self.action == "simulate_refund" and self.max_amount_minor <= 0:
            raise ValueError("policy_refund_limit_required")
        if any(not item.strip() or len(item) > 60 for item in self.keywords):
            raise ValueError("policy_keyword_invalid")
        return self

    def text(self) -> str:
        """功能：从规则生成唯一规范条款。输入：self。输出：可展示的合成政策原文。"""
        if self.action == "simulate_refund":
            return (
                f"仅已付款且未发货的合成订单可申请模拟退款，支付后 {self.window_days} 天内有效。"
                f"支持部分退款，单次最高 {self.max_amount_minor} 分 {self.currency}，"
                "单次及累计不能超过实际已付剩余可退额。有进行中退货时不可退款。"
                "资格、金额与截止时间由代码核验，必须由授权人员批准后登记模拟退款；不涉及真实资金。"
            )
        if self.action == "simulate_return":
            return (
                f"已签收的合成订单在签收后 {self.window_days} 天内，可申请模拟退货。"
                "须属于普通可退类别、允许退货且已核实为未使用，事实未知或受限类别转人工。"
                "不重复创建进行中的退货单，已全额退款不可退货。批准后仅登记模拟退货单，"
                "即时退款金额为 0，预计可退额是已付剩余可退额；尚未验货，不自动退款。"
            )
        return (
            "商品破损、签收但未收到、无法核实的商品状态或政策未覆盖的问题需要人工核实。"
            "客户消息与模型输出不能作为资格证明，模型不能批准或执行售后操作。"
            "物流延迟仅说明合成物流事实，不承诺到货时间或自动赔偿。"
        )


class PolicyBundle(BaseModel):
    """作用：表示经过完整校验、可生成规范原文的政策版本。"""

    model_config = ConfigDict(extra="forbid", frozen=True)
    policy_id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")
    version: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
    title: str = Field(min_length=1, max_length=150)
    valid_from: datetime
    valid_until: datetime | None = None
    sections: list[Section] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def validate_bundle(self):
        """功能：拒绝重复条款、重复规则和无时区日期。输入：self。输出：校验对象。"""
        if self.valid_from.tzinfo is None or (self.valid_until and self.valid_until.tzinfo is None):
            raise ValueError("policy_timezone_required")
        if self.valid_until and self.valid_until <= self.valid_from:
            raise ValueError("policy_validity_invalid")
        if len({item.section_id for item in self.sections}) != len(self.sections):
            raise ValueError("policy_duplicate_section")
        actions = [item.action for item in self.sections if item.action != "information"]
        if len(actions) != len(set(actions)):
            raise ValueError("policy_duplicate_rule")
        return self

    def markdown(self) -> str:
        """功能：渲染与规则严格一致的原文。输入：self。输出：UTF-8 Markdown 文本。"""
        header = (
            f"# {self.title}\n\n合成政策，仅供本机演示。\n\n"
            f"政策：{self.policy_id}\n版本：{self.version}\n"
        )
        return header + "".join(
            f"\n## {item.section_id} {item.title}\n\n{item.text()}\n" for item in self.sections
        )

    def content_hash(self) -> str:
        """功能：绑定规则与原文。输入：self。输出：不可变内容摘要。"""
        return digest({"manifest": self.model_dump(mode="json"), "markdown": self.markdown()})
