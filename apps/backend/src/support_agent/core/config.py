"""作用：校验本地运行、模型和追踪配置；私密值以 SecretStr 保存，生产模式仍被拒绝。"""

from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        extra="ignore", hide_input_in_errors=True, env_parse_none_str="null"
    )

    app_env: Literal["development", "test"] = "development"
    model_provider: Literal["mock", "openai_compatible"] = "mock"
    model_base_url: str = "https://api.deepseek.com"
    model_api_key: SecretStr = SecretStr("")
    text_model: str = ""
    model_timeout_seconds: float = Field(default=30, ge=1, le=60)
    model_max_retries: int = Field(default=1, ge=0, le=2)
    model_max_tokens: int = Field(default=1024, ge=128, le=4096)
    model_input_price_per_million: float | None = Field(default=None, ge=0)
    model_output_price_per_million: float | None = Field(default=None, ge=0)
    model_cost_currency: str = Field(default="CNY", pattern=r"^[A-Z]{3}$")
    langfuse_enabled: bool = False
    langfuse_base_url: str = "https://cloud.langfuse.com"
    langfuse_public_key: SecretStr = SecretStr("")
    langfuse_secret_key: SecretStr = SecretStr("")
    database_url: SecretStr
    redis_url: SecretStr
    demo_api_token: SecretStr
    after_sales_enabled: bool = False
    approver_api_token: SecretStr = SecretStr("")
    approver_id: str = Field(default="demo-approver", pattern=r"^[a-zA-Z0-9_-]{3,64}$")
    rag_mode: Literal["lexical", "hybrid"] = "lexical"
    rag_model: str = "BAAI/bge-small-zh-v1.5"
    rag_cache_dir: str = "runtime/models"

    @field_validator("model_base_url", "langfuse_base_url")
    @classmethod
    def require_https(cls, value: str) -> str:
        """功能：限制服务端配置地址。输入：cls、URL。输出：无凭据/查询的 HTTPS URL。"""
        parts = urlsplit(value)
        if (
            parts.scheme != "https"
            or not parts.hostname
            or parts.username
            or parts.password
            or parts.query
            or parts.fragment
        ):
            raise ValueError("service URL requires HTTPS without credentials, query or fragment")
        return value.rstrip("/")

    @model_validator(mode="after")
    def require_provider_config(self):
        """功能：验证启用服务的必填项。输入：self 配置。输出：self；不回显无效值。"""
        if self.model_provider != "mock" and (
            not self.model_api_key.get_secret_value().strip() or not self.text_model.strip()
        ):
            raise ValueError("real mode requires MODEL_API_KEY and TEXT_MODEL")
        if self.langfuse_enabled and not (
            self.langfuse_public_key.get_secret_value().strip()
            and self.langfuse_secret_key.get_secret_value().strip()
        ):
            raise ValueError("Langfuse requires public and secret keys")
        if self.after_sales_enabled:
            token = self.approver_api_token.get_secret_value()
            if len(token) < 32 or token == self.demo_api_token.get_secret_value():
                raise ValueError(
                    "P2 requires a separate APPROVER_API_TOKEN of at least 32 characters"
                )
        return self

    @field_validator("demo_api_token")
    @classmethod
    def require_token(cls, value: SecretStr) -> SecretStr:
        """功能：拒绝过短或明显为占位符的演示令牌。

        输入：cls：配置类；value：SecretStr 包装的候选令牌。
        输出：SecretStr：原令牌；校验失败抛出不包含令牌值的 ValueError。
        """
        token = value.get_secret_value()
        if len(token) < 32 or token.lower().startswith(("change", "example", "replace")):
            raise ValueError("DEMO_API_TOKEN requires at least 32 characters")
        return value

    @property
    def sqlalchemy_url(self) -> str:
        """功能：提取 SQLAlchemy 使用的数据库连接串。

        输入：self：包含 database_url 密文包装值的配置实例。
        输出：str：明文连接串，仅供内部驱动使用，不能记录到日志。
        """
        return self.database_url.get_secret_value()

    @property
    def checkpoint_url(self) -> str:
        """功能：将 SQLAlchemy 连接串转换为 psycopg 检查点连接串。

        输入：self：配置实例，隐式读取 sqlalchemy_url。
        输出：str：使用 postgresql:// 前缀的明文连接串，仅供内部使用。
        """
        return self.sqlalchemy_url.replace("postgresql+psycopg://", "postgresql://", 1)


@lru_cache
def get_settings() -> Settings:
    """功能：从进程环境读取、校验并缓存应用配置。

    输入：无显式参数；隐式读取环境变量，配置必须满足 Settings 约束。
    输出：Settings：缓存的配置实例；缺失或无效配置抛出校验异常。
    """
    return Settings()
