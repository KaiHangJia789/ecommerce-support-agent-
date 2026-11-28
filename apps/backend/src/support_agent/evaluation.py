"""作用：运行冻结合成评测，分别报告 Mock/真实模式、失败、准确率、耗时、用量和估算费用。"""

import argparse
import json
import math
from pathlib import Path
from time import monotonic
from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver

from support_agent.agents.text_workflow import build_text_graph
from support_agent.core.config import Settings
from support_agent.core.observability import Observer
from support_agent.providers.text import TextClient


def evaluate_cases(cases: list[dict], runner, mode: str) -> dict:
    """功能：统计所有成功/失败案例。输入：标签集、执行器、模式。输出：无正文的评测报告。"""
    records, calls, latencies = [], [], []
    for case in cases:
        started = monotonic()
        try:
            result = runner(case)
            calls.extend(result.get("model_calls", []))
            record = {
                "id": case["id"],
                "expected_intent": case["intent"],
                "intent": result["intent"],
                "classification_correct": result["intent"] == case["intent"],
                "order_correct": result.get("order_id") == case["order_id"],
                "workflow_correct": (
                    result["ticket_status"] == case["ticket_status"]
                    and result["intent"] == case["intent"]
                    and result.get("order_id") == case["order_id"]
                ),
                "error": None,
            }
        except Exception as error:
            calls.extend(getattr(error, "call_metrics", []))
            record = {
                "id": case["id"],
                "expected_intent": case["intent"],
                "intent": "failed",
                "classification_correct": False,
                "order_correct": False,
                "workflow_correct": False,
                "error": type(error).__name__,
            }
        latencies.append(round((monotonic() - started) * 1000))
        records.append(record)
    count = len(records)
    f1s = []
    for category in sorted({case["intent"] for case in cases}):
        tp = sum(row["intent"] == category == row["expected_intent"] for row in records)
        fp = sum(row["intent"] == category != row["expected_intent"] for row in records)
        fn = sum(row["expected_intent"] == category != row["intent"] for row in records)
        f1s.append(2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0)
    known_cost = mode == "mock" or (
        bool(calls) and all(call["cost_estimate"] is not None for call in calls)
    )
    return {
        "dataset": "synthetic-p1-v2",
        "mode": mode,
        "case_count": count,
        "classification_accuracy": sum(row["classification_correct"] for row in records) / count
        if count
        else 0,
        "classification_macro_f1": sum(f1s) / len(f1s) if f1s else 0,
        "order_accuracy": sum(row["order_correct"] for row in records) / count if count else 0,
        "workflow_success_rate": sum(row["workflow_correct"] for row in records) / count
        if count
        else 0,
        "p50_ms": sorted(latencies)[math.ceil(count * 0.5) - 1] if count else None,
        "p95_ms": sorted(latencies)[math.ceil(count * 0.95) - 1] if count else None,
        "input_tokens": sum(call["input_tokens"] or 0 for call in calls),
        "output_tokens": sum(call["output_tokens"] or 0 for call in calls),
        "usage_complete": mode == "mock"
        or (
            bool(calls)
            and all(
                call["input_tokens"] is not None and call["output_tokens"] is not None
                for call in calls
            )
        ),
        "cost_estimate": sum(call["cost_estimate"] or 0 for call in calls) if known_cost else None,
        "records": records,
    }


def main():
    """功能：运行显式付费或默认离线评测。输入：CLI 参数及本地配置。输出：报告文件和汇总。"""
    parser = argparse.ArgumentParser()
    parser.add_argument("--real", action="store_true", help="Explicitly enable paid model calls")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    args = parser.parse_args()
    if not 1 <= args.limit <= 20:
        parser.error("--limit must be 1..20")
    settings = Settings(
        _env_file=args.root / ".env" if args.real else None,
        database_url="sqlite://",
        redis_url="redis://localhost/0",
        **(
            {}
            if args.real
            else {
                "model_provider": "mock",
                "demo_api_token": "offline-" + "x" * 40,
                "langfuse_enabled": False,
            }
        ),
    )
    if args.real and settings.model_provider == "mock":
        parser.error("--real requires MODEL_PROVIDER=openai_compatible in local .env")
    cases = [
        json.loads(line)
        for line in (args.root / "evals/p1-cases.jsonl").read_text(encoding="utf-8").splitlines()
        if line
    ][: args.limit]
    observer = Observer(settings)

    def lookup(order_id):
        """功能：返回评测合成订单。输入：订单号。输出：物流状态或 None。"""
        status = {"DEMO-1001": "delayed", "DEMO-1002": "delivered"}.get(order_id)
        return {"shipment_status": status} if status else None

    def runner(case):
        """功能：独立运行一个评测案例。输入：案例。输出：图状态；异常附加已用指标。"""
        client = TextClient(settings, observer=observer) if args.real else None
        graph = build_text_graph(InMemorySaver(), client=client, lookup=lookup, observer=observer)
        try:
            with observer.span("support-evaluation", "chain", case_id=case["id"]):
                return graph.invoke(
                    {"message": case["message"], "order_id": case.get("input_order_id")},
                    {"configurable": {"thread_id": str(uuid4())}},
                )
        except Exception as error:
            error.call_metrics = client.metrics if client else []
            raise

    report = evaluate_cases(cases, runner, settings.model_provider)
    report["model"] = settings.text_model if args.real else "mock"
    report["cost_currency"] = settings.model_cost_currency
    output = (
        args.root / "runtime" / ("evaluation-real.json" if args.real else "evaluation-mock.json")
    )
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    observer.flush()
    print(
        json.dumps(
            {key: value for key, value in report.items() if key != "records"},
            ensure_ascii=False,
            indent=2,
        )
    )
    if any(row["error"] for row in report["records"]):
        raise SystemExit(1)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        raise SystemExit(
            f"Evaluation failed ({type(error).__name__}); inspect local configuration"
        ) from None
