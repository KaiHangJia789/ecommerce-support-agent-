"""作用：在隔离数据库中评测冻结检索集，真实模型与关键词报告分开保存。"""

import argparse
import json
import statistics
import time
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from support_agent.domain.models import Base
from support_agent.knowledge.embeddings import SUPPORTED_MODELS, LocalEmbedder
from support_agent.knowledge.ingestion import DEFAULT_POLICY, import_bundle, load_bundle
from support_agent.knowledge.retrieval import retrieve


def score_results(cases, results):
    """功能：计算命中率和倒数排名。输入：冻结用例与条款排名。输出：含门槛的指标。"""
    recall, reciprocal, abstention = [], [], []
    for case, ranked in zip(cases, results, strict=True):
        expected = set(case["expected_sections"])
        if not expected:
            abstention.append(not ranked)
            continue
        matches = [index for index, section in enumerate(ranked[:3], 1) if section in expected]
        recall.append(len(expected.intersection(ranked[:3])) / len(expected))
        reciprocal.append(1 / matches[0] if matches else 0)
    recall_at_3 = statistics.mean(recall) if recall else 0
    mrr_at_3 = statistics.mean(reciprocal) if reciprocal else 0
    unknown_abstention = statistics.mean(abstention) if abstention else 1
    return {
        "recall_at_3": recall_at_3,
        "mrr_at_3": mrr_at_3,
        "unknown_abstention": unknown_abstention,
        "passed": recall_at_3 >= 0.90 and mrr_at_3 >= 0.85 and unknown_abstention == 1,
    }


def evaluate(cases, *, mode, embedder=None):
    """功能：不改业务库地评测政策检索。输入：用例/模式/真实向量器。输出：可审查报告。"""
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    try:
        bundle = load_bundle(DEFAULT_POLICY)
        imported = import_bundle(factory, bundle, mode=mode, actor="evaluation", embedder=embedder)
        results, details, durations = [], [], []
        with factory() as session:
            for case in cases:
                started = time.perf_counter()
                notes = retrieve(session, case["query"], mode=mode, embedder=embedder)
                durations.append((time.perf_counter() - started) * 1000)
                ranked = [note["section"] for note in notes]
                assert all(note["policy_hash"] == imported["policy_hash"] for note in notes)
                results.append(ranked)
                details.append(
                    {"id": case["id"], "expected": case["expected_sections"], "retrieved": ranked}
                )
        return {
            "mode": mode,
            "model": embedder.identity if embedder else None,
            "policy_hash": imported["policy_hash"],
            "case_count": len(cases),
            "citation_version_match": 1,
            "p50_ms": statistics.median(durations),
            "p95_ms": sorted(durations)[int(0.95 * (len(durations) - 1))],
            **score_results(cases, results),
            "cases": details,
        }
    finally:
        engine.dispose()


def main():
    """功能：执行词法或真实模型比较。输入：CLI参数。输出：runtime JSON；失败退出非零。"""
    parser = argparse.ArgumentParser(description="Evaluate frozen synthetic policy retrieval")
    parser.add_argument("--mode", choices=("lexical", "hybrid"), default="lexical")
    parser.add_argument("--model", choices=SUPPORTED_MODELS, default=SUPPORTED_MODELS[0])
    parser.add_argument("--compare", action="store_true")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    args = parser.parse_args()
    cases = [
        json.loads(line)
        for line in (args.root / "evals/p2-retrieval.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    models = list(SUPPORTED_MODELS) if args.compare else [args.model]
    reports = []
    for model in models:
        embedder = (
            LocalEmbedder(model, args.root / "runtime/models") if args.mode == "hybrid" else None
        )
        reports.append(evaluate(cases, mode=args.mode, embedder=embedder))
    output = args.root / "runtime" / f"p2-retrieval-{args.mode}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(reports, ensure_ascii=False, indent=2), encoding="utf-8")
    for report in reports:
        print(
            json.dumps(
                {key: value for key, value in report.items() if key != "cases"}, ensure_ascii=True
            )
        )
    if not all(report["passed"] for report in reports):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
