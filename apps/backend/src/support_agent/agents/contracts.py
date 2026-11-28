"""作用：定义文本 Agent 的严格输出结构，拒绝未知意图、动作及额外字段。"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Intent = Literal["logistics", "refund", "return", "damage", "other"]
Action = Literal["ask_customer", "explain_logistics", "handoff"]


class Classification(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    intent: Intent
    order_id: str | None = Field(default=None, max_length=64)
    needs_details: bool = False


class Recommendation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Action
    reason: str = Field(min_length=1, max_length=600)


class Reply(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    reply: str = Field(min_length=1, max_length=1600)
