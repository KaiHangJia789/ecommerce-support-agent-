"""作用：组织分类、只读订单查询、建议和回复节点；业务状态与动作始终由代码约束。"""

import re
from contextlib import nullcontext
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from support_agent.agents.contracts import Classification, Recommendation, Reply
from support_agent.agents.knowledge import retrieve_note
from support_agent.agents.prompts import PROMPT_VERSION
from support_agent.agents.workflow import classify as classify_mock

GRAPH_VERSION = "p1-text-v1"


class TextState(TypedDict, total=False):
    message: str
    latest_message: str
    order_id: str | None
    explicit_order_id: str | None
    shipment_status: str | None
    intent: str
    mode: str
    reply: str
    ticket_status: str
    state_schema_version: int
    needs_details: bool
    order_conflict: bool
    action: str
    reason: str
    citations: list[dict]
    steps: list[str]
    model_calls: list[dict]
    prompt_version: str
    reply_guarded: bool


def safe_reply(state: dict) -> str:
    """功能：从确定事实构造保底回复。输入：图状态。输出：不承诺交易效果的中文说明。"""
    if state["action"] == "ask_customer":
        return "请补充或核对合成订单号（DEMO-1001/DEMO-1002）及具体问题，方便继续处理。"
    if state["action"] == "handoff":
        return "您的售后诉求需要人工核实，当前仅形成处理建议，尚未执行退款、退货或赔偿。"
    status = {"delayed": "运输延迟", "delivered": "已签收"}.get(
        state.get("shipment_status"), "待核实"
    )
    return (
        f"合成订单 {state.get('order_id')} 的物流状态为{status}。未联系真实物流，不承诺到达时间。"
    )


def build_text_graph(checkpointer, *, client=None, lookup=None, observer=None, policy_lookup=None):
    """功能：组装可恢复文本多 Agent 图。输入：检查点、模型、只读查询及观测。输出：编译图。"""

    def observe(name, kind="agent"):
        """功能：创建非阻断观测上下文。输入：节点名和类型。输出：上下文管理器。"""
        return observer.span(name, kind) if observer else nullcontext()

    def classify(state):
        """功能：识别意图并校验订单来源。输入：消息状态。输出：分类、模式及来源约束。"""
        with observe("classify"):
            start = len(client.metrics) if client else 0
            latest = state.get("latest_message", state["message"])
            extracted = {
                item.upper()
                for item in re.findall(r"(?<![A-Za-z0-9_-])DEMO-\d+(?![A-Za-z0-9_-])", latest, re.I)
            }
            if client:
                value = client.generate(
                    "classify",
                    Classification,
                    {
                        "customer_message": latest,
                        "conversation_context": state["message"],
                        "known_order_id": state.get("order_id"),
                    },
                )
            else:
                # A follow-up can change topics; bare details keep the earlier question.
                current_intent = classify_mock({"message": latest})["intent"]
                value = Classification(
                    intent=current_intent
                    if current_intent != "other"
                    else classify_mock(state)["intent"],
                    order_id=next(iter(extracted)) if len(extracted) == 1 else None,
                    needs_details=state["message"].strip() in ("你好", "您好", "hi"),
                )
            candidate = value.order_id
            if candidate and not re.search(
                rf"(?<![A-Za-z0-9_-]){re.escape(candidate)}(?![A-Za-z0-9_-])",
                latest,
                re.I,
            ):
                candidate = None
            # Current form confirmation and inherited order have distinct provenance.
            explicit = state.get("explicit_order_id", state.get("order_id"))
            confirmed = explicit or state.get("order_id")
            conflict = len(extracted) > 1 or bool(
                confirmed and any(item != confirmed.upper() for item in extracted)
            )
            conflict = conflict or bool(
                confirmed and candidate and confirmed.upper() != candidate.upper()
            )
            return {
                "intent": value.intent,
                "order_id": confirmed or candidate,
                "needs_details": value.needs_details
                or (
                    value.intent == "other"
                    and (
                        not re.sub(
                            r"DEMO-\d+|订单号?|我的|编号|是|[\s，。,:：]", "", latest, flags=re.I
                        )
                        or latest.strip().lower() in ("你好", "您好", "hi", "咨询")
                    )
                ),
                "order_conflict": conflict,
                "mode": "openai_compatible" if client else "mock",
                "state_schema_version": 2,
                "prompt_version": PROMPT_VERSION,
                "steps": ["classify"],
                "model_calls": list(client.metrics[start:]) if client else [],
            }

    def lookup_order(state):
        """功能：只读查询已确认订单并检索说明。输入：分类状态。输出：物流事实和引用。"""
        with observe("lookup_order", "tool"):
            order = (
                lookup(state["order_id"])
                if lookup and state.get("order_id") and not state.get("order_conflict")
                else None
            )
            shipment = order["shipment_status"] if order else None
            return {
                "shipment_status": shipment,
                "citations": policy_lookup(state) if policy_lookup else retrieve_note(shipment),
                "steps": state["steps"] + ["lookup_order"],
            }

    def recommend(state):
        """功能：限定可用动作后请求建议。输入：订单事实及意图。输出：固定路由、建议和指标。"""
        with observe("recommend"):
            if (
                not state.get("shipment_status")
                or state.get("needs_details")
                or state.get("order_conflict")
            ):
                action, status = "ask_customer", "waiting_customer"
            elif state.get("shipment_status") == "delivered" and re.search(
                r"没(?:有)?收(?:到|货)|未收(?:到|货)|没(?:有)?拿到|未签收|"
                r"not received|didn.t receive",
                state.get("latest_message", state["message"]),
                re.I,
            ):
                action, status = "handoff", "awaiting_agent"
            elif state["intent"] == "logistics":
                action, status = "explain_logistics", "resolved"
            else:
                action, status = "handoff", "awaiting_agent"
            reason = {
                "ask_customer": "订单或问题信息不足，需要客户确认。",
                "explain_logistics": "仅解释已查询的合成物流状态。",
                "handoff": "本阶段售后处置需要人工核实。",
            }[action]
            start = len(client.metrics) if client else 0
            if client:
                value = client.generate(
                    "recommend",
                    Recommendation,
                    {
                        "intent": state["intent"],
                        "allowed_actions": [action],
                        "shipment_status": state.get("shipment_status"),
                        "notes": state["citations"],
                        "verified_reason": reason,
                    },
                )
                # Only verified reasons may reach the customer-facing result.
                if value.action == action and value.reason in [reason] + [
                    note["text"] for note in state["citations"]
                ]:
                    reason = value.reason
            return {
                "action": action,
                "ticket_status": status,
                "reason": reason,
                "steps": state["steps"] + ["recommend"],
                "model_calls": state["model_calls"] + (client.metrics[start:] if client else []),
            }

    def reply(state):
        """功能：生成并约束回复草稿。输入：核实状态与建议。输出：回复、安全标记及指标。"""
        with observe("reply"):
            text, guarded = safe_reply(state), False
            start = len(client.metrics) if client else 0
            if client:
                value = client.generate(
                    "reply",
                    Reply,
                    {
                        "verified_context": {
                            "order_id": state.get("order_id"),
                            "shipment_status": state.get("shipment_status"),
                            "action": state["action"],
                            "reason": state["reason"],
                            "notes": state["citations"],
                            "required_reply": text,
                        }
                    },
                )
                # A keyword deny-list cannot prove facts. Permit only verified templates.
                allowed = {text, "您好，" + text, "您好。" + text}
                guarded = value.reply.strip() not in allowed
                if not guarded:
                    text = value.reply.strip()
            prefix = "【模拟演示】" if client is None else "【真实模型 · 合成订单】"
            return {
                "reply": prefix + text,
                "reply_guarded": guarded,
                "steps": state["steps"] + ["reply"],
                "model_calls": state["model_calls"] + (client.metrics[start:] if client else []),
            }

    builder = StateGraph(TextState)
    for name, function in (
        ("classify", classify),
        ("lookup_order", lookup_order),
        ("recommend", recommend),
        ("reply", reply),
    ):
        builder.add_node(name, function)
    builder.add_edge(START, "classify")
    builder.add_edge("classify", "lookup_order")
    builder.add_edge("lookup_order", "recommend")
    builder.add_edge("recommend", "reply")
    builder.add_edge("reply", END)
    return builder.compile(checkpointer=checkpointer)
