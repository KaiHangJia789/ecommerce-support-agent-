"""作用：配置至少一次任务投递、Worker 重启恢复和长模型调用的任务时间预算。"""

from celery import Celery

from support_agent.core.config import get_settings

settings = get_settings()
app = Celery(
    "support", broker=settings.redis_url.get_secret_value(), include=["support_agent.tasks.jobs"]
)
app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    task_ignore_result=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    broker_transport_options={"visibility_timeout": 900},
    task_soft_time_limit=600,
    task_time_limit=660,
    beat_schedule={"outbox": {"task": "support.dispatch", "schedule": 2.0}},
    timezone="UTC",
)
