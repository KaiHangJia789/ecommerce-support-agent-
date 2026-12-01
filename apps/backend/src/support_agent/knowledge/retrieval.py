"""作用：限定活动政策，融合中文 BM25 和真实向量检索，返回服务端构造的引用。"""

import math
import re
from collections import Counter
from datetime import UTC

from sqlalchemy import select

from support_agent.domain.models import utc_now
from support_agent.knowledge.ingestion import validate_vectors
from support_agent.knowledge.models import (
    PolicyCatalog,
    PolicyChunk,
    PolicyEmbedding,
    PolicyIndex,
    PolicyVersion,
)


def as_utc(value):
    """功能：统一数据库时间。输入：datetime。输出：UTC datetime，兼容 SQLite 夹具。"""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def active_policy(session, *, lock=False):
    """功能：读取有效活动政策。输入：会话及是否锁定目录。输出：目录与版本或异常。"""
    query = select(PolicyCatalog).where(PolicyCatalog.id == 1)
    catalog = session.scalar(query.with_for_update() if lock else query)
    version = session.get(PolicyVersion, catalog.version_id) if catalog else None
    now = utc_now()
    if (
        version is None
        or as_utc(version.valid_from) > now
        or (version.valid_until and as_utc(version.valid_until) < now)
    ):
        raise ValueError("policy_not_effective")
    return catalog, version


def tokenize(text):
    """功能：拆分中文相邻字及英文词。输入：检索文本。输出：确定性 token 列表。"""
    result = re.findall(r"[a-z0-9_]+", text.lower())
    for sequence in re.findall(r"[\u4e00-\u9fff]+", text):
        result.extend(sequence[index : index + 2] for index in range(len(sequence) - 1))
    return result


def keyword_scores(query, chunks):
    """功能：计算中文 BM25 并提高明确业务词权重。输入：查询与条款。输出：ID→分数。"""
    documents = {
        item.id: Counter(tokenize(item.text + " " + " ".join(item.keywords))) for item in chunks
    }
    tokens = set(tokenize(query))
    average = sum(sum(item.values()) for item in documents.values()) / max(len(documents), 1)
    scores = {}
    for chunk in chunks:
        counts = documents[chunk.id]
        length = sum(counts.values())
        score = 0.0
        for token in tokens:
            frequency = counts[token]
            if not frequency:
                continue
            document_frequency = sum(token in item for item in documents.values())
            inverse = math.log(
                1 + (len(chunks) - document_frequency + 0.5) / (document_frequency + 0.5)
            )
            score += (
                inverse
                * frequency
                * 2.2
                / (frequency + 1.2 * (0.25 + 0.75 * length / max(average, 1)))
            )
        score += 4 * sum(word.lower() in query.lower() for word in chunk.keywords)
        scores[chunk.id] = score
    return scores


def citation(chunk, version):
    """功能：从数据库构造引用。输入：条款与版本。输出：带摘要的可审计出处字典。"""
    return {
        "chunk_id": chunk.id,
        "policy_id": version.policy_id,
        "policy_hash": version.id,
        "source": version.source,
        "version": version.version,
        "title": version.title,
        "section": chunk.section,
        "text": chunk.text,
    }


def retrieve(session, query, *, mode, embedder=None, top_k=3):
    """功能：检索活动版本的条款。输入：会话/查询/模式/向量器。输出：有序安全引用。"""
    if not query.strip():
        return []
    catalog, version = active_policy(session)
    chunks = list(session.scalars(select(PolicyChunk).where(PolicyChunk.version_id == version.id)))
    lexical = keyword_scores(query, chunks)
    ranked = sorted(
        (item.id for item in chunks if lexical[item.id] > 0),
        key=lambda chunk_id: lexical[chunk_id],
        reverse=True,
    )
    fused = {chunk_id: 1 / (60 + rank) for rank, chunk_id in enumerate(ranked, 1)}
    if mode == "hybrid":
        index = session.get(PolicyIndex, catalog.index_id) if catalog.index_id else None
        if not index or not index.ready or not embedder or index.model_id != embedder.identity:
            raise ValueError("hybrid_index_not_ready")
        vector = embedder.embed([query])
        if validate_vectors(vector, 1) != index.dimension:
            raise ValueError("embedding_dimension_mismatch")
        records = list(
            session.scalars(select(PolicyEmbedding).where(PolicyEmbedding.index_id == index.id))
        )
        if len(records) != len(chunks):
            raise ValueError("hybrid_index_incomplete")
        if session.bind.dialect.name == "postgresql":
            distances = session.execute(
                select(
                    PolicyEmbedding.chunk_id,
                    PolicyEmbedding.vector.cosine_distance(vector[0]).label("distance"),
                )
                .where(PolicyEmbedding.index_id == index.id)
                .order_by("distance")
            ).all()
            dense = [(chunk_id, 1 - float(distance)) for chunk_id, distance in distances]
        else:
            query_norm = math.sqrt(sum(number * number for number in vector[0]))
            dense = [
                (
                    item.chunk_id,
                    sum(
                        float(left) * right
                        for left, right in zip(item.vector, vector[0], strict=True)
                    )
                    / (query_norm * math.sqrt(sum(float(number) ** 2 for number in item.vector))),
                )
                for item in records
            ]
            dense.sort(key=lambda item: item[1], reverse=True)
        for rank, (chunk_id, similarity) in enumerate(dense, 1):
            if lexical.get(chunk_id, 0) > 0 or similarity >= 0.65:
                fused[chunk_id] = fused.get(chunk_id, 0) + 1 / (60 + rank)
    elif mode != "lexical":
        raise ValueError("retrieval_mode_invalid")
    by_id = {item.id: item for item in chunks}
    ordered = sorted(fused, key=lambda chunk_id: (fused[chunk_id], lexical[chunk_id]), reverse=True)
    return [
        citation(by_id[chunk_id], version) | {"retrieval_mode": mode}
        for chunk_id in ordered[: max(1, min(top_k, 10))]
    ]
