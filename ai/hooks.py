"""AI 远程控制模块的扩展点约定与安全校验。

设计原则：
  1. AI 只负责"决策"，执行层只接受白名单指令；
  2. 所有指令必须经过 validate_commands 校验，越权的一律丢弃；
  3. 默认要求人工确认，确认开关由用户显式开启；
  4. AI Provider 只在自身内部访问模型服务，不碰文件/系统/进程。
"""

from __future__ import annotations

import re
from typing import Protocol, Any

# 与 agent.execute_command 严格对齐的白名单。
# 任何新增 action 必须同时改这里和 agent.execute_command，否则校验会通过但执行失败。
ALLOWED_ACTIONS = frozenset({
    "mouse_move", "mouse_down", "mouse_up", "click",
    "scroll", "key_press", "key_combo", "type_text",
})

# 每个 action 允许的参数及类型。缺省参数交给执行层用默认值。
_SCHEMA: dict[str, dict[str, tuple]] = {
    "mouse_move":  {"x": (int, float), "y": (int, float)},
    "mouse_down":  {"button": (str,)},
    "mouse_up":    {"button": (str,)},
    "click":       {"x": (int, float), "y": (int, float),
                    "button": (str,), "clicks": (int,)},
    "scroll":      {"delta": (int,)},
    "key_press":   {"key": (str,)},
    "key_combo":   {"keys": (list,)},
    "type_text":   {"text": (str,)},
}

_MAX_COORD = 100_000
_MAX_SCROLL = 20
_MAX_CLICKS = 5
_MAX_TEXT_LEN = 2000
_MAX_KEYS = 8
_MAX_COMMANDS = 100


class AICommandProvider(Protocol):
    """把屏幕画面与自然语言指令转换为候选键鼠指令。"""

    async def plan(self, screen_b64: str, instruction: str) -> list[dict[str, Any]]:
        """返回候选指令列表（尚未校验，校验由调用方负责）。

        参数：
            screen_b64: 最近一帧的 JPEG base64（不含 data: 前缀）
            instruction: 用户的自然语言指令
        返回：
            指令字典列表；每个字典必须包含 action 字段。
            无法理解时返回空列表，不得猜测或执行越权操作。
        """
        ...


class NoopProvider:
    """默认实现：不做任何事，作为安全兜底。"""

    async def plan(self, screen_b64: str, instruction: str) -> list[dict[str, Any]]:
        return []


def _coerce(value: Any, typ: tuple) -> Any:
    """把值转换为目标类型；失败返回 None。bool 不算 int。"""
    if isinstance(value, bool):
        return None
    if typ == (int,):
        if isinstance(value, int):
            return value
        if isinstance(value, float) and value.is_integer():
            return int(value)
        return None
    if typ == (int, float):
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return value
        return None
    if typ == (str,):
        return value if isinstance(value, str) else None
    if typ == (list,):
        return value if isinstance(value, list) else None
    return None


def validate_commands(raw: Any) -> tuple[list[dict[str, Any]], list[str]]:
    """校验模型输出的指令，返回 (合法指令列表, 拒绝原因列表)。

    只保留白名单内的 action 和已声明的参数；未知字段一律丢弃。
    逐条过滤而不是整批失败，方便控制端展示"哪些被拦下来了"。
    """
    rejected: list[str] = []
    if not isinstance(raw, list):
        return [], ["模型输出格式错误：应为指令数组"]

    clean: list[dict[str, Any]] = []
    for i, item in enumerate(raw):
        label = f"#{i + 1}"
        if not isinstance(item, dict):
            rejected.append(f"{label} 不是对象")
            continue

        action = item.get("action")
        if action not in ALLOWED_ACTIONS:
            rejected.append(f"{label} 越权动作 {action!r} 已拒绝")
            continue

        cmd: dict[str, Any] = {"action": action}
        for key, typ in _SCHEMA[action].items():
            if key not in item:
                continue
            val = _coerce(item[key], typ)
            if val is None:
                rejected.append(f"{label} 参数 {key} 类型错误")
                continue
            cmd[key] = val

        if action == "mouse_move":
            if "x" not in cmd or "y" not in cmd:
                rejected.append(f"{label} 缺少坐标")
                continue
            if not (-_MAX_COORD <= cmd["x"] <= _MAX_COORD and
                    -_MAX_COORD <= cmd["y"] <= _MAX_COORD):
                rejected.append(f"{label} 坐标超出范围")
                continue
        elif action == "click":
            # AI 说"点某处"就必须给出完整坐标，否则可能误点当前位置
            if "x" not in cmd or "y" not in cmd:
                rejected.append(f"{label} 点击缺少坐标")
                continue
            if not (-_MAX_COORD <= cmd["x"] <= _MAX_COORD and
                    -_MAX_COORD <= cmd["y"] <= _MAX_COORD):
                rejected.append(f"{label} 坐标超出范围")
                continue
            cmd.setdefault("button", "left")
            cmd.setdefault("clicks", 1)
            if cmd["button"] not in ("left", "right", "middle"):
                rejected.append(f"{label} 鼠标按键非法")
                continue
            if not (1 <= cmd["clicks"] <= _MAX_CLICKS):
                rejected.append(f"{label} 点击次数超出范围")
                continue
        elif action in ("mouse_down", "mouse_up"):
            cmd.setdefault("button", "left")
            if cmd["button"] not in ("left", "right", "middle"):
                rejected.append(f"{label} 鼠标按键非法")
                continue
        elif action == "scroll":
            if "delta" not in cmd:
                rejected.append(f"{label} 缺少滚动格数")
                continue
            cmd["delta"] = max(-_MAX_SCROLL, min(_MAX_SCROLL, cmd["delta"]))
        elif action == "key_press":
            if not cmd.get("key") or len(cmd["key"]) > 32:
                rejected.append(f"{label} 按键名非法")
                continue
        elif action == "key_combo":
            keys = cmd.get("keys")
            if not keys or len(keys) > _MAX_KEYS or not all(isinstance(k, str) and k for k in keys):
                rejected.append(f"{label} 组合键非法")
                continue
        elif action == "type_text":
            if "text" not in cmd:
                rejected.append(f"{label} 缺少文本")
                continue
            if len(cmd["text"]) > _MAX_TEXT_LEN:
                rejected.append(f"{label} 文本过长已截断")
                cmd["text"] = cmd["text"][:_MAX_TEXT_LEN]

        clean.append(cmd)
        if len(clean) >= _MAX_COMMANDS:
            rejected.append(f"指令数超过 {_MAX_COMMANDS} 条，其余已丢弃")
            break

    return clean, rejected


_JSON_BLOCK = re.compile(r"```(?:json)?\s*(\[[\s\S]*?\])\s*```", re.IGNORECASE)


def parse_model_json(text: str) -> Any:
    """从模型回复里提取 JSON 数组，容忍 ```json``` 围栏和前后废话。"""
    if not isinstance(text, str):
        return []
    m = _JSON_BLOCK.search(text)
    candidate = m.group(1) if m else text
    if not candidate.strip().startswith("["):
        start, end = candidate.find("["), candidate.rfind("]")
        if start >= 0 and end > start:
            candidate = candidate[start:end + 1]
    import json
    try:
        parsed = json.loads(candidate)
    except Exception:
        return []
    # 契约：只返回指令数组。模型偶尔吐出单个对象，不能让下游拿到 dict。
    return parsed if isinstance(parsed, list) else []
