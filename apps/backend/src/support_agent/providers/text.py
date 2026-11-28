"""作用：调用 OpenAI 兼容文本接口，校验 JSON 输出，记录用量并限制超时及重试。"""

import json
from contextlib import nullcontext
from time import monotonic
from time import sleep as default_sleep
from uuid import uuid4

import httpx
from pydantic import BaseModel, ValidationError

from support_agent.core.config import Settings


class ModelError(RuntimeError):
    """作用：只携带安全错误码，禁止传播供应商正文、请求或密钥。"""


class TextClient:
    """作用：为一条工作流提供结构化生成接口与逐次 HTTP 调用指标。"""

    def __init__(self, settings: Settings, *, transport=None, sleep=default_sleep, observer=None):
        """功能：绑定配置与边界依赖。输入：settings、传输/等待/观测。输出：实例，无网络操作。"""
        self.settings = settings
        self.transport = transport
        self.sleep = sleep
        self.observer = observer
        self.metrics = []

    def generate(self, stage: str, schema: type[BaseModel], data: dict):
        """功能：生成并校验结构化结果。输入：阶段、输出模型、可信/不可信数据。输出：模型实例。"""
        from support_agent.agents.prompts import PROMPT_VERSION, PROMPTS

        settings = self.settings
        payload = {
            "model": settings.text_model,
            "messages": [
                {
                    "role": "system",
                    "content": PROMPTS[stage]
                    + "\nJSON schema: "
                    + json.dumps(schema.model_json_schema(), ensure_ascii=False),
                },
                {"role": "user", "content": json.dumps(data, ensure_ascii=False)},
            ],
            "response_format": {"type": "json_object"},
            "max_tokens": settings.model_max_tokens,
            "stream": False,
        }
        for attempt in range(settings.model_max_retries + 1):
            started = monotonic()
            metric = {
                "call_id": str(uuid4()),
                "stage": stage,
                "model": settings.text_model,
                "prompt_version": PROMPT_VERSION,
                "attempt": attempt + 1,
                "status": "failed",
                "input_tokens": None,
                "output_tokens": None,
                "cost_estimate": None,
                "cost_currency": settings.model_cost_currency,
            }
            code, retryable = "model_invalid_output", False
            observation = (
                self.observer.span("model-" + stage, "generation", model=settings.text_model)
                if self.observer
                else nullcontext()
            )
            span = observation.__enter__()
            try:
                with httpx.Client(
                    timeout=settings.model_timeout_seconds,
                    transport=self.transport,
                    follow_redirects=False,
                    trust_env=False,
                ) as client:
                    response = client.post(
                        settings.model_base_url + "/chat/completions",
                        headers={
                            "Authorization": "Bearer " + settings.model_api_key.get_secret_value()
                        },
                        json=payload,
                    )
                if response.status_code != 200:
                    retryable = response.status_code in (429, 500, 502, 503, 504)
                    code = (
                        "model_auth_failed"
                        if response.status_code in (401, 403)
                        else "model_http_failed"
                    )
                    raise ModelError(code)
                body = response.json()
                usage = body.get("usage") or {}
                for source, target in (
                    ("prompt_tokens", "input_tokens"),
                    ("completion_tokens", "output_tokens"),
                ):
                    value = usage.get(source)
                    if type(value) is int and value >= 0:
                        metric[target] = value
                if all(metric[key] is not None for key in ("input_tokens", "output_tokens")) and (
                    settings.model_input_price_per_million is not None
                    and settings.model_output_price_per_million is not None
                ):
                    metric["cost_estimate"] = (
                        metric["input_tokens"] * settings.model_input_price_per_million
                        + metric["output_tokens"] * settings.model_output_price_per_million
                    ) / 1_000_000
                choice = body["choices"][0]
                if choice["finish_reason"] != "stop" or choice["message"].get("refusal"):
                    raise ModelError(code)
                result = schema.model_validate_json(choice["message"]["content"])
                metric["status"] = "succeeded"
                return result
            except httpx.TimeoutException:
                code, retryable = "model_timeout", True
            except httpx.TransportError:
                code, retryable = "model_unavailable", True
            except (
                ValueError,
                ValidationError,
                KeyError,
                IndexError,
                TypeError,
                AttributeError,
                ModelError,
            ):
                pass
            finally:
                metric["elapsed_ms"] = round((monotonic() - started) * 1000)
                metric["error_code"] = None if metric["status"] == "succeeded" else code
                self.metrics.append(metric)
                if self.observer:
                    self.observer.update_generation(span, metric)
                observation.__exit__(None, None, None)
            if not retryable or attempt >= settings.model_max_retries:
                raise ModelError(code) from None
            self.sleep(min(2**attempt, 4))
        raise ModelError("model_unavailable")
