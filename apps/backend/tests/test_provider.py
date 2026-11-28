"""作用：验证真实 HTTP 模型适配器的契约、失败隔离与重试预算；不连接付费服务。"""

import json

import httpx
import pytest
from pydantic import BaseModel, ValidationError

from support_agent.core.config import Settings
from support_agent.providers.text import ModelError, TextClient


class Answer(BaseModel):
    intent: str


def config(**changes):
    """功能：构造无真实凭据的模型配置。输入：字段覆盖 changes。输出：Settings。"""
    return Settings(
        **{
            "database_url": "sqlite://",
            "redis_url": "redis://localhost/0",
            "demo_api_token": "t" * 40,
            "model_provider": "openai_compatible",
            "model_api_key": "synthetic-test-credential",
            "text_model": "test-model",
            "model_max_retries": 1,
            **changes,
        }
    )


def response(content='{"intent":"logistics"}', **changes):
    """功能：构造供应商响应。输入：JSON 内容及覆盖 changes。输出：httpx.Response。"""
    return httpx.Response(
        200,
        json={
            "model": "test-model",
            "choices": [{"finish_reason": "stop", "message": {"content": content}}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 5},
            **changes,
        },
    )


def test_http_contract_and_unknown_cost():
    """功能：防止错误鉴权/非 JSON 请求及未知费用伪报。输入：无。输出：None，断言响应指标。"""
    requests = []

    def serve(request):
        """功能：记录真实客户端发来的 HTTP。输入：request。输出：合成响应。"""
        requests.append(request)
        return response()

    client = TextClient(config(), transport=httpx.MockTransport(serve))
    result = client.generate("classify", Answer, {"message": "物流在哪"})
    assert result.intent == "logistics"
    assert str(requests[0].url) == "https://api.deepseek.com/chat/completions"
    body = json.loads(requests[0].content)
    assert body["response_format"] == {"type": "json_object"}
    assert body["model"] == "test-model"
    assert requests[0].headers["authorization"] == "Bearer synthetic-test-credential"
    assert client.metrics[0]["input_tokens"] == 20
    assert client.metrics[0]["cost_estimate"] is None


@pytest.mark.parametrize("status,expected_requests", [(429, 2), (503, 2), (401, 1), (400, 1)])
def test_retry_budget_and_safe_error(status, expected_requests):
    """功能：防止无限重试及供应商正文泄露。输入：状态与请求次数。输出：None。"""
    requests = []

    def serve(request):
        """功能：模拟供应商故障。输入：request。输出：含假敏感正文的错误响应。"""
        requests.append(request)
        return httpx.Response(status, text="synthetic-test-credential PRIVATE BODY")

    client = TextClient(config(), transport=httpx.MockTransport(serve), sleep=lambda _: None)
    with pytest.raises(ModelError) as caught:
        client.generate("classify", Answer, {"message": "查询"})
    assert len(requests) == expected_requests
    assert "PRIVATE" not in str(caught.value)
    assert "credential" not in str(caught.value)
    assert len(client.metrics) == expected_requests
    assert all(item["status"] == "failed" for item in client.metrics)


@pytest.mark.parametrize("content", ["not json", '{"wrong":"field"}', "{}"])
def test_invalid_model_output_is_not_mock_fallback(content):
    """功能：防止非法模型结果被默认为成功。输入：非法内容。输出：None。"""
    client = TextClient(config(), transport=httpx.MockTransport(lambda _: response(content)))
    with pytest.raises(ModelError, match="model_invalid_output"):
        client.generate("classify", Answer, {})
    assert client.metrics[0]["status"] == "failed"
    assert client.metrics[0]["input_tokens"] == 20


def test_timeout_is_bounded_and_safe():
    """功能：验证超时仅在预算内重试。输入：无。输出：None。"""

    def serve(request):
        """功能：模拟连接超时。输入：request。输出：抛出超时。"""
        raise httpx.ReadTimeout("PRIVATE", request=request)

    client = TextClient(config(), transport=httpx.MockTransport(serve), sleep=lambda _: None)
    with pytest.raises(ModelError, match="model_timeout"):
        client.generate("classify", Answer, {})
    assert len(client.metrics) == 2


def test_truncated_response_rejected_and_usage_preserved():
    """功能：防止截断回复进入工作流。输入：无。输出：None。"""
    payload = {"choices": [{"finish_reason": "length", "message": {"content": "{}"}}]}
    client = TextClient(config(), transport=httpx.MockTransport(lambda _: response(**payload)))
    with pytest.raises(ModelError, match="model_invalid_output"):
        client.generate("classify", Answer, {})
    assert client.metrics[0]["output_tokens"] == 5


@pytest.mark.parametrize(
    "changes",
    [
        {"model_api_key": ""},
        {"text_model": ""},
        {"model_base_url": "http://api.deepseek.com"},
        {"model_base_url": "https://user:pass@api.deepseek.com"},
        {"model_base_url": "https://api.deepseek.com/?key=secret"},
    ],
)
def test_real_mode_requires_valid_private_configuration(changes):
    """功能：防止缺凭据或不安全地址启动。输入：错误配置。输出：None。"""
    with pytest.raises(ValidationError):
        config(**changes)


def test_credentials_redacted_and_explicit_cost():
    """功能：验证配置脱敏及指定单价的费用计算。输入：无。输出：None。"""
    settings = config(model_input_price_per_million=2, model_output_price_per_million=4)
    assert "synthetic-test-credential" not in repr(settings)
    client = TextClient(settings, transport=httpx.MockTransport(lambda _: response()))
    client.generate("classify", Answer, {})
    assert client.metrics[0]["cost_estimate"] == pytest.approx(0.00006)
