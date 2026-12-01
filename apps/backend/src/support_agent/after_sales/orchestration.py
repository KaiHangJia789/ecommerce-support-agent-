"""作用：运行版本化售后图，以 advisory lock 串行推进检查点，短事务保存暂停/恢复状态。"""

import hashlib
from contextlib import contextmanager, nullcontext
from uuid import NAMESPACE_URL, uuid5

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command
from sqlalchemy import select, text

from support_agent.after_sales.audit import audit
from support_agent.after_sales.models import Operation, Proposal
from support_agent.after_sales.proposals import create_proposal
from support_agent.after_sales.workflow import ApprovalState, build_approval_graph
from support_agent.agents.text_workflow import TextState, build_text_graph
from support_agent.domain.models import Order, OutboxEvent, Run, Ticket, TicketMessage, utc_now
from support_agent.knowledge.embeddings import get_embedder
from support_agent.knowledge.models import PolicyCatalog
from support_agent.knowledge.retrieval import retrieve
from support_agent.providers.text import ModelError, TextClient

GRAPH_VERSION = "p2-after-sales-v1"


class AfterSalesState(TextState, ApprovalState, total=False):
    run_id: str
    proposal: dict
    eligibility: dict


@contextmanager
def run_lock(factory, run_id):
    """功能：按运行持有会话级互斥。输入：工厂与 run。输出：是否取得锁，退出自动释放。"""
    engine = factory.kw["bind"]
    if engine.dialect.name != "postgresql":
        yield True
        return
    identity = int.from_bytes(hashlib.sha256(run_id.encode()).digest()[:8], "big", signed=True)
    with engine.connect() as connection:
        acquired = connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": identity})
        connection.commit()
        try:
            yield acquired
        finally:
            if acquired:
                connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": identity})
                connection.commit()


def build_after_sales_graph(checkpointer, *, factory, settings, client=None, observer=None):
    """功能：构建检索、方案、审批与执行全图。输入：依赖。输出：保留子图检查点的工作流。"""

    def lookup(order_id):
        """功能：读取合成订单物流事实。输入：订单编号。输出：只读字典或 None。"""
        with factory() as session:
            order = session.get(Order, order_id)
            return (
                {"order_id": order.id, "shipment_status": order.shipment_status} if order else None
            )

    def policy_lookup(state):
        """功能：检索活动政策并提供给模型。输入：分类状态。输出：有出处证据。"""
        with observer.span("policy-retrieval", "retriever") if observer else nullcontext():
            with factory() as session:
                return retrieve(
                    session,
                    state.get("latest_message", state["message"]),
                    mode=settings.rag_mode,
                    embedder=get_embedder(settings),
                )

    def prepare(state):
        """功能：按代码资格创建方案。输入：分类与检索事实。输出：待批方案或保守答复。"""
        with factory() as session:
            run = session.get(Run, state["run_id"])
            requested = run.input_data.get("requested_action")
            amount = run.input_data.get("requested_amount_minor")
        question = state.get("latest_message", state["message"])
        if not requested and any(
            word in question for word in ("政策", "条件是什么", "几天", "规则")
        ):
            notes = state.get("citations", [])
            reply = "\n".join(
                f"依据 {note['source']} / {note['version']} / {note['section']}：{note['text']}"
                for note in notes
            )
            return {
                "reply": reply or "现有政策没有覆盖该问题，请人工核实。",
                "ticket_status": "resolved" if notes else "awaiting_agent",
                "action": "policy_information",
                "reason": "依据当前有效政策的检索结果答复。",
                "steps": state["steps"] + ["policy_rules"],
            }
        action = requested or {"refund": "simulate_refund", "return": "simulate_return"}.get(
            state["intent"]
        )
        if not action or state.get("order_conflict") or state.get("needs_details"):
            return {"steps": state["steps"] + ["policy_rules"]}
        with observer.span("policy-rules", "tool") if observer else nullcontext():
            proposal = create_proposal(
                factory,
                run_id=state["run_id"],
                action=action,
                requested_amount_minor=amount,
                order_id=state.get("order_id"),
                evidence=state.get("citations", []),
            )
        if not proposal.get("proposal_id"):
            return {
                "eligibility": proposal,
                "ticket_status": "awaiting_agent",
                "action": "handoff",
                "reason": proposal["reason"],
                "reply": proposal["reason"] + "尚未批准或执行任何售后操作。",
                "steps": state["steps"] + ["policy_rules"],
            }
        snapshot = proposal["snapshot"]
        evidence = snapshot["evidence"]
        return {
            "proposal_id": proposal["proposal_id"],
            "proposal": proposal,
            "action": action,
            "ticket_status": "waiting_approval",
            "reason": "资格与政策依据已经代码核验，等待授权人员审批。",
            "reply": f"根据 {evidence['source']} 的 {evidence['section']} 条款，"
            f"形成待审批的模拟方案：{snapshot['amount_minor'] / 100:.2f} CNY。"
            "尚未执行，须授权人员核对具体方案后批准。",
            "citations": state["citations"]
            if any(note["chunk_id"] == evidence["chunk_id"] for note in state["citations"])
            else state["citations"] + [evidence],
            "steps": state["steps"] + ["policy_rules", "proposal"],
        }

    def route(state):
        """功能：仅有代码方案才能进入审批。输入：状态。输出：后继节点。"""
        return "authorize" if state.get("proposal_id") else END

    def finish(state):
        """功能：按数据库决定展示最终结果。输入：恢复结果。输出：真实模拟状态说明。"""
        if state.get("operation"):
            return {
                "reply": state["operation"]["reply"],
                "ticket_status": "simulated_completed",
                "reason": "具体方案已获批准，模拟结果已登记。",
                "steps": state["steps"] + ["approval", "simulate_execute"],
            }
        stale = state.get("decision") == "superseded"
        return {
            "reply": "方案已经失效，请重新生成并审批。"
            if stale
            else "授权人员已拒绝该方案，未执行任何模拟售后操作。",
            "ticket_status": "awaiting_agent" if stale else "rejected",
            "reason": "方案已失效，须生成新方案。" if stale else "授权人员已拒绝该快照。",
            "steps": state["steps"] + ["approval"],
        }

    graph = StateGraph(AfterSalesState)
    graph.add_node(
        "analyse",
        build_text_graph(
            None, client=client, lookup=lookup, observer=observer, policy_lookup=policy_lookup
        ),
    )
    graph.add_node("prepare", prepare)
    graph.add_node("authorize", build_approval_graph(None, factory=factory, observer=observer))
    graph.add_node("finish", finish)
    graph.add_edge(START, "analyse")
    graph.add_edge("analyse", "prepare")
    graph.add_conditional_edges("prepare", route)
    graph.add_edge("authorize", "finish")
    graph.add_edge("finish", END)
    return graph.compile(checkpointer=checkpointer)


def execute_after_sales_run(run_id, factory, checkpointer, settings, *, client=None, observer=None):
    """功能：串行推进或恢复 P2 图，暂停不占 Worker。输入：运行与依赖。输出：None。"""
    with run_lock(factory, run_id) as acquired:
        if not acquired:
            return
        with factory() as session:
            run = session.get(Run, run_id)
            if run is None or run.status in ("succeeded", "failed", "superseded"):
                return
            config = {"configurable": {"thread_id": run.thread_id}}
            data = dict(run.input_data, run_id=run.id)
            snapshot = run.model_config_snapshot
        graph = build_after_sales_graph(
            checkpointer, factory=factory, settings=settings, client=client, observer=observer
        )
        saved = graph.get_state(config)
        if not saved.values or "analyse" in saved.next:
            from support_agent.services.tickets import model_snapshot

            if snapshot != model_snapshot(settings):
                raise ModelError("model_config_changed")
            if client is None and settings.model_provider != "mock":
                client = TextClient(settings, observer=observer)
                graph = build_after_sales_graph(
                    checkpointer,
                    factory=factory,
                    settings=settings,
                    client=client,
                    observer=observer,
                )
        with factory.begin() as session:
            ticket_id = session.scalar(select(Run.ticket_id).where(Run.id == run_id))
            session.scalar(select(Ticket).where(Ticket.id == ticket_id).with_for_update())
            run = session.scalar(select(Run).where(Run.id == run_id).with_for_update())
            if run.status in ("succeeded", "failed", "superseded"):
                return
            run.status = "running"
            run.attempts += 1
        try:
            with (
                observer.span("support-after-sales", "chain", run_id=run_id)
                if observer
                else nullcontext()
            ):
                if saved.values and saved.next:
                    result = graph.invoke(
                        Command(resume=True)
                        if any(task.interrupts for task in saved.tasks)
                        else None,
                        config,
                    )
                elif saved.values:
                    result = saved.values
                else:
                    result = graph.invoke(data, config)
        except Exception as error:
            from support_agent.tasks.execution import merge_metrics

            checkpoint_metrics = saved.values.get("model_calls", [])
            try:
                checkpoint_metrics = graph.get_state(config).values.get("model_calls", [])
            except Exception:
                pass
            error.call_metrics = merge_metrics(
                checkpoint_metrics, list(client.metrics) if client else []
            )
            raise
        result.pop("__interrupt__", None)
        paused = bool(graph.get_state(config).next)
        with factory.begin() as session:
            ticket_id = session.scalar(select(Run.ticket_id).where(Run.id == run_id))
            session.scalar(select(PolicyCatalog).where(PolicyCatalog.id == 1).with_for_update())
            ticket = session.scalar(select(Ticket).where(Ticket.id == ticket_id).with_for_update())
            if ticket is None:
                return
            if ticket.order_id:
                session.scalar(select(Order).where(Order.id == ticket.order_id).with_for_update())
            proposal = session.scalar(
                select(Proposal).where(Proposal.run_id == run_id).with_for_update()
            )
            run = session.scalar(select(Run).where(Run.id == run_id).with_for_update())
            if run.status == "superseded":
                return
            result["ticket_status"] = "waiting_approval" if paused else result["ticket_status"]
            run.result = result
            from support_agent.tasks.execution import merge_metrics

            run.metrics = merge_metrics(
                run.metrics, result.get("model_calls", []), list(client.metrics) if client else []
            )
            run.status = "waiting_approval" if paused else "succeeded"
            run.finished_at = None if paused else utc_now()
            run.error_code = None
            ticket.status = result["ticket_status"]
            if result.get("order_id") and not result.get("order_conflict"):
                ticket.order_id = result["order_id"]
            event = session.scalar(select(OutboxEvent).where(OutboxEvent.run_id == run_id))
            if paused and proposal and proposal.status in ("approved", "rejected"):
                run.status = "queued"
                event.completed_at, event.last_sent_at = None, None
            else:
                event.completed_at = utc_now()
            if not paused:
                message_id = str(uuid5(NAMESPACE_URL, f"p2:{run_id}:reply"))
                if session.get(TicketMessage, message_id) is None:
                    session.add(
                        TicketMessage(
                            id=message_id,
                            ticket_id=ticket.id,
                            run_id=run_id,
                            role="assistant",
                            content=result["reply"],
                        )
                    )
            audit(
                session,
                "run_paused" if paused else "run_completed",
                ticket_id=ticket.id,
                data={"run_id": run_id, "status": run.status},
            )


def record_after_sales_failure(run_id, factory, error_code, metrics=None):
    """功能：以业务锁序记录故障与有限重试。输入：运行、安全错误码、指标。输出：None。"""
    from support_agent.tasks.execution import merge_metrics

    with factory.begin() as session:
        session.scalar(select(PolicyCatalog).where(PolicyCatalog.id == 1).with_for_update())
        ticket_id = session.scalar(select(Run.ticket_id).where(Run.id == run_id))
        ticket = session.scalar(select(Ticket).where(Ticket.id == ticket_id).with_for_update())
        proposal = session.scalar(
            select(Proposal).where(Proposal.run_id == run_id).with_for_update()
        )
        run = session.scalar(select(Run).where(Run.id == run_id).with_for_update())
        if run is None or run.status in ("succeeded", "failed", "superseded", "waiting_approval"):
            return
        if run.status != "running":
            run.attempts += 1
        run.error_code, run.metrics = error_code, merge_metrics(run.metrics, metrics)
        run.status = "failed" if run.attempts >= 3 else "queued"
        if proposal:
            operation = session.get(Operation, proposal.operation_id)
            if operation.status != "succeeded":
                operation.attempts += 1
                operation.error_code = error_code
                operation.status = "failed" if run.status == "failed" else "retryable_failed"
            audit(
                session,
                "operation_failed",
                ticket_id=ticket_id,
                data={
                    "operation_id": operation.id,
                    "error_code": error_code,
                    "attempt": operation.attempts,
                },
            )
        else:
            audit(
                session,
                "run_failed",
                ticket_id=ticket_id,
                data={"run_id": run_id, "error_code": error_code, "attempt": run.attempts},
            )
        if run.status == "failed":
            run.finished_at = utc_now()
            ticket.status = "awaiting_agent"
            event = session.scalar(select(OutboxEvent).where(OutboxEvent.run_id == run_id))
            event.completed_at = utc_now()
