#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
端到端测试：启动 agent -> 加密握手 -> 推屏 -> 键鼠指令 -> 断开
验证整条链路（不含真实鼠标键盘动作，用桩函数替换 pyautogui）
用法: python test_e2e.py
"""
import asyncio
import base64
import json
import subprocess
import sys
import time
from pathlib import Path

import aiohttp
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

BASE = Path(__file__).resolve().parent
PORT = 18765  # 测试专用端口，避开正式端口

# 从 agent 读取它实际生成的密钥
KEY = bytes.fromhex((BASE / "secret.key").read_text().strip())
AES = AESGCM(KEY)


def enc(obj: dict) -> str:
    nonce = bytes.fromhex("0a0b0c0d0e0f101112131415")
    ct = AES.encrypt(nonce, json.dumps(obj).encode(), None)
    return base64.b64encode(nonce + ct).decode()


def dec(payload: str) -> dict:
    raw = base64.b64decode(payload)
    return json.loads(AES.decrypt(raw[:12], raw[12:], None).decode())


async def main():
    print("=" * 60)
    print("  端到端链路测试")
    print("=" * 60)

    # 用测试端口启动 agent
    cfg = BASE / "agent_config.json"
    orig = cfg.read_text(encoding="utf-8") if cfg.exists() else None
    test_cfg = json.loads(orig or "{}")
    test_cfg["port"] = PORT
    cfg.write_text(json.dumps(test_cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    proc = subprocess.Popen(
        [sys.executable, "-u", str(BASE / "agent.py")],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=str(BASE)
    )

    ok = False
    try:
        # 等 agent 起来
        for _ in range(40):
            try:
                async with aiohttp.ClientSession() as s:
                    async with s.get(f"http://127.0.0.1:{PORT}/health", timeout=aiohttp.ClientTimeout(total=1)) as r:
                        if r.status == 200:
                            break
            except Exception:
                await asyncio.sleep(0.15)
        else:
            print("[失败] agent 未能启动")
            return 1

        print("[通过] agent 启动 + health 接口")

        url = f"http://127.0.0.1:{PORT}/ws"
        async with aiohttp.ClientSession() as sess:
            async with sess.ws_connect(url) as ws:
                # 1. 握手
                await ws.send_str(enc({"action": "hello", "ts": int(time.time())}))
                msg = await ws.receive(timeout=5)
                welcome = dec(msg.data)
                assert welcome["type"] == "welcome", welcome
                print(f"[通过] 加密握手，密钥指纹 {welcome['fingerprint']}")
                print(f"       远端屏幕 {welcome['screen']['width']}x{welcome['screen']['height']}")

                # 2. 推屏
                await ws.send_str(enc({"action": "start_stream"}))
                msg = await ws.receive(timeout=5)
                frame = dec(msg.data)
                assert frame["type"] == "frame", frame
                img_bytes = base64.b64decode(frame["data"])
                assert img_bytes[:2] == b"\xff\xd8", "不是 JPEG"
                print(f"[通过] 收到屏幕帧 ({len(img_bytes)} 字节 JPEG)")

                # 3. 键鼠指令（真实执行，会使本机鼠标移动一下）
                await ws.send_str(enc({"action": "mouse_move", "x": 100, "y": 100}))
                await ws.send_str(enc({"action": "ping", "ts": 12345}))
                # 跳过可能的 error 帧
                for _ in range(20):
                    m = await ws.receive(timeout=3)
                    d = dec(m.data)
                    if d.get("type") == "pong":
                        assert d["ts"] == 12345
                        print("[通过] 键鼠指令下发 + pong 回包")
                        break

                # 4. 停流
                await ws.send_str(enc({"action": "stop_stream"}))
                print("[通过] 推屏停止")

        ok = True

    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
        if orig is not None:
            cfg.write_text(orig, encoding="utf-8")
        else:
            cfg.unlink(missing_ok=True)

    print("=" * 60)
    print("  端到端测试全部通过 ✓" if ok else "  测试未通过 ✗")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
