"""作用：通过运行中 API 验证拒绝、授权暂停恢复与决定幂等，不输出本机令牌。"""

import argparse
import time
import urllib.error
from pathlib import Path
from uuid import uuid4

from bootstrap import read_config
from smoke import request


def wait_run(base, token, run_id, expected, timeout=120):
    """功能：等待后台目标状态。输入：连接/运行/状态/期限。输出：运行对象或安全错误。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = request(base, token, f"/api/v1/runs/{run_id}")
        if run["status"] == expected:
            return run
        if run["status"] == "failed":
            raise RuntimeError("P2 workflow failed; inspect local worker logs")
        time.sleep(0.5)
    raise TimeoutError("P2 workflow did not reach expected status")


def scenario(base, customer, approver, decision):
    """功能：验证一个真实异步审批回合。输入：两种本机身份与决定。输出：工单编号。"""
    ids = request(base, customer, "/api/v1/tickets", {
        "message": "未发货申请退款", "order_id": "DEMO-2001",
        "client_request_id": str(uuid4()),
    })
    wait_run(base, customer, ids["run_id"], "waiting_approval")
    plan = request(base, customer, f"/api/v1/tickets/{ids['ticket_id']}/proposals")["proposals"][-1]
    assert plan["status"] == "pending"
    assert plan["snapshot"]["evidence"]["version"]
    payload = {"proposal_hash": plan["proposal_hash"], "decision": decision,
               "reason": "P2 synthetic acceptance", "request_key": str(uuid4())}
    path = f"/api/v1/approvals/{plan['proposal_id']}/decisions"
    try:
        request(base, customer, path, payload)
        raise AssertionError("Customer must not approve")
    except urllib.error.HTTPError as error:
        assert error.code == 401
    first = request(base, approver, path, payload)
    assert request(base, approver, path, payload) == first
    completed = wait_run(base, customer, ids["run_id"], "succeeded")
    result = completed["result"]
    if decision == "approve":
        assert result["ticket_status"] == "simulated_completed"
        assert result["operation"]["operation_id"] == plan["operation_id"]
        assert result["operation"]["simulated"] is True
    else:
        assert result["ticket_status"] == "rejected"
        assert not result.get("operation")
    assert request(base, approver, path, payload) == first
    events = request(base, customer, f"/api/v1/tickets/{ids['ticket_id']}/audit")["events"]
    assert all("reason" not in event["data"] for event in events)
    return ids


def main():
    """功能：按先拒绝后批准演示同一合成订单。输入：配置/URL。输出：脱敏验收提示。"""
    parser = argparse.ArgumentParser(description="P2 synthetic workflow smoke test")
    parser.add_argument("--config", type=Path, default=Path(__file__).resolve().parents[1] / ".env")
    parser.add_argument("--base-url")
    args = parser.parse_args()
    values = read_config(args.config)
    base = args.base_url or f"http://127.0.0.1:{values.get('HTTP_PORT', '18080')}"
    for decision in ("reject", "approve"):
        ids = scenario(base, values["DEMO_API_TOKEN"], values["APPROVER_API_TOKEN"], decision)
        print(f"PASS: P2 {decision} / same-run resume / decision replay ({ids['run_id']})")


if __name__ == "__main__":
    main()
