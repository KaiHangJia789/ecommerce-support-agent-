"""作用：为任务进程提供启动入口。"""

from support_agent.core.logging import configure_logging
from support_agent.tasks.app import app

configure_logging()

__all__ = ["app"]
