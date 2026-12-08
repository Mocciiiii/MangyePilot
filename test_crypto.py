#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
加密互通测试：验证 Python 端与浏览器 JS 端的 AES-256-GCM 完全一致。
用法: python test_crypto.py
"""
import base64
import json
import subprocess
import sys
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

BASE = Path(__file__).resolve().parent

# 固定测试密钥（仅测试用）
KEY = bytes.fromhex("00112233445566778899aabbccddeeff00112233445566778899aabbccddeeff")


def py_encrypt(plaintext: bytes) -> str:
    nonce = bytes.fromhex("0102030405060708090a0b0c")
    ct = AESGCM(KEY).encrypt(nonce, plaintext, None)
    return base64.b64encode(nonce + ct).decode()


def py_decrypt(payload: str) -> bytes:
    raw = base64.b64decode(payload)
    return AESGCM(KEY).decrypt(raw[:12], raw[12:], None)


JS_BRIDGE = r"""
const fs = require('fs');
const vm = require('vm');
const html = fs.readFileSync(process.argv[2], 'utf8');
// 抽出 controller.html 里从 SBOX 定义到 decryptObj 结束的加密代码
const start = html.indexOf('const SBOX');
const end = html.indexOf('// ---------- WebSocket ----------');
if (start < 0 || end < 0) throw new Error('无法定位加密代码段');
const code = html.slice(start, end);
const ctx = {
  crypto: require('crypto').webcrypto,
  console,
  atob: s => Buffer.from(s, 'base64').toString('binary'),
  btoa: s => Buffer.from(s, 'binary').toString('base64'),
  TextDecoder, TextEncoder
};
vm.createContext(ctx);
vm.runInContext(code, ctx);
ctx.keyBytes = ctx.hexToBytes(process.argv[5]);

(async () => {
const mode = process.argv[3];
if (mode === 'decrypt') {
  const plain = await ctx.decryptObj(process.argv[4]);
  process.stdout.write(JSON.stringify(plain));
} else if (mode === 'encrypt') {
  // 用固定 nonce 覆盖以便 Python 验证
  const data = new TextEncoder().encode(process.argv[4]);
  const keyBytes = ctx.hexToBytes(process.argv[5]);
  ctx.keyBytes = keyBytes;
  const nonce = Uint8Array.from(Buffer.from('0102030405060708090a0b0c','hex'));
  const ct = ctx.gcmEncrypt(keyBytes, nonce, data);
  const out = new Uint8Array(12 + ct.length);
  out.set(nonce); out.set(ct, 12);
  process.stdout.write(Buffer.from(out).toString('base64'));
}
})();
"""


def js_run(mode: str, arg: str, key_hex: str = "") -> str:
    bridge = BASE / "_js_bridge.js"
    bridge.write_text(JS_BRIDGE, encoding="utf-8")
    cmd = ["node", str(bridge), str(BASE / "controller.html"), mode, arg, key_hex or KEY.hex()]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        raise RuntimeError(f"Node 执行失败: {r.stderr}")
    return r.stdout


def main():
    print("=" * 60)
    print("  AES-256-GCM 互通测试 (Python <-> 浏览器 JS)")
    print("=" * 60)

    # 测试 1: Python 加密 -> JS 解密
    msg1 = '{"action":"mouse_move","x":512,"y":384,"note":"中文测试"}'
    p1 = py_encrypt(msg1.encode("utf-8"))
    j1 = js_run("decrypt", p1)
    ok1 = json.loads(j1) == json.loads(msg1)
    print(f"[测试1] Python加密 -> JS解密 : {'通过' if ok1 else '失败'}")
    if not ok1:
        print(f"    期望: {msg1}")
        print(f"    得到: {j1}")

    # 测试 2: JS 加密 -> Python 解密
    msg2 = '{"action":"hello","ts":1700000000}'
    p2 = js_run("encrypt", msg2, KEY.hex())
    try:
        d2 = py_decrypt(p2).decode("utf-8")
        ok2 = d2 == msg2
    except Exception as e:
        ok2 = False
        d2 = f"解密异常: {e}"
    print(f"[测试2] JS加密 -> Python解密 : {'通过' if ok2 else '失败'}")
    if not ok2:
        print(f"    期望: {msg2}")
        print(f"    得到: {d2}")

    # 测试 3: 篡改检测（密文被改一个字节，JS 应拒绝）
    raw = bytearray(base64.b64decode(p1))
    raw[-1] ^= 0x01
    tampered = base64.b64encode(bytes(raw)).decode()
    try:
        js_run("decrypt", tampered)
        ok3 = False
    except RuntimeError:
        ok3 = True
    print(f"[测试3] 篡改密文被拒绝         : {'通过' if ok3 else '失败'}")

    # 清理
    (BASE / "_js_bridge.js").unlink(missing_ok=True)

    print("=" * 60)
    if ok1 and ok2 and ok3:
        print("  全部通过 —— 端到端加密可用 ✓")
        return 0
    print("  存在失败项，请检查加密实现 ✗")
    return 1


if __name__ == "__main__":
    sys.exit(main())
