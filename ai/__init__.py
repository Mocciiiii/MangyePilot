"""MangyePilot AI 远程控制模块。

设计原则：AI 只做决策，执行层保持最小权限。
所有指令必须经过白名单校验与人工确认后才会下发到被控端。
"""

from .hooks import (
    AICommandProvider,
    NoopProvider,
    validate_commands,
    ALLOWED_ACTIONS,
)

from .providers import LocalProvider, CloudProvider, get_provider

__all__ = [
    "AICommandProvider",
    "NoopProvider",
    "validate_commands",
    "ALLOWED_ACTIONS",
    "LocalProvider",
    "CloudProvider",
    "get_provider",
]
