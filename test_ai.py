#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI 模块单元测试：白名单校验、越权拒绝、异步接口、配置遮蔽。"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ai.hooks import (
    ALLOWED_ACTIONS,
    NoopProvider,
    parse_model_json,
    validate_commands,
)
from ai.providers import get_provider

passed = 0
failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  OK  {name}")
    else:
        failed += 1
        print(f"  FAIL {name}  {detail}")


def test_whitelist():
    print("\n[1] 白名单放行")
    raw = [
        {"action": "mouse_move", "x": 100, "y": 200},
        {"action": "click", "x": 300, "y": 400, "button": "left"},
        {"action": "key_combo", "keys": ["ctrl", "c"]},
        {"action": "type_text", "text": "hello"},
        {"action": "scroll", "delta": -3},
    ]
    clean, rejected = validate_commands(raw)
    check("5 条合法指令全通过", len(clean) == 5, str(clean))
    check("无拒绝项", not rejected, str(rejected))
    check("click 补齐默认参数", clean[1].get("clicks") == 1, str(clean[1]))
    check("动作都在白名单内", all(c["action"] in ALLOWED_ACTIONS for c in clean))


def test_privilege_escalation():
    print("\n[2] 越权与非法输入拒绝")
    raw = [
        {"action": "delete_file", "path": "C:/Windows"},
        {"action": "run_command", "cmd": "calc.exe"},
        {"action": "clipboard_read"},
        {"action": "mouse_move", "x": 999999, "y": 5},
        {"action": "click", "x": "oops", "y": 5},
        "not a dict",
    ]
    clean, rejected = validate_commands(raw)
    check("高危动作全部拦截", len(clean) == 0, str(clean))
    # #5 同时触发"类型错误"和"缺少坐标"两条原因，故为 7 条
    check("拒绝原因逐条给出", len(rejected) == 7, str(rejected))
    check("越权原因含动作名", any("delete_file" in r for r in rejected), str(rejected))
    check("坐标越界被拒", any("坐标" in r for r in rejected), str(rejected))


def test_normalization():
    print("\n[3] 数值归一化与上限")
    raw = [
        {"action": "scroll", "delta": 5000},
        {"action": "type_text", "text": "x" * 3000},
        {"action": "click", "x": 1, "y": 2, "clicks": 99},
    ]
    clean, rejected = validate_commands(raw)
    check("滚动钳制到 20", clean[0]["delta"] == 20, str(clean[0]))
    check("长文本截断到 2000", len(clean[1]["text"]) == 2000)
    check("点击次数超限直接拒绝", len(clean) == 2, str(clean))
    check("给出对应提示", any("点击次数" in r for r in rejected), str(rejected))


def test_parse():
    print("\n[4] 模型输出解析")
    cases = [
        ('```json\n[{"action":"key_press","key":"enter"}]\n```', 1),
        ('Here: [{"action":"click","x":1,"y":2}] done', 1),
        ("not json at all", 0),
        ('{"action":"click"}', 0),
    ]
    for text, expected in cases:
        got = parse_model_json(text)
        check(f"解析 {text[:18]!r}", len(got) == expected, str(got))


def test_async_providers():
    print("\n[5] 异步 Provider 协议")
    noop = NoopProvider()
    check("NoopProvider 是协程", asyncio.iscoroutinefunction(noop.plan))
    result = asyncio.run(noop.plan("AAAA", "点确定"))
    check("NoopProvider 返回空", result == [])

    for kind in ("none", "local", "cloud"):
        p = get_provider(kind, {"api_key": "SECRET"})
        check(f"{kind} 有协程 plan", asyncio.iscoroutinefunction(p.plan))
    check("未知类型回退 Noop", isinstance(get_provider("???", {}), NoopProvider))


def test_malformed():
    print("\n[6] 畸形输入不崩溃")
    for raw in (None, {}, "string", 42, [None], [[]], [{"action": None}]):
        clean, rejected = validate_commands(raw)
        check(f"{type(raw).__name__} 安全处理", isinstance(clean, list) and isinstance(rejected, list))


if __name__ == "__main__":
    test_whitelist()
    test_privilege_escalation()
    test_normalization()
    test_parse()
    test_async_providers()
    test_malformed()
    print(f"\n结果: {passed} 通过 / {failed} 失败")
    sys.exit(1 if failed else 0)
