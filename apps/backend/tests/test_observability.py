"""作用：验证可关闭追踪和 SDK 导出元数据，追踪故障不阻断工作流。"""

import httpx
from langfuse import Langfuse
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from test_provider import Answer, config, response

from support_agent.core.observability import Observer
from support_agent.providers.text import TextClient


def test_disabled_observability_never_constructs_external_client():
    """功能：验证默认不发送追踪。输入：无。输出：None。"""
    observer = Observer(config())
    with observer.span("workflow"):
        client = TextClient(
            config(), transport=httpx.MockTransport(lambda _: response()), observer=observer
        )
        assert client.generate("classify", Answer, {}).intent == "logistics"
    assert observer.client is None


def test_broken_observability_does_not_change_model_result():
    """功能：防止追踪异常升级为工单错误。输入：无。输出：None。"""

    class Broken:
        def start_as_current_observation(self, **kwargs):
            """功能：模拟追踪故障。输入：kwargs。输出：抛出异常。"""
            raise RuntimeError("PRIVATE TELEMETRY BODY")

        def flush(self):
            """功能：模拟 flush 故障。输入：无。输出：抛出异常。"""
            raise RuntimeError("PRIVATE")

    observer = Observer(config(), sdk_client=Broken())
    with observer.span("workflow"):
        client = TextClient(
            config(), transport=httpx.MockTransport(lambda _: response()), observer=observer
        )
        assert client.generate("classify", Answer, {}).intent == "logistics"
    observer.flush()


def test_real_sdk_exports_nested_generation_without_customer_content():
    """功能：验证实际 SDK 跨度、嵌套、用量与脱敏。输入：无。输出：None。"""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    sdk = Langfuse(
        public_key="pk-lf-synthetic-test",
        secret_key="synthetic-secret",
        base_url="https://example.invalid",
        tracer_provider=provider,
        span_exporter=exporter,
    )
    observer = Observer(config(), sdk_client=sdk)
    with observer.span("workflow", "chain", run_id="synthetic-run"):
        with observer.span("classify", "agent"):
            client = TextClient(
                config(), transport=httpx.MockTransport(lambda _: response()), observer=observer
            )
            client.generate("classify", Answer, {"message": "PRIVATE CUSTOMER MESSAGE"})
    observer.flush()
    spans = exporter.get_finished_spans()
    assert len(spans) == 3
    generation = next(span for span in spans if span.name == "model-classify")
    agent = next(span for span in spans if span.name == "classify")
    assert generation.parent.span_id == agent.context.span_id
    assert generation.end_time >= generation.start_time
    assert "PRIVATE CUSTOMER MESSAGE" not in str([span.attributes for span in spans])
    assert "synthetic-secret" not in str([span.attributes for span in spans])
    assert any("20" in str(value) for value in generation.attributes.values())
    sdk.shutdown()
