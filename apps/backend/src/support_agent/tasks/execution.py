"""作用：投递 outbox，串行执行版本化工作流，复用检查点并保存安全失败指标。"""

import logging
from contextlib import nullcontext
from datetime import timedelta

from sqlalchemy import or_, select

from support_agent.agents.text_workflow import GRAPH_VERSION, build_text_graph
from support_agent.agents.workflow import build_graph
from support_agent.domain.models import Order, OutboxEvent, Run, Ticket, TicketMessage, utc_now
from support_agent.providers.text import ModelError, TextClient
from support_agent.services.tickets import model_snapshot

logger = logging.getLogger("support_agent")


def merge_metrics(*groups):
    """功能：合并失败记录与检查点用量。输入：多组调用指标。输出：按调用 ID 去重的列表。"""
    result, seen = [], set()
    for group in groups:
        for metric in group or []:
            identity = metric.get("call_id")
            if identity is None or identity not in seen:
                result.append(metric)
                seen.add(identity)
    return result


def dispatch_pending(factory, publish) -> int:
    """功能：锁定最多 50 条可投递事件，发布任务并更新最近发送时间。

    输入：factory：会话工厂；publish：接收 run_id 的投递函数。
    输出：int：成功投递数；首次发布失败则停止本批，未完成事件 30 秒后可重投。
    """
    count = 0
    with factory.begin() as session:
        events = session.scalars(
            select(OutboxEvent)
            .where(
                OutboxEvent.completed_at.is_(None),
                or_(
                    OutboxEvent.last_sent_at.is_(None),
                    OutboxEvent.last_sent_at < utc_now() - timedelta(seconds=30),
                ),
            )
            .order_by(OutboxEvent.created_at)
            .limit(50)
            .with_for_update(skip_locked=True)
        ).all()
        for event in events:
            try:
                publish(event.run_id)
            except Exception as error:
                logger.warning(
                    "outbox_publish_failed",
                    extra={"run_id": event.run_id, "error_type": type(error).__name__},
                )
                break
            event.last_sent_at = utc_now()
            count += 1
    return count


def execute_run(
    run_id: str, factory, checkpointer, settings=None, client=None, observer=None
) -> None:
    """功能：持有行锁运行版本化图，恢复检查点并保存结果、消息和事件终态。

    输入：run_id、会话工厂、检查点及可选 settings/client/observer 依赖。
    输出：None；缺失/终态执行直接返回；成功更新结果、工单和 outbox，异常回滚后上抛。
    """
    with factory() as routing_session:
        routing_run = routing_session.get(Run, run_id)
        is_after_sales = routing_run and routing_run.graph_version == "p2-after-sales-v1"
    if is_after_sales:
        from support_agent.after_sales.orchestration import execute_after_sales_run

        return execute_after_sales_run(
            run_id, factory, checkpointer, settings, client=client, observer=observer
        )
    # Hold the PostgreSQL row lock throughout the graph: retries cannot run concurrently.
    with factory.begin() as session:
        run = session.scalar(select(Run).where(Run.id == run_id).with_for_update())
        if run is None or run.status in ("succeeded", "failed", "superseded", "waiting_approval"):
            return
        if run.graph_version not in ("p0-mock-v1", GRAPH_VERSION):
            raise ValueError("unsupported graph version")
        ticket = session.scalar(select(Ticket).where(Ticket.id == run.ticket_id).with_for_update())
        run.status = "running"
        run.attempts += 1
        config = {"configurable": {"thread_id": run.thread_id}}
        if run.graph_version == "p0-mock-v1":
            order = session.get(Order, ticket.order_id) if ticket.order_id else None
            graph = build_graph(checkpointer)
            data = {
                "message": ticket.message,
                "order_id": ticket.order_id,
                "shipment_status": order.shipment_status if order else None,
            }
        else:

            def lookup(order_id):
                """功能：只读访问合成订单表。输入：校验后的订单号。输出：物流事实或 None。"""
                order = session.get(Order, order_id)
                return (
                    {"order_id": order.id, "shipment_status": order.shipment_status}
                    if order
                    else None
                )

            # Inspect checkpoints without constructing a paid client first.
            graph = build_text_graph(checkpointer, client=client, lookup=lookup, observer=observer)
            data = run.input_data
        saved = None
        try:
            with (
                observer.span("support-text-workflow", "chain", run_id=run.id)
                if observer
                else nullcontext()
            ):
                saved = graph.get_state(config)
                if (
                    run.graph_version == GRAPH_VERSION
                    and saved.values
                    and (saved.values.get("state_schema_version", 2) != 2)
                ):
                    raise ModelError("checkpoint_version_mismatch")
                if run.graph_version == GRAPH_VERSION and (not saved.values or saved.next):
                    if run.model_config_snapshot != model_snapshot(settings):
                        raise ModelError("model_config_changed")
                    if client is None and settings and settings.model_provider != "mock":
                        client = TextClient(settings, observer=observer)
                        graph = build_text_graph(
                            checkpointer, client=client, lookup=lookup, observer=observer
                        )
                if saved.values:
                    result = graph.invoke(None, config) if saved.next else saved.values
                else:
                    result = graph.invoke(data, config)
        except Exception as error:
            # A preceding worker may have committed paid nodes before its transaction died.
            checkpoint_metrics = saved.values.get("model_calls") if saved else []
            try:
                checkpoint_metrics = (
                    graph.get_state(config).values.get("model_calls") or checkpoint_metrics
                )
            except Exception:
                pass
            error.call_metrics = merge_metrics(
                checkpoint_metrics, list(client.metrics) if client else []
            )
            raise
        run.result = result
        run.metrics = merge_metrics(
            run.metrics, result.get("model_calls"), list(client.metrics) if client else []
        )
        run.status = "succeeded"
        run.error_code = None
        run.finished_at = utc_now()
        ticket.status = result["ticket_status"]
        if result.get("shipment_status") and not result.get("order_conflict"):
            ticket.order_id = result.get("order_id") or ticket.order_id
        if run.graph_version == GRAPH_VERSION:
            session.add(
                TicketMessage(
                    ticket_id=ticket.id, run_id=run.id, role="assistant", content=result["reply"]
                )
            )
        event = session.scalar(select(OutboxEvent).where(OutboxEvent.run_id == run_id))
        event.completed_at = utc_now()
        logger.info("run_completed", extra={"run_id": run.id, "status": run.status})


def record_failure(run_id: str, factory, error_code="workflow_failed", metrics=None) -> None:
    """功能：记录失败尝试，达到三次失败时结束执行和 outbox 事件。

    输入：run_id、会话工厂、安全错误码和可选失败调用指标。
    输出：None；更新尝试数/安全错误码；缺失或已经终态的执行不修改。
    """
    with factory() as session:
        run = session.get(Run, run_id)
        is_after_sales = run and run.graph_version == "p2-after-sales-v1"
    if is_after_sales:
        from support_agent.after_sales.orchestration import record_after_sales_failure

        return record_after_sales_failure(run_id, factory, error_code, metrics)
    with factory.begin() as session:
        run = session.scalar(select(Run).where(Run.id == run_id).with_for_update())
        if run is None or run.status in ("succeeded", "failed", "superseded", "waiting_approval"):
            return
        run.attempts += 1
        run.error_code = error_code
        run.metrics = merge_metrics(run.metrics, metrics)
        if run.attempts >= 3:
            run.status = "failed"
            run.finished_at = utc_now()
            ticket = session.scalar(
                select(Ticket).where(Ticket.id == run.ticket_id).with_for_update()
            )
            ticket.status = "awaiting_agent"
            event = session.scalar(select(OutboxEvent).where(OutboxEvent.run_id == run_id))
            event.completed_at = utc_now()
