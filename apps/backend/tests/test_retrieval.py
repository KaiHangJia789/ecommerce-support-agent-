"""作用：验证中文政策检索、引用来源和显式索引模式。"""

import pytest
from sqlalchemy import select
from test_policies import POLICY

from support_agent.knowledge.ingestion import import_bundle, load_bundle
from support_agent.knowledge.models import PolicyEmbedding, PolicyIndex
from support_agent.knowledge.retrieval import retrieve


class SyntheticEmbedder:
    """作用：仅验证混合检索计算与数据库约束的正交测试向量，不代表语义模型。"""

    identity = "synthetic-mechanics-only"

    def embed(self, texts):
        """功能：给三个条款正交向量、查询指向退货。输入：文本列表。输出：确定性测试向量。"""
        return (
            [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
            if len(texts) == 3
            else [[0.0, 1.0, 0.0]]
        )


def test_chinese_queries_and_citations(factory):
    """功能：查询退款退货并展示真实出处。输入：数据库。输出：相关条款与固定版本。"""
    import_bundle(factory, load_bundle(POLICY), mode="lexical", actor="test")
    with factory() as session:
        for query, section in (("还没发货想退钱", "refund"), ("签收后不想要申请退货", "return")):
            notes = retrieve(session, query, mode="lexical")
            assert notes[0]["section"] == section
            assert notes[0]["version"] == "demo-2026-11-v1"
            assert notes[0]["policy_hash"]
            assert notes[0]["text"]
        assert retrieve(session, "", mode="lexical") == []
        assert retrieve(session, "明天北京天气", mode="lexical") == []


def test_hybrid_cannot_silently_use_keyword_only(factory):
    """功能：禁止混合模式静默降级。输入：仅关键词索引。输出：明确错误。"""
    import_bundle(factory, load_bundle(POLICY), mode="lexical", actor="test")
    with factory() as session, pytest.raises(ValueError, match="hybrid_index_not_ready"):
        retrieve(session, "退款", mode="hybrid")


def test_hybrid_dense_recall_and_rank_fusion_mechanics(factory):
    """功能：用显式测试向量验证纯向量召回与 RRF。输入：隔离数据库。输出：固定召回及融合顺序。"""
    embedder = SyntheticEmbedder()
    import_bundle(factory, load_bundle(POLICY), mode="hybrid", actor="test", embedder=embedder)
    with factory() as session:
        assert retrieve(session, "mechanicsquery", mode="lexical") == []
        notes = retrieve(session, "mechanicsquery", mode="hybrid", embedder=embedder)
        assert [note["section"] for note in notes] == ["return"]
        notes = retrieve(session, "退款", mode="hybrid", embedder=embedder)
        assert notes[0]["section"] == "refund"
        assert "return" in [note["section"] for note in notes]


@pytest.mark.parametrize(
    "change,code",
    [
        ("identity", "hybrid_index_not_ready"),
        ("dimension", "embedding_dimension_mismatch"),
        ("incomplete", "hybrid_index_incomplete"),
        ("unready", "hybrid_index_not_ready"),
    ],
)
def test_hybrid_rejects_incompatible_or_partial_index(factory, change, code):
    """功能：混合索引身份、维度、完整性及就绪性不可绕过。输入：损坏种类。输出：明确错误。"""
    embedder = SyntheticEmbedder()
    imported = import_bundle(
        factory, load_bundle(POLICY), mode="hybrid", actor="test", embedder=embedder
    )
    with factory.begin() as session:
        index = session.get(PolicyIndex, imported["index_id"])
        if change == "identity":
            index.model_id = "another-artifact-hash"
        elif change == "dimension":
            index.dimension = 4
        elif change == "unready":
            index.ready = False
        else:
            session.delete(
                session.scalar(select(PolicyEmbedding).where(PolicyEmbedding.index_id == index.id))
            )
    with factory() as session, pytest.raises(ValueError, match=code):
        retrieve(session, "退款", mode="hybrid", embedder=embedder)
