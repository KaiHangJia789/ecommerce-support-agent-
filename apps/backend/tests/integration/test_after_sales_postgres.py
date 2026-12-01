"""作用：在真实 PostgreSQL 中验证审批检查点恢复与并发模拟操作只有一次效果。"""

import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from langgraph.checkpoint.postgres import PostgresSaver
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from support_agent.after_sales.approvals import decide
from support_agent.after_sales.execution import execute_operation
from support_agent.after_sales.models import Proposal, SimulatedAction
from support_agent.after_sales.orchestration import execute_after_sales_run
from support_agent.core.config import Settings
from support_agent.domain.models import Order, Run, Ticket, utc_now
from support_agent.knowledge.ingestion import DEFAULT_POLICY, import_bundle, load_bundle
from support_agent.services.tickets import create_ticket
from support_agent.tasks.execution import record_failure

pytestmark = pytest.mark.integration


@pytest.fixture
def p2_factory():
    """功能：创建专用 PostgreSQL 工厂。输入：TEST_DATABASE_URL。输出：工厂与释放。"""
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not configured")
    engine = create_engine(url, pool_pre_ping=True)
    factory = sessionmaker(engine, expire_on_commit=False)
    import_bundle(factory, load_bundle(DEFAULT_POLICY), mode="lexical", actor="test")
    yield factory
    engine.dispose()


def test_persistent_pause_reconnect_approve_and_duplicate_execution(p2_factory, monkeypatch):
    """功能：跨新连接暂停恢复并发重投。输入：专用数据库。输出：一个成功账本与效果。"""
    from datetime import timedelta

    factory = p2_factory
    url = factory.kw["bind"].url.render_as_string(hide_password=False)
    settings = Settings(
        app_env="test",
        database_url=url,
        redis_url="redis://localhost/0",
        demo_api_token="customer_" + "a" * 40,
        approver_api_token="approver_" + "b" * 40,
        after_sales_enabled=True,
        rag_mode="lexical",
    )
    order_id = "DEMO-" + str(uuid4().int)[:12]
    with factory.begin() as session:
        session.add(
            Order(
                id=order_id,
                shipment_status="not_shipped",
                paid_minor=10000,
                currency="CNY",
                paid_at=utc_now() - timedelta(days=1),
                category="ordinary",
                returnable=True,
                item_condition="unused",
            )
        )
        ids = create_ticket(session, "我还没收到货，申请退款", order_id, settings)
    checkpoint_url = url.replace("postgresql+psycopg://", "postgresql://", 1)
    with PostgresSaver.from_conn_string(checkpoint_url) as saver:
        saver.setup()
        execute_after_sales_run(ids["run_id"], factory, saver, settings)
    with factory() as session:
        run = session.get(Run, ids["run_id"])
        assert run.status == "waiting_approval"
        thread_id = run.thread_id
        proposal = session.scalar(select(Proposal).where(Proposal.run_id == run.id))
        assert proposal
        proposal_id, proposal_hash = proposal.id, proposal.proposal_hash
    kwargs = dict(
        proposal_id=proposal_id,
        proposal_hash=proposal_hash,
        decision="approve",
        reason="已核对",
        request_key=str(uuid4()),
        actor="approver",
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: decide(factory, **kwargs), range(2)))
    assert results[0] == results[1]
    original = execute_operation

    def commit_then_crash(factory, proposal_id):
        """功能：模拟效果已提交但图未存检查点。输入：工厂/方案。输出：首次抛故障。"""
        original(factory, proposal_id)
        raise RuntimeError("checkpoint_after_effect_crash")

    monkeypatch.setattr("support_agent.after_sales.workflow.execute_operation", commit_then_crash)
    with PostgresSaver.from_conn_string(checkpoint_url) as saver:
        with pytest.raises(RuntimeError, match="checkpoint_after_effect_crash"):
            execute_after_sales_run(ids["run_id"], factory, saver, settings)
    record_failure(ids["run_id"], factory)
    monkeypatch.setattr("support_agent.after_sales.workflow.execute_operation", original)
    with PostgresSaver.from_conn_string(checkpoint_url) as saver:
        execute_after_sales_run(ids["run_id"], factory, saver, settings)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: execute_operation(factory, proposal_id), range(2)))
    assert results[0] == results[1]
    with factory() as session:
        run = session.get(Run, ids["run_id"])
        assert run.status == "succeeded"
        assert run.thread_id == thread_id
        assert session.get(Order, order_id).refunded_minor == 10000
        assert (
            len(
                list(
                    session.scalars(
                        select(SimulatedAction).where(SimulatedAction.order_id == order_id)
                    )
                )
            )
            == 1
        )
        assert session.get(Ticket, ids["ticket_id"]).status == "simulated_completed"


def test_two_tickets_share_budget_and_old_facts_cannot_double_refund(p2_factory):
    """功能：真实并发跨工单部分退款。输入：两个已批相同订单。输出：一次效果且总额不越界。"""
    from datetime import timedelta

    from support_agent.after_sales.proposals import create_proposal
    from support_agent.knowledge.retrieval import retrieve

    factory = p2_factory
    order_id = "DEMO-" + str(uuid4().int)[:12]
    with factory.begin() as session:
        session.add(
            Order(
                id=order_id,
                shipment_status="not_shipped",
                paid_minor=10000,
                currency="CNY",
                paid_at=utc_now() - timedelta(days=1),
            )
        )
        runs = [create_ticket(session, "申请部分退款", order_id) for _index in range(2)]
        evidence = retrieve(session, "退款", mode="lexical")
    proposals = [
        create_proposal(
            factory,
            run_id=ids["run_id"],
            action="simulate_refund",
            requested_amount_minor=6000,
            evidence=evidence,
        )
        for ids in runs
    ]
    for proposal in proposals:
        decide(
            factory,
            proposal_id=proposal["proposal_id"],
            proposal_hash=proposal["proposal_hash"],
            decision="approve",
            reason="核对部分退款",
            actor="approver",
            request_key=str(uuid4()),
        )

    def consume(proposal):
        """功能：并发执行共享订单。输入：已批方案。输出：成功或事实过时。"""
        try:
            return execute_operation(factory, proposal["proposal_id"])["amount_minor"]
        except ValueError as error:
            assert str(error) == "proposal_stale"
            return 0

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(consume, proposals)) == [0, 6000]
    with factory() as session:
        assert session.get(Order, order_id).refunded_minor == 6000
        assert (
            len(
                list(
                    session.scalars(
                        select(SimulatedAction).where(SimulatedAction.order_id == order_id)
                    )
                )
            )
            == 1
        )


def test_pgvector_cosine_with_explicit_synthetic_vectors(p2_factory):
    """功能：真实 pgvector 验证余弦计算和混合检索。输入：人工正交测试向量。输出：退货首条。"""
    from test_retrieval import SyntheticEmbedder

    from support_agent.knowledge.retrieval import retrieve

    embedder = SyntheticEmbedder()
    import_bundle(
        p2_factory,
        load_bundle(DEFAULT_POLICY),
        mode="hybrid",
        actor="mechanics-test",
        embedder=embedder,
    )
    with p2_factory() as session:
        notes = retrieve(session, "mechanicsquery", mode="hybrid", embedder=embedder)
        assert [note["section"] for note in notes] == ["return"]
        assert notes[0]["retrieval_mode"] == "hybrid"
