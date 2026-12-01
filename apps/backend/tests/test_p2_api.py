"""作用：验证客户与审批权限分离，客户端不能自报身份或批准其他摘要。"""

from uuid import uuid4

from fastapi.testclient import TestClient
from test_approvals import setup_proposal

from support_agent.core.config import Settings
from support_agent.main import create_app


def test_customer_token_cannot_approve_and_actor_is_server_owned(factory):
    """功能：校验审批入口角色。输入：数据库。输出：客户401、自报身份422、合法审批成功。"""
    proposal = setup_proposal(factory)
    settings = Settings(
        app_env="test",
        database_url="sqlite://",
        redis_url="redis://localhost/0",
        demo_api_token="customer_" + "a" * 40,
        approver_api_token="approver_" + "b" * 40,
        after_sales_enabled=True,
        rag_mode="lexical",
    )
    with TestClient(create_app(settings, factory)) as client:
        body = {
            "proposal_hash": proposal["proposal_hash"],
            "decision": "approve",
            "reason": "核对政策与金额",
            "request_key": str(uuid4()),
        }
        path = f"/api/v1/approvals/{proposal['proposal_id']}/decisions"
        headers = {"Authorization": "Bearer " + settings.demo_api_token.get_secret_value()}
        assert client.post(path, json=body, headers=headers).status_code == 401
        headers = {"Authorization": "Bearer " + settings.approver_api_token.get_secret_value()}
        assert (
            client.post(path, json=body | {"actor": "fake-admin"}, headers=headers).status_code
            == 422
        )
        response = client.post(path, json=body, headers=headers)
        assert response.status_code == 200
        assert response.json()["actor"] == "demo-approver"
