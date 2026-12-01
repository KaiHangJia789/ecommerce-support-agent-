"""作用：校验本地政策包，幂等导入条款与完整向量，原子切换活动目录。"""

import math
from pathlib import Path

from sqlalchemy import select

from support_agent.after_sales.audit import audit
from support_agent.domain.models import utc_now
from support_agent.knowledge.models import (
    PolicyCatalog,
    PolicyChunk,
    PolicyEmbedding,
    PolicyIndex,
    PolicyVersion,
)
from support_agent.knowledge.schemas import PolicyBundle, digest

DEFAULT_POLICY = Path(__file__).parents[1] / "resources/policies/demo-after-sales/v1"


def load_bundle(path: Path) -> PolicyBundle:
    """功能：读取受限政策包。输入：包含 manifest 和原文的目录。输出：校验政策对象。"""
    files = [path / "manifest.json", path / "policy.md"]
    if any(item.is_symlink() or item.stat().st_size > 1024 * 1024 for item in files):
        raise ValueError("policy_file_invalid")
    bundle = PolicyBundle.model_validate_json(files[0].read_text(encoding="utf-8"))
    if files[1].read_text(encoding="utf-8").replace("\r\n", "\n") != bundle.markdown():
        raise ValueError("policy_document_mismatch")
    return bundle


def validate_vectors(vectors, expected):
    """功能：拒绝不完整或无效向量。输入：向量列表及预期数量。输出：维度。"""
    if not vectors or len(vectors) != expected or not vectors[0]:
        raise ValueError("embedding_incomplete")
    dimension = len(vectors[0])
    if dimension > 4096 or any(
        len(vector) != dimension
        or not all(math.isfinite(float(number)) for number in vector)
        or sum(float(number) ** 2 for number in vector) <= 0
        for vector in vectors
    ):
        raise ValueError("embedding_invalid")
    return dimension


def import_bundle(factory, bundle, *, mode, actor, embedder=None, activate=True):
    """功能：幂等发布政策与所需索引。输入：工厂、政策、模式、身份和向量器。输出：摘要。"""
    bundle = PolicyBundle.model_validate(bundle.model_dump())
    if mode not in ("lexical", "hybrid"):
        raise ValueError("retrieval_mode_invalid")
    if mode == "hybrid" and embedder is None:
        raise ValueError("embedding_required")
    version_id = bundle.content_hash()
    vectors = None
    index_id = None
    if mode == "hybrid":
        vectors = embedder.embed([item.title + " " + item.text() for item in bundle.sections])
        dimension = validate_vectors(vectors, len(bundle.sections))
        index_id = digest([version_id, embedder.identity, dimension])
    with factory.begin() as session:
        catalog = session.scalar(
            select(PolicyCatalog).where(PolicyCatalog.id == 1).with_for_update()
        )
        if catalog is None:
            catalog = PolicyCatalog(id=1, mode="lexical")
            session.add(catalog)
            session.flush()
        existing = session.scalar(
            select(PolicyVersion).where(
                PolicyVersion.policy_id == bundle.policy_id, PolicyVersion.version == bundle.version
            )
        )
        if existing and existing.id != version_id:
            raise ValueError("policy_version_conflict")
        if existing is None:
            session.add(
                PolicyVersion(
                    id=version_id,
                    policy_id=bundle.policy_id,
                    version=bundle.version,
                    title=bundle.title,
                    source=f"{bundle.policy_id}/{bundle.version}/policy.md",
                    markdown=bundle.markdown(),
                    manifest=bundle.model_dump(mode="json"),
                    valid_from=bundle.valid_from,
                    valid_until=bundle.valid_until,
                )
            )
            session.flush()
            for section in bundle.sections:
                session.add(
                    PolicyChunk(
                        id=digest([version_id, section.section_id]),
                        version_id=version_id,
                        section=section.section_id,
                        title=section.title,
                        text=section.text(),
                        keywords=section.keywords,
                        rule=section.model_dump(),
                    )
                )
            audit(session, "policy_imported", actor=actor, data={"policy_hash": version_id})
            session.flush()
        if vectors is not None and session.get(PolicyIndex, index_id) is None:
            session.add(
                PolicyIndex(
                    id=index_id,
                    version_id=version_id,
                    model_id=embedder.identity,
                    dimension=dimension,
                    ready=False,
                )
            )
            session.flush()
            for section, vector in zip(bundle.sections, vectors, strict=True):
                chunk_id = digest([version_id, section.section_id])
                session.add(
                    PolicyEmbedding(
                        id=digest([index_id, chunk_id]),
                        index_id=index_id,
                        chunk_id=chunk_id,
                        vector=vector,
                    )
                )
            session.get(PolicyIndex, index_id).ready = True
        if activate:
            now = utc_now()
            if bundle.valid_from > now or (bundle.valid_until and bundle.valid_until < now):
                raise ValueError("policy_not_effective")
            if (catalog.version_id, catalog.index_id, catalog.mode) != (version_id, index_id, mode):
                previous = catalog.version_id
                catalog.version_id, catalog.index_id, catalog.mode = version_id, index_id, mode
                audit(
                    session,
                    "policy_activated",
                    actor=actor,
                    data={"old_hash": previous, "policy_hash": version_id, "mode": mode},
                )
    return {"policy_hash": version_id, "index_id": index_id, "mode": mode}
