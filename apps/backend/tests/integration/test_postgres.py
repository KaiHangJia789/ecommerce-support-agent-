"""作用：验证真实 PostgreSQL 的并发投递、追问互斥和检查点恢复。"""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from uuid import uuid4

import httpx
import pytest
from langgraph.checkpoint.postgres import PostgresSaver
from sqlalchemy import create_engine, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from support_agent.agents.workflow import build_graph
from support_agent.core.config import Settings
from support_agent.domain.models import OutboxEvent, Run, utc_now
from support_agent.providers.text import ModelError, TextClient
from support_agent.services.tickets import ConversationConflict, add_message, create_ticket
from support_agent.tasks.execution import dispatch_pending, execute_run, record_failure

pytestmark = pytest.mark.integration


@pytest.fixture
def pg_factory():
    """功能：为集成测试提供真实 PostgreSQL 会话工厂。

    输入：隐式读取 TEST_DATABASE_URL；未配置时跳过测试。
    输出：yield sessionmaker；测试结束释放连接池，不删除数据库。
    """
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not configured")
    engine = create_engine(url, pool_pre_ping=True)
    factory = sessionmaker(engine, expire_on_commit=False)
    yield factory
    engine.dispose()


def test_concurrent_delivery_and_checkpoint_survive_new_connection(pg_factory):
    """功能：验证并发重复消费只执行一次，且新连接仍可读取持久化检查点。

    输入：pg_factory：独立测试数据库的会话工厂。
    输出：None；断言成功、一次尝试及重新连接后的回复一致。
    """
    with pg_factory.begin() as session:
        ids = create_ticket(session, "物流一直没更新", "DEMO-1001")

    def consume(_):
        """功能：在独立检查点连接中消费同一执行，模拟并发投递。

        输入：_：线程池序号，不参与业务；闭包读取工单 ID 和 pg_factory。
        输出：None；执行工作流并自动关闭检查点连接。
        """
        url = pg_factory.kw["bind"].url.render_as_string(hide_password=False)
        with PostgresSaver.from_conn_string(
            url.replace("postgresql+psycopg", "postgresql")
        ) as saver:
            execute_run(ids["run_id"], pg_factory, saver)

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(consume, range(2)))
    with pg_factory() as session:
        run = session.get(Run, ids["run_id"])
        assert run.status == "succeeded"
        assert run.attempts == 1
        thread_id = run.thread_id
        reply = run.result["reply"]
    url = pg_factory.kw["bind"].url.render_as_string(hide_password=False)
    with PostgresSaver.from_conn_string(url.replace("postgresql+psycopg", "postgresql")) as saver:
        state = build_graph(saver).get_state({"configurable": {"thread_id": thread_id}})
        assert state.values["reply"] == reply


def test_abandoned_delivery_is_published_again(pg_factory):
    """功能：验证超出重投窗口的未完成事件可再次发布。

    输入：pg_factory：独立测试数据库会话工厂。
    输出：None；断言发送列表包含被标记为过期的执行 ID。
    """
    with pg_factory.begin() as session:
        ids = create_ticket(session, "查询物流", "DEMO-1002")
        session.flush()
        event = session.scalar(select(OutboxEvent).where(OutboxEvent.run_id == ids["run_id"]))
        event.last_sent_at = utc_now() - timedelta(seconds=31)
    sent = []
    dispatch_pending(pg_factory, sent.append)
    assert ids["run_id"] in sent


@pytest.mark.parametrize("same_key", [True, False])
def test_concurrent_followups_create_only_one_round(pg_factory, same_key):
    """功能：验证真实行锁阻止并发补充轮次。输入：会话工厂/是否同幂等键。输出：None。"""
    with pg_factory.begin() as session:
        first = create_ticket(session, "查物流", "DEMO-1001")
    url = pg_factory.kw["bind"].url.render_as_string(hide_password=False)
    with PostgresSaver.from_conn_string(url.replace("postgresql+psycopg", "postgresql")) as saver:
        execute_run(first["run_id"], pg_factory, saver)
    key, barrier = str(uuid4()), Barrier(2)

    def send(index):
        """功能：同时补充消息。输入：线程序号。输出：运行 ID 或 busy。"""
        barrier.wait(timeout=10)
        try:
            with pg_factory.begin() as session:
                return add_message(
                    session,
                    first["ticket_id"],
                    "补充查询",
                    None,
                    key if same_key else str(uuid4()),
                )["run_id"]
        except ConversationConflict:
            return "busy"
        except OperationalError as error:
            if getattr(error.orig, "sqlstate", None) != "55P03":
                raise
            return "busy"

    with ThreadPoolExecutor(max_workers=2) as pool:
        ids = list(pool.map(send, range(2)))
    assert len(set(ids) - {"busy"}) == 1
    with pg_factory() as session:
        runs = session.scalars(select(Run).where(Run.ticket_id == first["ticket_id"])).all()
        assert len(runs) == 2


def test_model_failure_resumes_saved_node_in_new_postgres_connection(pg_factory):
    """功能：验证模型失败后跨连接恢复且保留全部用量。输入：会话工厂。输出：None。"""
    settings = Settings(
        database_url="sqlite://",
        redis_url="redis://localhost/0",
        demo_api_token="t" * 40,
        model_provider="openai_compatible",
        model_api_key="synthetic-test-credential",
        text_model="test-model",
        model_max_retries=0,
    )

    def response(content):
        """功能：构造受控响应。输入：JSON 文本。输出：HTTP 响应。"""
        return httpx.Response(
            200,
            json={
                "choices": [{"finish_reason": "stop", "message": {"content": content}}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 5},
            },
        )

    with pg_factory.begin() as session:
        first = create_ticket(session, "查物流", "DEMO-1001", settings)
    outputs = iter(
        [
            response('{"intent":"logistics","order_id":null,"needs_details":false}'),
            httpx.Response(401),
        ]
    )
    client = TextClient(settings, transport=httpx.MockTransport(lambda _: next(outputs)))
    url = pg_factory.kw["bind"].url.render_as_string(hide_password=False)
    with PostgresSaver.from_conn_string(url.replace("postgresql+psycopg", "postgresql")) as saver:
        with pytest.raises(ModelError, match="model_auth_failed"):
            execute_run(first["run_id"], pg_factory, saver, settings=settings, client=client)
    record_failure(first["run_id"], pg_factory, "model_auth_failed", client.metrics)
    resumed = iter(
        [
            response('{"action":"explain_logistics","reason":"仅解释已查询的合成物流状态。"}'),
            response('{"reply":"您好，运输延迟。"}'),
        ]
    )
    client = TextClient(settings, transport=httpx.MockTransport(lambda _: next(resumed)))
    with PostgresSaver.from_conn_string(url.replace("postgresql+psycopg", "postgresql")) as saver:
        execute_run(first["run_id"], pg_factory, saver, settings=settings, client=client)
    assert [item["stage"] for item in client.metrics] == ["recommend", "reply"]
    with pg_factory() as session:
        run = session.get(Run, first["run_id"])
        assert run.status == "succeeded"
        assert run.attempts == 2
        assert len(run.metrics) == 4


def test_concurrent_initial_request_retries_create_only_one_ticket(pg_factory):
    """功能：验证首条同键请求的数据库竞争只建一个运行。输入：pg_factory。输出：None。"""
    key, barrier = str(uuid4()), Barrier(2)

    def submit(_):
        """功能：并发提交同一合成载荷。输入：线程序号。输出：ticket/run ID。"""
        barrier.wait(timeout=10)
        with pg_factory.begin() as session:
            return create_ticket(session, "查物流", "DEMO-1001", client_request_id=key)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, range(2)))
    assert results[0] == results[1]
    with pg_factory() as session:
        assert (
            len(session.scalars(select(Run).where(Run.ticket_id == results[0]["ticket_id"])).all())
            == 1
        )
