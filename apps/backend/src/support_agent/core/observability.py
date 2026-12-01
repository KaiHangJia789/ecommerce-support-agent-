"""作用：可关闭的 Langfuse 元数据追踪，隔离 SDK 故障，不上传客户原文或凭据。"""

import logging
from contextlib import contextmanager

from support_agent.core.config import Settings

logger = logging.getLogger("support_agent")


class Observer:
    """作用：为单个运行提供受保护的链路、Agent、工具和模型跨度。"""

    def __init__(self, settings: Settings, sdk_client=None):
        """功能：仅显式启用时创建 SDK。输入：配置及可选 SDK。输出：观测实例。"""
        self.client = sdk_client
        if self.client is None and settings.langfuse_enabled:
            try:
                from langfuse import Langfuse

                self.client = Langfuse(
                    public_key=settings.langfuse_public_key.get_secret_value(),
                    secret_key=settings.langfuse_secret_key.get_secret_value(),
                    base_url=settings.langfuse_base_url,
                    environment=settings.app_env,
                    release="p2-after-sales-v1" if settings.after_sales_enabled else "p1-text-v1",
                    timeout=3,
                )
            except Exception:
                logger.warning("telemetry_initialization_failed")

    @contextmanager
    def span(self, name: str, kind="span", *, model=None, **metadata):
        """功能：安全建立/退出观测。输入：名称、类型、模型及安全元数据。输出：yield span/None。"""
        context, span = None, None
        if self.client:
            try:
                context = self.client.start_as_current_observation(
                    name=name,
                    as_type=kind,
                    model=model,
                    metadata=metadata,
                    input={"capture": "metadata_only"},
                )
                span = context.__enter__()
            except Exception:
                context = None
                logger.warning("telemetry_span_failed")
        try:
            yield span
        finally:
            if context:
                try:
                    # SDK never receives business exception objects with private messages.
                    context.__exit__(None, None, None)
                except Exception:
                    logger.warning("telemetry_span_end_failed")

    def update_generation(self, span, metric: dict):
        """功能：记录安全模型指标。输入：跨度及指标。输出：None，不传播 SDK 异常。"""
        if span is None:
            return
        try:
            usage = {
                key: metric[source]
                for key, source in (("input", "input_tokens"), ("output", "output_tokens"))
                if metric[source] is not None
            }
            span.update(
                usage_details=usage,
                output={"status": metric["status"]},
                metadata=metric,
                level="ERROR" if metric["status"] == "failed" else "DEFAULT",
                status_message=metric["error_code"],
            )
        except Exception:
            logger.warning("telemetry_generation_failed")

    def flush(self):
        """功能：提交缓冲追踪。输入：self。输出：None，失败只输出安全日志。"""
        if self.client:
            try:
                self.client.flush()
            except Exception:
                logger.warning("telemetry_flush_failed")
