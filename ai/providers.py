"""AI Provider 实现：本地 Ollama 与云端 OpenAI 兼容 API。

两个 Provider 都只做一件事：把「屏幕帧 + 自然语言」交给模型，
把模型回复解析成候选指令列表。校验由 hooks.validate_commands 负责，
执行由 agent.execute_command 负责——AI 层不碰任何系统 API。

安全约束：
  - API key 只作为请求头发送，绝不写入日志或返回给前端；
  - 本地默认端点 127.0.0.1，云端端点由用户配置，不做自动发现。
"""

from __future__ import annotations

import asyncio
from typing import Any

import aiohttp

from .hooks import AICommandProvider, parse_model_json

SYSTEM_PROMPT = """你是一个远程桌面操作助手。你会收到一张屏幕截图和用户的自然语言指令。
你的任务是输出一串键鼠操作，完成用户的意图。

严格规则：
1. 只输出一个 JSON 数组，不要任何解释文字、不要 Markdown 围栏。
2. 数组中每个元素是一个操作对象，action 只能是以下之一：
   - {"action":"mouse_move","x":整数,"y":整数}
   - {"action":"click","x":整数,"y":整数,"button":"left|right|middle","clicks":整数}
   - {"action":"mouse_down","button":"left|right|middle"}
   - {"action":"mouse_up","button":"left|right|middle"}
   - {"action":"scroll","delta":整数}   // delta>0 向上，<0 向下
   - {"action":"key_press","key":"按键名"}   // 如 enter, esc, a
   - {"action":"key_combo","keys":["ctrl","c"]}
   - {"action":"type_text","text":"要输入的文本"}
3. 坐标是屏幕上的绝对像素位置，左上角为 (0,0)。
4. 不要输出文件、剪贴板、网络、进程、注册表等任何非键鼠操作。
5. 如果看不清、不确定或指令超出上述范围，输出空数组 []。
6. 一次最多输出 20 个操作，够用即可，不要冗余。

例子：用户说"点右下角的确定按钮" →
[{"action":"click","x":1820,"y":980,"button":"left"}]
"""


def _user_text(instruction: str) -> str:
    return f"用户指令：{instruction}\n\n请输出 JSON 数组。"


def _sanitize(text: str, secret: str) -> str:
    """从错误信息里抹掉 API key，避免泄漏到日志。"""
    if not secret:
        return text
    return text.replace(secret, "***")


class LocalProvider:
    """本地 Ollama 视觉模型，默认 http://127.0.0.1:11434。"""

    def __init__(self, endpoint: str = "http://127.0.0.1:11434",
                 model: str = "qwen2.5-vl", timeout: float = 120.0):
        self.endpoint = endpoint.rstrip("/")
        self.model = model
        self.timeout = timeout

    async def plan(self, screen_b64: str, instruction: str) -> list[dict[str, Any]]:
        url = f"{self.endpoint}/api/chat"
        payload = {
            "model": self.model,
            "stream": False,
            "format": "json",
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": _user_text(instruction),
                 "images": [screen_b64]},
            ],
        }
        timeout = aiohttp.ClientTimeout(total=self.timeout)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(url, json=payload) as resp:
                if resp.status != 200:
                    body = _sanitize((await resp.text())[:300], "")
                    raise RuntimeError(f"Ollama HTTP {resp.status}: {body}")
                data = await resp.json(content_type=None)
        content = (data.get("message") or {}).get("content", "")
        return parse_model_json(content)


class CloudProvider:
    """OpenAI 兼容的云端视觉 API（OpenAI / 通义 / DeepSeek 等）。"""

    def __init__(self, endpoint: str, model: str, api_key: str,
                 timeout: float = 120.0):
        self.endpoint = endpoint.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout = timeout

    async def plan(self, screen_b64: str, instruction: str) -> list[dict[str, Any]]:
        if not self.api_key:
            raise RuntimeError("云端 AI 未配置 API key")
        # 兼容用户填 https://api.openai.com 或 https://api.openai.com/v1
        base = self.endpoint
        if not base.endswith("/chat/completions"):
            if not base.endswith("/v1"):
                base += "/v1"
            base += "/chat/completions"
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": [
                    {"type": "text", "text": _user_text(instruction)},
                    {"type": "image_url",
                     "image_url": {"url": f"data:image/jpeg;base64,{screen_b64}"}},
                ]},
            ],
            "max_tokens": 1024,
        }
        headers = {"Authorization": f"Bearer {self.api_key}",
                   "Content-Type": "application/json"}
        timeout = aiohttp.ClientTimeout(total=self.timeout)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(base, json=payload, headers=headers) as resp:
                    if resp.status != 200:
                        body = _sanitize((await resp.text())[:300], self.api_key)
                        raise RuntimeError(f"云端 AI HTTP {resp.status}: {body}")
                    data = await resp.json(content_type=None)
        except aiohttp.ClientError as e:
            raise RuntimeError(_sanitize(str(e), self.api_key)) from None
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise RuntimeError("云端 AI 返回格式无法识别")
        return parse_model_json(content)


def get_provider(kind: str, cfg: dict) -> AICommandProvider:
    """按配置构造 Provider。未知类型一律回退到 NoopProvider。"""
    from .hooks import NoopProvider

    if kind == "local":
        return LocalProvider(
            endpoint=cfg.get("endpoint") or "http://127.0.0.1:11434",
            model=cfg.get("model") or "qwen2.5-vl",
        )
    if kind == "cloud":
        return CloudProvider(
            endpoint=cfg.get("endpoint") or "https://api.openai.com",
            model=cfg.get("model") or "gpt-4o-mini",
            api_key=cfg.get("api_key") or "",
        )
    return NoopProvider()
