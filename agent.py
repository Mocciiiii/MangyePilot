#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MangyePilot - 被控端 Agent (Windows)
运行在被控端 Windows 电脑上。

安全设计:
  - 预共享密钥 (PSK)，32 字节，只在你的两台设备上保存
  - AES-256-GCM 端到端加密，每条消息独立随机 nonce
  - 握手带时间戳，防重放（30 秒窗口）
  - 无任何第三方服务、无账号、无云端

依赖: pip install -r requirements.txt
启动: python agent.py
"""

import asyncio
import base64
import io
import json
import os
import secrets
import sys
import threading
import time
from pathlib import Path

try:
    from aiohttp import web, WSMsgType
    import mss
    import pyautogui
    from PIL import Image, ImageDraw
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
except ImportError as e:
    print(f"[错误] 缺少依赖: {e}")
    print("请先运行: pip install -r requirements.txt")
    sys.exit(1)

# pyautogui 默认每次调用后 PAUSE=0.1s。这条指令是同步的，如果直接跑在
# aiohttp 事件循环里，连续键鼠操作会把推屏 send() 和心跳全部堵住 → 画面卡死。
# 全局关掉；指令本身已改到线程池串行执行，事件循环不再被阻塞。
pyautogui.PAUSE = 0


def local_ips() -> list:
    """列出本机真正可能用于局域网连接的 IPv4 地址。

    socket.getaddrinfo(hostname) 在 Windows 上往往只返回虚拟网卡
    （VMware/VirtualBox），会漏掉真实 WLAN/以太网地址，导致控制台显示的
    "本机地址"是错的。这里改用 ipconfig 枚举所有网卡，并排除虚拟/自动地址。
    """
    import socket
    import subprocess
    import re

    results = []
    # 1) 从 ipconfig 拿全部网卡的 IPv4（最全，能拿到 getaddrinfo 漏掉的网卡）
    try:
        out = subprocess.run(
            ["ipconfig"], capture_output=True, text=True,
            encoding="gbk", errors="ignore", timeout=5,
        ).stdout
        for ip in re.findall(r"IPv4[^:]*?[.:\s]*(\d+\.\d+\.\d+\.\d+)", out):
            results.append(ip)
    except Exception:
        pass
    # 2) getaddrinfo 作为补充（某些环境 ipconfig 不可用）
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None):
            if info[0] == socket.AF_INET:
                results.append(info[4][0])
    except Exception:
        pass
    # 3) UDP 伪连接拿主出口 IP（最准，兜底保证真实网卡一定在内）
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.3)
        try:
            s.connect(("10.255.255.255", 1))
            results.append(s.getsockname()[0])
        finally:
            s.close()
    except Exception:
        pass

    def usable(ip: str) -> bool:
        if ip.startswith("127.") or ip.startswith("169.254."):
            return False  # 回环 / APIPA 自动地址
        if ip.startswith(("10.", "172.", "192.168.")):
            return True
        return False  # 只保留私有网段，排除公网/VPN 等不适合直连的地址

    seen, ips = set(), []
    for ip in results:
        if ip not in seen and usable(ip):
            seen.add(ip)
            ips.append(ip)
    # 主出口 IP 排前面，方便第一个就是能用的地址
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.3)
        try:
            s.connect(("10.255.255.255", 1))
            primary = s.getsockname()[0]
            if primary in ips:
                ips.remove(primary)
                ips.insert(0, primary)
        finally:
            s.close()
    except Exception:
        pass
    return ips

# DXGI 抓屏（可选）：GPU 直接读帧缓冲，~1ms/帧，支持 60fps+
# 失败时自动回退到 mss（GDI，~37ms/帧，上限约 27fps）
try:
    import dxcam
    HAS_DXGI = True
except Exception:
    dxcam = None
    HAS_DXGI = False

# OpenCV JPEG 编码：比 PIL 快 3-4 倍（3ms vs 13ms/帧），60fps 关键
try:
    import cv2
    import numpy as np
    HAS_CV2 = True
except Exception:
    cv2 = None
    np = None
    HAS_CV2 = False

# pyautogui 配置
pyautogui.FAILSAFE = False   # 关闭"移到角落中断"的安全开关
pyautogui.PAUSE = 0          # 去掉每条指令间的默认延迟

def _app_dir() -> Path:
    """打包成 exe 后用 exe 所在目录存密钥/配置；源码运行用脚本目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _resource_dir() -> Path:
    """读取内置资源（controller.html）的目录。"""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return Path(__file__).resolve().parent


BASE_DIR = _app_dir()
RES_DIR = _resource_dir()
KEY_FILE = BASE_DIR / "secret.key"
CONFIG_FILE = BASE_DIR / "agent_config.json"

HANDSHAKE_WINDOW = 30        # 握手时间戳有效期（秒）


# ---------------------------------------------------------------- 密钥管理

def load_or_create_key() -> bytes:
    """首次运行生成 32 字节随机密钥，之后从文件读取。"""
    if KEY_FILE.exists():
        raw = KEY_FILE.read_bytes().strip()
        key = bytes.fromhex(raw.decode("ascii"))
        if len(key) != 32:
            raise ValueError("secret.key 内容损坏：应为 64 位十六进制字符")
        return key

    key = secrets.token_bytes(32)
    KEY_FILE.write_text(key.hex(), encoding="ascii")
    print("[初始化] 已生成新密钥，保存在 secret.key")
    return key


def load_config() -> dict:
    default = {
        "port": 8765,
        "host": "0.0.0.0",
        "jpeg_quality": 72,
        "max_fps": 120,          # 硬上限，控制端可在此范围内实时调节
        "fps": 60,              # 当前目标帧率（控制端滑块可调）
        "scale": 1.0,
        "capture": "auto",      # auto / dxgi / mss
        "skip_static": True,    # 画面无变化时跳过发送（省 CPU/带宽）
        # AI 远程控制（v1.1.1-beta）：默认全部关闭，由用户显式开启
        "ai": {
            "enabled": False,
            "provider": "none",      # none / local / cloud
            "confirm_required": True,
            "local": {
                "endpoint": "http://127.0.0.1:11434",
                "model": "qwen2.5-vl",
            },
            "cloud": {
                "endpoint": "https://api.openai.com",
                "model": "gpt-4o-mini",
                "api_key": "",
            },
        },
    }
    if CONFIG_FILE.exists():
        try:
            old = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            old = {}
        # 迁移旧版配置：旧 max_fps 上限是 20/30，现在 DXGI 支持 120
        if "max_fps" in old and float(old["max_fps"]) <= 30:
            old["max_fps"] = 120
            old.setdefault("fps", 60)
            old.setdefault("capture", "auto")
            old.setdefault("skip_static", True)
        if "fps" not in old:
            old["fps"] = min(float(old.get("max_fps", 60)), 60)
        # AI 配置深合并：旧配置里残缺的 ai 段不能把默认结构整个覆盖掉
        old_ai = old.pop("ai", None)
        default.update(old)
        if isinstance(old_ai, dict):
            for section in ("local", "cloud"):
                if isinstance(old_ai.get(section), dict):
                    default["ai"][section].update(old_ai[section])
            for k in ("enabled", "provider", "confirm_required"):
                if k in old_ai:
                    default["ai"][k] = old_ai[k]
        CONFIG_FILE.write_text(
            json.dumps(default, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    else:
        CONFIG_FILE.write_text(
            json.dumps(default, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return default


CONFIG = load_config()
KEY = load_or_create_key()
AES = AESGCM(KEY)
KEY_FINGERPRINT = secrets.token_hex(0)  # 占位，下面用 sha256 覆盖
import hashlib
KEY_FINGERPRINT = hashlib.sha256(KEY).hexdigest()[:16].upper()


# ---------------------------------------------------------------- 加解密

def encrypt_obj(obj: dict) -> str:
    """把 dict 加密成 base64(nonce + ciphertext + tag)。"""
    nonce = secrets.token_bytes(12)
    plaintext = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    ct = AES.encrypt(nonce, plaintext, None)
    return base64.b64encode(nonce + ct).decode("ascii")


def decrypt_obj(payload: str) -> dict:
    """解密 base64(nonce + ciphertext + tag) 为 dict。"""
    raw = base64.b64decode(payload, validate=True)
    if len(raw) < 28:
        raise ValueError("消息太短")
    nonce, ct = raw[:12], raw[12:]
    plaintext = AES.decrypt(nonce, ct, None)
    return json.loads(plaintext.decode("utf-8"))


# ---------------------------------------------------------------- 光标捕获（Windows）

_CURSOR_API = None

def _init_cursor_api():
    """尝试加载 Windows GDI 光标抓取接口；失败则用 pyautogui 画箭头。"""
    global _CURSOR_API
    if _CURSOR_API is not None:
        return _CURSOR_API
    if sys.platform != "win32":
        _CURSOR_API = False
        return False
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32

        class CURSORINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("flags", wintypes.DWORD),
                ("hCursor", wintypes.HICON),
                ("ptScreenPos", wintypes.POINT),
            ]

        class ICONINFO(ctypes.Structure):
            _fields_ = [
                ("fIcon", wintypes.BOOL),
                ("xHotspot", wintypes.DWORD),
                ("yHotspot", wintypes.DWORD),
                ("hbmMask", wintypes.HBITMAP),
                ("hbmColor", wintypes.HBITMAP),
            ]

        _CURSOR_API = (ctypes, wintypes, user32, gdi32, CURSORINFO, ICONINFO)
    except Exception:
        _CURSOR_API = False
    return _CURSOR_API


def _draw_cursor_pil(img: Image.Image, x: int, y: int):
    """回退方案：用 PIL 画一个白色箭头光标。"""
    d = ImageDraw.Draw(img)
    pts = [(x, y), (x, y + 17), (x + 4, y + 13), (x + 7, y + 20),
           (x + 10, y + 19), (x + 7, y + 12), (x + 13, y + 11)]
    d.polygon(pts, fill="white", outline="black")
    return img


def draw_cursor(img: Image.Image, scale: float) -> Image.Image:
    """把当前鼠标光标画到截图上，使控制端能看到远端光标位置。"""
    api = _init_cursor_api()
    try:
        if api:
            ctypes, wintypes, user32, gdi32, CURSORINFO, ICONINFO = api
            ci = CURSORINFO()
            ci.cbSize = ctypes.sizeof(CURSORINFO)
            if not user32.GetCursorInfo(ctypes.byref(ci)):
                return _draw_cursor_pil(img, *pyautogui.position())
            if not ci.flags & 0x0001 or not ci.hCursor:  # CURSOR_SHOWING
                return img

            x = int(ci.ptScreenPos.x * scale)
            y = int(ci.ptScreenPos.y * scale)

            ii = ICONINFO()
            if not user32.GetIconInfo(ci.hCursor, ctypes.byref(ii)):
                return _draw_cursor_pil(img, x, y)

            try:
                # 用 color 位图（若有）否则用 mask 生成光标图像
                bmp = ii.hbmColor or ii.hbmMask
                class BITMAP(ctypes.Structure):
                    _fields_ = [
                        ("bmType", ctypes.c_long), ("bmWidth", ctypes.c_long),
                        ("bmHeight", ctypes.c_long), ("bmWidthBytes", ctypes.c_long),
                        ("bmPlanes", wintypes.WORD), ("bmBitsPixel", wintypes.WORD),
                        ("bmBits", ctypes.c_void_p),
                    ]
                bm = BITMAP()
                gdi32.GetObjectW(bmp, ctypes.sizeof(BITMAP), ctypes.byref(bm))
                w, h = bm.bmWidth, bm.bmHeight
                if w <= 0 or h > 128:
                    return _draw_cursor_pil(img, x, y)

                hdc = user32.GetDC(0)
                memdc = gdi32.CreateCompatibleDC(hdc)
                try:
                    gdi32.SelectObject(memdc, bmp)
                    stride = ((w * 32 + 31) // 32) * 4
                    buf = ctypes.create_string_buffer(stride * h)
                    gdi32.GetDIBits(memdc, bmp, 0, h, buf, None, 0x00000018)  # DIB_RGB_COLORS
                    raw = buf.raw[:stride * h]

                    if ii.hbmColor:
                        rgba = bytearray(w * h * 4)
                        for row in range(h):
                            src = raw[row * stride:(row + 1) * stride]
                            dst = (h - 1 - row) * w * 4  # DIB 自下而上
                            for col in range(w):
                                b, g, r, a = src[col*4:col*4+4]
                                rgba[dst+col*4:dst+col*4+4] = bytes((r, g, b, a))
                        cur = Image.frombytes("RGBA", (w, h), bytes(rgba))
                    else:
                        # 只有 mask：黑白光标
                        cur = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                        cd = ImageDraw.Draw(cur)
                        for row in range(h):
                            src = raw[row * stride:(row + 1) * stride]
                            for col in range(w):
                                bit = src[col // 8] >> (7 - col % 8) & 1
                                if bit:
                                    cd.point((col, h - 1 - row), fill=(255, 255, 255, 255))
                    img.paste(cur, (x - int(ii.xHotspot * scale), y - int(ii.yHotspot * scale)), cur)
                finally:
                    gdi32.DeleteDC(memdc)
                    user32.ReleaseDC(0, hdc)
            finally:
                gdi32.DeleteObject(ii.hbmMask)
                if ii.hbmColor:
                    gdi32.DeleteObject(ii.hbmColor)
            return img
        else:
            x, y = pyautogui.position()
            return _draw_cursor_pil(img, int(x * scale), int(y * scale))
    except Exception:
        try:
            x, y = pyautogui.position()
            return _draw_cursor_pil(img, int(x * scale), int(y * scale))
        except Exception:
            return img


# ---------------------------------------------------------------- 屏幕捕获

class CaptureManager:
    """
    统一捕获层：优先 DXGI（GPU 直取，~1ms/帧），失败回退 mss（GDI，~37ms/帧）。
    支持静态帧检测：画面无变化时返回 None，跳过编码与传输。
    """

    def __init__(self, prefer: str = "auto"):
        self.backend = "mss"
        self.cam = None
        self._mss = None
        self._last_frame = None

        if prefer in ("auto", "dxgi") and HAS_DXGI and sys.platform == "win32":
            try:
                cam = dxcam.create(output_color="RGB")
                if cam is not None:
                    self.cam = cam
                    self.backend = "dxgi"
                    print(f"[捕获] DXGI 桌面复制已启用（GPU 加速，支持 60fps+）")
            except Exception as e:
                print(f"[捕获] DXGI 初始化失败，回退 mss: {e}")

        if self.backend == "mss":
            self._mss = mss.mss()
            print(f"[捕获] 使用 mss/GDI（上限约 27fps；安装 dxcam 可大幅提升）")

        # 取屏幕尺寸
        if self.backend == "dxgi":
            try:
                f = self.cam.grab(new_frame_only=False)
                if f is not None:
                    self.screen_size = {"width": int(f.shape[1]), "height": int(f.shape[0])}
                else:
                    self.screen_size = {"width": 1920, "height": 1080}
            except Exception:
                self.screen_size = {"width": 1920, "height": 1080}
        else:
            m = self._mss.monitors[1]
            self.screen_size = {"width": m["width"], "height": m["height"]}

    def get_frame_image(self, skip_static: bool = False):
        """
        返回 PIL.Image，或 None（静态帧跳过）。
        调用方负责画光标、编码、发送。线程池中调用。
        """
        if self.backend == "dxgi":
            frame = self.cam.grab(new_frame_only=False)
            if frame is None:
                return None
            img = Image.fromarray(frame)
        else:
            shot = self._mss.grab(self._mss.monitors[1])
            img = Image.frombytes("RGB", shot.size, shot.rgb)

        if skip_static and self._last_frame is not None:
            # 极轻量静态判断：只采样 16 个像素点，开销 <0.1ms
            sample = self._sample_pixels(img)
            if sample == self._last_frame:
                return None
            self._last_frame = sample
        elif skip_static:
            self._last_frame = self._sample_pixels(img)

        return img

    @staticmethod
    def _sample_pixels(img) -> bytes:
        """采样 64 个点做静态检测（比缩略图快 100 倍）。"""
        w, h = img.width, img.height
        px = img.load()
        out = bytearray()
        for i in range(8):
            for j in range(8):
                r, g, b = px[(w - 1) * i // 7, (h - 1) * j // 7]
                out.extend((r, g, b))
        return bytes(out)

    @staticmethod
    def _sample_pixels_np(frame) -> bytes:
        """numpy 版静态检测采样。"""
        h, w = frame.shape[:2]
        out = bytearray()
        for i in range(8):
            for j in range(8):
                y, x = (h - 1) * j // 7, (w - 1) * i // 7
                r, g, b = frame[y, x]
                out.extend((int(r), int(g), int(b)))
        return bytes(out)

    def stop(self):
        if self.cam is not None:
            try:
                self.cam.stop()
            except Exception:
                pass


_CAPTURE = None

def get_capture() -> CaptureManager:
    global _CAPTURE
    if _CAPTURE is None:
        _CAPTURE = CaptureManager(CONFIG.get("capture", "auto"))
    return _CAPTURE


def reset_capture() -> CaptureManager:
    """重建捕获后端。DXGI 桌面复制在全屏切换/分辨率变化后可能失效，
    连续抓帧异常时调用本函数重建，避免画面永久冻结。"""
    global _CAPTURE
    old = _CAPTURE
    _CAPTURE = None
    if old is not None:
        try:
            old.stop()
        except Exception:
            pass
    return get_capture()


def _cursor_pos() -> tuple:
    """获取光标屏幕坐标和热点偏移。返回 (x, y, hotspot_x, hotspot_y) 或 None。"""
    api = _init_cursor_api()
    if not api:
        try:
            x, y = pyautogui.position()
            return (x, y, 0, 0)
        except Exception:
            return None
    try:
        ctypes, wintypes, user32, gdi32, CURSORINFO, ICONINFO = api
        ci = CURSORINFO()
        ci.cbSize = ctypes.sizeof(CURSORINFO)
        if not user32.GetCursorInfo(ctypes.byref(ci)):
            return None
        if not ci.flags & 0x0001 or not ci.hCursor:
            return None
        x, y = ci.ptScreenPos.x, ci.ptScreenPos.y
        ii = ICONINFO()
        if user32.GetIconInfo(ci.hCursor, ctypes.byref(ii)):
            hx, hy = int(ii.xHotspot), int(ii.yHotspot)
            try:
                gdi32.DeleteObject(ii.hbmMask)
                if ii.hbmColor:
                    gdi32.DeleteObject(ii.hbmColor)
            except Exception:
                pass
            return (x, y, hx, hy)
        return (x, y, 0, 0)
    except Exception:
        return None


def _draw_cursor_cv(arr, scale: float):
    """在 numpy(BGR) 帧上画光标箭头。cv2 画线比 PIL 快，且无格式转换。"""
    try:
        info = _cursor_pos()
        if not info:
            return
        x, y, hx, hy = info
        x, y = int(x * scale), int(y * scale)
        h, w = arr.shape[:2]
        if not (0 <= x < w and 0 <= y < h):
            return
        # 箭头轮廓（相对热点），白填充 + 黑描边
        pts = np.array([
            (x, y), (x, y + 20), (x + 5, y + 15), (x + 9, y + 23),
            (x + 13, y + 21), (x + 9, y + 13), (x + 16, y + 12),
        ], dtype=np.int32)
        cv2.fillPoly(arr, [pts], (255, 255, 255), lineType=cv2.LINE_AA)
        cv2.polylines(arr, [pts], True, (0, 0, 0), 1, lineType=cv2.LINE_AA)
    except Exception:
        pass


def grab_frame(quality: int, scale: float, skip_static: bool = False):
    """
    捕获 -> 画光标 -> JPEG -> base64。返回 base64 字符串，或 None（静态帧）。
    快速路径：DXGI(numpy) -> cv2 画光标 -> cv2 编码，全程零格式转换。
    """
    cap = get_capture()

    # ---- 快速路径：DXGI + OpenCV，全程 numpy
    if cap.backend == "dxgi" and HAS_CV2:
        frame = cap.cam.grab(new_frame_only=False)
        if frame is None:
            return None
        if skip_static:
            sample = cap._sample_pixels_np(frame)
            if cap._last_frame is not None and sample == cap._last_frame:
                return None
            cap._last_frame = sample
        # frame 是 RGB，cv2.imencode 需要 BGR
        arr = frame[:, :, ::-1]
        if scale != 1.0:
            arr = cv2.resize(arr, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        # 光标由控制端画本地虚拟光标（零延迟）；服务端默认不画，避免双光标+每帧GDI开销
        if CONFIG.get("draw_cursor", False):
            _draw_cursor_cv(arr, scale)
        ok, buf = cv2.imencode(".jpg", arr, [cv2.IMWRITE_JPEG_QUALITY, int(quality)])
        if ok:
            return base64.b64encode(buf.tobytes()).decode("ascii")

    # ---- 回退路径：PIL
    img = cap.get_frame_image(skip_static=skip_static)
    if img is None:
        return None
    if scale != 1.0:
        w = int(img.width * scale)
        h = int(img.height * scale)
        img = img.resize((w, h), Image.LANCZOS)
    if CONFIG.get("draw_cursor", False):
        img = draw_cursor(img, scale)
    if HAS_CV2:
        ok, buf = cv2.imencode(".jpg", np.asarray(img)[:, :, ::-1],
                               [cv2.IMWRITE_JPEG_QUALITY, int(quality)])
        if ok:
            return base64.b64encode(buf.tobytes()).decode("ascii")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=False)
    return base64.b64encode(buf.getvalue()).decode("ascii")


# ---------------------------------------------------------------- 指令执行

def execute_command(cmd: dict) -> None:
    """执行控制端发来的键鼠指令。命令白名单，不做任何越权操作。"""
    action = cmd.get("action")

    if action == "mouse_move":
        pyautogui.moveTo(int(cmd["x"]), int(cmd["y"]), duration=0)

    elif action == "mouse_down":
        pyautogui.mouseDown(button=cmd.get("button", "left"))

    elif action == "mouse_up":
        pyautogui.mouseUp(button=cmd.get("button", "left"))

    elif action == "click":
        pyautogui.click(
            x=int(cmd.get("x", pyautogui.position().x)),
            y=int(cmd.get("y", pyautogui.position().y)),
            button=cmd.get("button", "left"),
            clicks=int(cmd.get("clicks", 1)),
            interval=0.08,
        )

    elif action == "scroll":
        # delta > 0 向上，< 0 向下
        clicks = int(cmd.get("delta", 0))
        if clicks:
            # 带坐标时先定位指针再滚动，一条指令原子完成：
            # Windows 滚轮作用于"指针所在窗口"，分两条消息会因乱序/丢失导致滚动失效或变慢。
            x, y = cmd.get("x"), cmd.get("y")
            if x is not None and y is not None:
                pyautogui.moveTo(int(x), int(y), duration=0)
            # 默认 PAUSE=0.1s/格，快速滚动会阻塞；临时关掉再恢复
            old_pause = pyautogui.PAUSE
            pyautogui.PAUSE = 0
            try:
                pyautogui.scroll(clicks)
            finally:
                pyautogui.PAUSE = old_pause

    elif action == "key_press":
        pyautogui.press(cmd["key"])

    elif action == "key_combo":
        # 组合键，如 ["ctrl", "shift", "esc"]
        pyautogui.hotkey(*cmd["keys"])

    elif action == "type_text":
        pyautogui.write(cmd["text"], interval=0.02)

    else:
        raise ValueError(f"未知指令: {action}")


# 键鼠指令专用单线程池：pyautogui 非线程安全，且指令必须严格有序
# （mouse_down 必须先于 mouse_up、拖动不能乱序）——单 worker 保证 FIFO，
# 同时把同步的 pyautogui 调用挪出事件循环，推屏 send()/心跳不再被卡住。
from concurrent.futures import ThreadPoolExecutor
_cmd_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cmd")


# ---------------------------------------------------------------- WebSocket

async def ws_handler(request: web.Request) -> web.WebSocketResponse:
    ws = web.WebSocketResponse(heartbeat=25)
    await ws.prepare(request)

    ip = request.remote
    print(f"[连接] {ip} 已接入")

    authenticated = False
    seen_timestamps = set()   # 防重放：记录已用过的握手时间戳
    stream_task = None
    target_fps = float(CONFIG.get("fps", CONFIG.get("max_fps", 60)))

    async def send(obj: dict):
        """所有发往控制端的消息都加密。"""
        await ws.send_str(encrypt_obj(obj))

    # ---- 捕获线程：独立线程全力抓帧，绝不阻塞事件循环 ----
    # 帧缓冲只保留最新一帧（远程桌面场景旧帧无意义），避免积压导致延迟累积。
    frame_box = {"data": None, "seq": 0, "last_ok": time.monotonic()}
    frame_lock = threading.Lock()
    capture_stop = threading.Event()
    quality = int(CONFIG["jpeg_quality"])
    scale = float(CONFIG["scale"])
    skip_static = bool(CONFIG.get("skip_static", False))

    consecutive_errors = 0

    def capture_loop():
        nonlocal consecutive_errors
        while not capture_stop.is_set():
            try:
                q = int(CONFIG["jpeg_quality"])
                data = grab_frame(q, scale, skip_static)
                consecutive_errors = 0
                # 心跳：只要 grab_frame 正常返回（哪怕是静态帧被过滤为 None），
                # 就说明捕获线程健康、后端没卡死。这不会被"画面静止"误判。
                with frame_lock:
                    frame_box["last_ok"] = time.monotonic()
                if data is not None:
                    with frame_lock:
                        frame_box["data"] = data
                        frame_box["seq"] += 1
                else:
                    capture_stop.wait(0.01)
            except Exception as e:
                consecutive_errors += 1
                print(f"[捕获] 异常({consecutive_errors}): {e}")
                # 连续失败 → DXGI 后端可能已失效，重建一次（mss/dxcam 重新初始化）
                if consecutive_errors >= 5:
                    print("[捕获] 连续失败，重建捕获后端…")
                    try:
                        reset_capture()
                    except Exception as e2:
                        print(f"[捕获] 重建失败: {e2}")
                    consecutive_errors = 0
                capture_stop.wait(0.05)

    capture_thread = None

    async def stream_frames():
        """按动态帧率发送。捕获在独立线程，事件循环只做发送，指令/心跳不再排队。"""
        nonlocal target_fps, capture_thread
        capture_stop.clear()
        capture_thread = threading.Thread(target=capture_loop, daemon=True, name="capture")
        capture_thread.start()
        frames = 0
        last_report = time.monotonic()
        last_seq = 0
        try:
            next_t = time.monotonic()
            while not capture_stop.is_set():
                interval = 1.0 / max(1.0, min(target_fps, float(CONFIG.get("max_fps", 120))))
                next_t += interval
                # 用绝对时钟对齐，避免累积分秒漂移；await 让出事件循环给指令/心跳
                now = time.monotonic()
                delay = next_t - now
                if delay > 0:
                    await asyncio.sleep(delay)
                elif delay < -0.5:
                    next_t = now   # 落后太多，重新对齐

                with frame_lock:
                    data = frame_box["data"]
                    seq = frame_box["seq"]
                    last_ok = frame_box["last_ok"]

                # 看门狗：捕获线程意外退出，或超过 10s 没有任何 grab 心跳
                # （dxcam.grab 卡死/后端失效的典型症状），自动重启线程并重建后端。
                # last_ok 由捕获线程每次成功循环时更新，静止画面不会被误判。
                if (not capture_thread.is_alive()) or (now - last_ok > 10.0):
                    print("[推屏] 捕获停滞，自动重启捕获线程…")
                    try:
                        reset_capture()
                    except Exception as e:
                        print(f"[推屏] 重建捕获后端失败: {e}")
                    capture_thread = threading.Thread(target=capture_loop, daemon=True, name="capture")
                    capture_thread.start()
                    last_ok = now
                    with frame_lock:
                        frame_box["last_ok"] = now

                if data is None:
                    continue
                if seq == last_seq:   # 没有新帧就不重复发
                    continue
                last_seq = seq

                await send({"type": "frame", "data": data})
                frames += 1

                now = time.monotonic()
                if now - last_report >= 1.0:
                    actual = frames / (now - last_report)
                    await send({"type": "stats", "fps": round(actual, 1), "target": target_fps})
                    frames = 0
                    last_report = now
        except asyncio.CancelledError:
            pass
        except Exception as e:
            print(f"[推屏] 异常: {e}")
        finally:
            capture_stop.set()
            capture_thread.join(timeout=2)

    try:
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue

            # ---- 解密（失败即断开，防止探测）
            try:
                cmd = decrypt_obj(msg.data)
            except Exception:
                print(f"[安全] {ip} 发送了无法解密的数据，断开")
                await ws.close(code=4001, message=b"decrypt failed")
                break

            # ---- 握手认证
            if not authenticated:
                if cmd.get("action") != "hello":
                    await ws.close(code=4002, message=b"auth required")
                    break

                ts = int(cmd.get("ts", 0))
                now = int(time.time())
                if abs(now - ts) > HANDSHAKE_WINDOW or ts in seen_timestamps:
                    print(f"[安全] {ip} 握手时间戳无效（重放或过期）")
                    await ws.close(code=4003, message=b"bad timestamp")
                    break

                seen_timestamps.add(ts)
                authenticated = True
                capture = get_capture()
                screen = capture.screen_size

                await send({
                    "type": "welcome",
                    "fingerprint": KEY_FINGERPRINT,
                    "screen": screen,
                    "max_fps": CONFIG.get("max_fps", 120),
                    "fps": target_fps,
                    "backend": capture.backend,
                })
                print(f"[认证] {ip} 握手成功（捕获后端: {capture.backend}）")
                continue

            # ---- 已认证：处理指令
            action = cmd.get("action")

            if action == "start_stream":
                if stream_task is None or stream_task.done():
                    stream_task = asyncio.create_task(stream_frames())
                    print(f"[推屏] 开始 -> {ip}")

            elif action == "stop_stream":
                if stream_task:
                    stream_task.cancel()
                    stream_task = None
                    print(f"[推屏] 停止 -> {ip}")

            elif action == "set_fps":
                # 实时调整推屏帧率，范围 1 ~ max_fps
                new_fps = max(1.0, min(float(cmd.get("fps", target_fps)),
                                       float(CONFIG.get("max_fps", 120))))
                target_fps = new_fps
                await send({"type": "fps_changed", "fps": target_fps})
                print(f"[帧率] {ip} 设为 {target_fps:.0f} fps")

            elif action == "set_quality":
                # 实时调整 JPEG 质量（1-100）
                CONFIG["jpeg_quality"] = max(1, min(100, int(cmd.get("quality", 72))))
                await send({"type": "quality_changed", "quality": CONFIG["jpeg_quality"]})

            elif action == "ping":
                await send({"type": "pong", "ts": cmd.get("ts")})

            else:
                # 同步 pyautogui 丢到单线程池执行，事件循环继续推屏/心跳，
                # 避免连续操作时把画面堵死。wait_for 防止某条指令卡死拖垮连接。
                try:
                    await asyncio.wait_for(
                        asyncio.get_running_loop().run_in_executor(_cmd_executor, execute_command, cmd),
                        timeout=10.0,
                    )
                except asyncio.TimeoutError:
                    print(f"[指令] 执行超时，已跳过: {action}")
                except Exception as e:
                    await send({"type": "error", "message": str(e)})

    finally:
        if stream_task:
            stream_task.cancel()
        print(f"[断开] {ip}")
        await ws.close()

    return ws


# ---------------------------------------------------------------- HTTP 路由

async def index(request: web.Request) -> web.FileResponse:
    return web.FileResponse(RES_DIR / "controller.html")


async def health(request: web.Request) -> web.Response:
    cap = get_capture()
    return web.json_response({
        "status": "ok",
        "fingerprint": KEY_FINGERPRINT,
        "service": "mangyepilot",
        "capture": cap.backend,
        "dxgi_available": HAS_DXGI,
        "fps": CONFIG.get("fps", CONFIG.get("max_fps", 60)),
        "max_fps": CONFIG.get("max_fps", 120),
    })


def build_app() -> web.Application:
    app = web.Application()
    app.router.add_get("/", index)
    app.router.add_get("/health", health)
    app.router.add_get("/ws", ws_handler)
    return app


# ---------------------------------------------------------------- 入口

def print_banner():
    ips = local_ips()

    print()
    print("=" * 60)
    print("  MangyePilot · 被控端已就绪")
    print("=" * 60)
    cap = get_capture()
    print(f"  密钥指纹 : {KEY_FINGERPRINT}")
    print(f"  监听端口 : {CONFIG['port']}")
    print(f"  捕获后端 : {cap.backend.upper()}" + ("  (GPU 加速)" if cap.backend == "dxgi" else "  (软件)"))
    print(f"  帧率范围 : 1 ~ {CONFIG.get('max_fps', 120)} fps（默认 {CONFIG.get('fps', 60)}）")
    print("  访问地址 :")
    for ip in ips:
        print(f"    http://{ip}:{CONFIG['port']}")
    print(f"    http://localhost:{CONFIG['port']}")
    print("=" * 60)
    print("  把 secret.key 复制到控制端设备即可连接")
    print("=" * 60)
    print()


if __name__ == "__main__":
    print_banner()
    web.run_app(
        build_app(),
        host=CONFIG["host"],
        port=int(CONFIG["port"]),
        print=None,
    )
