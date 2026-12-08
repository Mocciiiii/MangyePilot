"""AI 远程控制模块的扩展点约定（当前不参与运行链路）。

设计原则：AI 只负责"决策"，执行层只接受白名单指令。

后续实现 AI 模块时：
1. 实现 AICommandProvider 协议，返回键鼠指令列表；
2. 指令结构必须与 agent.py 的 execute_command 白名单一致；
3. 默认要求人工确认，确认开关由用户显式开启；
4. 不得在 AI 模块中直接调用文件、网络或进程相关 API。
"""

from __future__ import annotations

from typing import Protocol, Any


class AICommandProvider(Protocol):
    """把屏幕画面与自然语言指令转换为候选键鼠指令。"""

    def plan(self, screen: bytes, instruction: str) -> list[dict[str, Any]]:
        """返回白名单指令列表，例如：

        [{"action": "mouse_move", "x": 100, "y": 200},
         {"action": "click", "button": "left"}]

        参数：
            screen: JPEG 编码的屏幕帧字节
            instruction: 用户的自然语言指令
        返回：
            指令字典列表；每个字典必须包含 action 字段且在白名单内。
            无法理解时返回空列表，不得猜测或执行越权操作。
        """
        ...


class NoopProvider:
    """默认实现：不做任何事，作为安全兜底。"""

    def plan(self, screen: bytes, instruction: str) -> list[dict[str, Any]]:
        return []
