"""作用：验证评测失败会扣分、误分类可检测、未知模型费用不伪报为零。"""

from support_agent.evaluation import evaluate_cases


def test_wrong_classification_and_failures_reduce_metrics():
    """功能：防止评测忽略失败样例。输入：无。输出：None。"""
    cases = [
        {"id": "a", "intent": "logistics", "order_id": "DEMO-1001", "ticket_status": "resolved"},
        {"id": "b", "intent": "refund", "order_id": None, "ticket_status": "waiting_customer"},
    ]

    def run(case):
        """功能：模拟错误分类和执行失败。输入：案例。输出：错误结果或抛出异常。"""
        if case["id"] == "b":
            raise RuntimeError("PRIVATE")
        return {
            "intent": "other",
            "order_id": "DEMO-1001",
            "ticket_status": "awaiting_agent",
            "model_calls": [],
        }

    result = evaluate_cases(cases, run, "openai_compatible")
    assert result["case_count"] == 2
    assert result["classification_accuracy"] == 0
    assert result["workflow_success_rate"] == 0
    assert result["order_accuracy"] == 0.5
    assert result["classification_macro_f1"] == 0
    assert result["cost_estimate"] is None
    assert "PRIVATE" not in str(result)


def test_mock_report_does_not_claim_paid_model_quality():
    """功能：防止混淆离线与真实效果。输入：无。输出：None。"""
    cases = [
        {"id": "a", "intent": "logistics", "order_id": "DEMO-1001", "ticket_status": "resolved"}
    ]
    result = evaluate_cases(cases, lambda _: {**cases[0], "model_calls": []}, "mock")
    assert result["mode"] == "mock"
    assert result["workflow_success_rate"] == 1
    assert result["cost_estimate"] == 0


def test_correct_status_with_wrong_intent_is_not_workflow_success():
    """功能：防止相同状态掩盖错分。输入：无。输出：None。"""
    cases = [
        {"id": "a", "intent": "refund", "order_id": "DEMO-1001", "ticket_status": "awaiting_agent"}
    ]
    report = evaluate_cases(cases, lambda _: {**cases[0], "intent": "other"}, "mock")
    assert report["workflow_success_rate"] == 0
