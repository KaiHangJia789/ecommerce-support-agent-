"""作用：验证冻结检索评测会惩罚错序、漏检与未知问题误召回。"""

from support_agent.knowledge.evaluate import score_results


def test_retrieval_metrics_include_misses_and_unknown_queries():
    """功能：验证指标分母及倒数排名。输入：含正负例的预测。输出：准确可复核的指标。"""
    cases = [
        {"id": "first", "expected_sections": ["refund"]},
        {"id": "second", "expected_sections": ["return"]},
        {"id": "miss", "expected_sections": ["refund"]},
        {"id": "unknown", "expected_sections": []},
    ]
    results = [["refund"], ["refund", "return"], [], ["manual"]]
    scores = score_results(cases, results)
    assert scores["recall_at_3"] == 2 / 3
    assert scores["mrr_at_3"] == 0.5
    assert scores["unknown_abstention"] == 0
    assert not scores["passed"]
