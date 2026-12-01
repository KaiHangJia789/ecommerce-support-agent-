"""作用：验证政策版本不可变、导入幂等与活动版本发布边界。"""

from pathlib import Path

import pytest
from sqlalchemy import func, select

from support_agent.knowledge.ingestion import import_bundle, load_bundle
from support_agent.knowledge.models import PolicyCatalog, PolicyChunk, PolicyVersion

POLICY = Path(__file__).parents[1] / "src/support_agent/resources/policies/demo-after-sales/v1"


def test_bundle_and_idempotent_import(factory):
    """功能：验证同版本重复导入。输入：数据库。输出：仅一份版本及条款。"""
    bundle = load_bundle(POLICY)
    first = import_bundle(factory, bundle, mode="lexical", actor="test-maintainer")
    second = import_bundle(factory, bundle, mode="lexical", actor="test-maintainer")
    assert first["policy_hash"] == second["policy_hash"]
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(PolicyVersion)) == 1
        assert session.scalar(select(func.count()).select_from(PolicyChunk)) == len(bundle.sections)
        assert session.get(PolicyCatalog, 1).version_id == first["policy_hash"]


def test_same_version_cannot_change_content(factory):
    """功能：拒绝同版本不同内容。输入：数据库。输出：原活动版本保留。"""
    bundle = load_bundle(POLICY)
    first = import_bundle(factory, bundle, mode="lexical", actor="test")
    changed = bundle.model_copy(update={"title": "changed"})
    with pytest.raises(ValueError, match="policy_version_conflict"):
        import_bundle(factory, changed, mode="lexical", actor="test")
    with factory() as session:
        assert session.get(PolicyCatalog, 1).version_id == first["policy_hash"]


def test_hybrid_requires_real_complete_embeddings(factory):
    """功能：缺向量时不发布混合索引。输入：数据库。输出：明确失败且保留 lexical。"""
    bundle = load_bundle(POLICY)
    first = import_bundle(factory, bundle, mode="lexical", actor="test")
    with pytest.raises(ValueError, match="embedding_required"):
        import_bundle(factory, bundle, mode="hybrid", actor="test")
    with factory() as session:
        assert session.get(PolicyCatalog, 1).version_id == first["policy_hash"]
        assert session.get(PolicyCatalog, 1).mode == "lexical"


def test_source_must_match_structured_rules(tmp_path):
    """功能：拒绝原文与规则不一致。输入：临时政策。输出：导入前失败。"""
    (tmp_path / "manifest.json").write_bytes((POLICY / "manifest.json").read_bytes())
    (tmp_path / "policy.md").write_text("伪造规则：退款无需审批", encoding="utf-8")
    with pytest.raises(ValueError, match="policy_document_mismatch"):
        load_bundle(tmp_path)
