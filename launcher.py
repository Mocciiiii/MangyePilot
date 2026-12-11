#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MangyePilot · 一体版启动器

双击运行后：
  1. 后台启动被控端服务（别人可以控制这台电脑）
  2. 弹出独立窗口的控制台（显示本机地址 / 密钥 / 一键复制）
  3. 控制台里可打开"控制端"，去控制另一台电脑

两台电脑装同一个 exe 即可：各自运行、互相连接。
"""

import asyncio
import json
import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

# 复用 agent 的全部逻辑
import agent
from aiohttp import web


# ------------------------------------------------------------------ 日志 / 提示
# 无控制台模式（console=False）下 print 不可见：全部写入日志文件，
# 严重错误用系统消息框提示，且绝不使用 input() 阻塞（无窗口时会卡死）。
_LOG_FILE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "运行日志.txt"
if getattr(sys, "frozen", False):
    # 打包后写 exe 同目录，不写只读的临时解压目录
    _LOG_FILE = Path(sys.executable).resolve().parent / "运行日志.txt"


def log(*args):
    line = " ".join(str(a) for a in args)
    print(line, flush=True)
    try:
        with open(_LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {line}\n")
    except Exception:
        pass


def alert(title: str, message: str):
    """系统消息框提示（无控制台时用户仍能看到错误）。"""
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, message, title, 0x40)  # MB_ICONINFO
    except Exception:
        pass



def local_ips() -> list:
    """复用 agent 的可靠地址枚举（getaddrinfo 在 Windows 会漏掉真实网卡）。"""
    return agent.local_ips()


def open_app_window(url: str):
    """用 Edge/Chrome 的 --app 模式打开独立窗口，返回浏览器进程以便监控窗口生命周期。"""
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome Beta\Application\chrome.exe",
    ]
    # 用独立用户目录，避免和已开的浏览器窗口合并、确保 --app 生效
    profile = Path(os.environ.get("TEMP", "/tmp")) / "mangyepilot-browser-profile"
    profile.mkdir(exist_ok=True)

    for exe in candidates:
        if os.path.exists(exe):
            try:
                proc = subprocess.Popen([
                    exe,
                    f"--app={url}",
                    f"--user-data-dir={profile}",
                    "--window-size=1180,820",
                    "--disable-features=TranslateUI",
                    "--no-first-run",
                ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return proc
            except Exception:
                pass
    # 回退：系统默认浏览器（拿不到进程，只能靠页面上的「退出程序」按钮）
    webbrowser.open(url)
    return None


def watch_app_window_blocking(proc):
    """降级路径：阻塞等待浏览器进程退出（原生窗口不可用时）。"""
    if proc is None:
        log("[提示] 无法监控浏览器窗口，请点击控制台页面上的「退出程序」按钮")
        # 拿不到进程句柄时永久阻塞，靠 /quit 结束进程
        threading.Event().wait()
        return
    while proc.poll() is None:
        time.sleep(0.8)
    log("[提示] 浏览器窗口已关闭，服务停止")


def run_server_thread(app, port: int, state: dict):
    """在独立线程的事件循环里跑 aiohttp 服务，把主线程让给 GUI。"""
    loop = asyncio.new_event_loop()
    state["loop"] = loop
    asyncio.set_event_loop(loop)
    try:
        runner = web.AppRunner(app)
        loop.run_until_complete(runner.setup())
        site = web.TCPSite(runner, host="0.0.0.0", port=port)
        loop.run_until_complete(site.start())
        state["ready"].set()
        log(f"[服务] 已监听 0.0.0.0:{port}")
        loop.run_forever()
    except Exception as e:
        state["error"] = str(e)
        log("[错误] 服务线程异常:", e)
        state["ready"].set()   # 唤醒等待方，让它去读 error
    finally:
        try:
            loop.run_until_complete(runner.cleanup())
        except Exception:
            pass
        loop.close()


def wait_service_ready(health_url: str, state: dict, timeout: float = 30.0):
    """轮询 /health，确认服务真正可访问后才显示窗口，杜绝 ERR_CONNECTION_REFUSED。"""
    import urllib.request
    deadline = time.time() + timeout
    while time.time() < deadline:
        if state.get("error"):
            return False, state["error"]
        try:
            with urllib.request.urlopen(health_url, timeout=0.5) as r:
                if r.status == 200:
                    return True, None
        except Exception:
            pass
        time.sleep(0.12)
    return False, f"等待服务就绪超时（{timeout:.0f} 秒）"


_NAV = {"window": None, "loop": None}   # 供 /quit 关闭窗口与停止服务


def open_native_window(url: str) -> bool:
    """用 pywebview + WebView2 打开原生软件窗口（非浏览器）。阻塞直到窗口关闭。

    返回 True 表示窗口正常打开并关闭；抛异常表示后端不可用，调用方需降级。
    """
    import webview

    log("[窗口] 使用原生窗口（WebView2）")
    window = webview.create_window(
        "MangyePilot",
        url,
        width=1180,
        height=820,
        min_size=(900, 620),
        background_color="#F4F7FB",
        text_select=False,
        confirm_close=False,
    )
    _NAV["window"] = window
    # start() 阻塞主线程跑 GUI 消息循环，所有窗口关闭后返回
    webview.start()
    return True


# ------------------------------------------------------------------ 控制台页面

CONSOLE_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>MangyePilot · 控制台</title>
<style>
  :root {
    --bg:#f4f7fb; --surface:#fff; --surface-2:#f7f9fc; --border:#e5eaf2;
    --text:#1f2a3d; --muted:#98a2b3; --accent:#2f7cf6; --accent-soft:#eaf2ff;
    --success:#22c55e; --warn:#f59e0b; --danger:#ef4444;
    --shadow:0 12px 42px rgba(31,60,110,.14);
  }
  *{box-sizing:border-box;}
  body{margin:0;min-height:100vh;background:linear-gradient(155deg,#edf3ff,#f7f9fc 62%);
    color:var(--text);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
    display:flex;align-items:center;justify-content:center;padding:28px;}
  .window{width:100%;max-width:920px;height:min(670px,calc(100vh - 56px));background:var(--surface);
    border:1px solid var(--border);border-radius:16px;box-shadow:var(--shadow);display:flex;overflow:hidden;}
  .side{width:224px;flex-shrink:0;background:#fbfcfe;border-right:1px solid var(--border);
    display:flex;flex-direction:column;padding:20px 14px;}
  .logo{display:flex;align-items:center;gap:9px;font-size:15px;font-weight:600;padding:0 6px 22px;}
  .logo .whale{width:30px;height:30px;border-radius:9px;background:linear-gradient(135deg,#5aa6ff,var(--accent));
    color:#fff;display:flex;align-items:center;justify-content:center;font-size:17px;}
  .logo small{display:block;font-size:10px;color:var(--muted);font-weight:400;}
  .group-label{font-size:11px;color:var(--muted);padding:0 8px;margin:14px 0 8px;}
  .device{display:flex;align-items:center;gap:9px;padding:10px;border-radius:10px;
    background:#eaf2ff;border:1px solid #dceaff;}
  .device .dot{width:8px;height:8px;border-radius:50%;background:var(--success);
    box-shadow:0 0 0 3px rgba(34,197,94,.15);flex-shrink:0;}
  .device .name{font-size:12px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
  .device .badge{margin-left:auto;font-size:10px;color:#16803c;background:#eafaf1;
    border-radius:999px;padding:2px 6px;flex-shrink:0;}
  .nav{display:flex;align-items:center;gap:10px;width:100%;padding:10px;border:none;
    border-radius:9px;background:transparent;color:#475467;font-size:12px;text-align:left;transition:.15s;}
  .nav:hover{background:#eef3fb;color:var(--accent);}
  .nav svg{width:16px;height:16px;stroke:currentColor;fill:none;stroke-width:1.8;
    stroke-linecap:round;stroke-linejoin:round;flex-shrink:0;}
  .side .spacer{flex:1;}
  .side-foot{font-size:10px;color:#b0b9c7;padding:10px 8px;border-top:1px solid var(--border);line-height:1.6;}
  .main{flex:1;min-width:0;display:flex;flex-direction:column;padding:22px 26px;gap:16px;overflow-y:auto;}
  .main-head{display:flex;align-items:center;gap:10px;}
  .main-head h1{font-size:19px;margin:0;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
  .main-head .online{font-size:11px;color:#16803c;background:#eafaf1;border:1px solid #cfeedd;
    border-radius:999px;padding:3px 9px;flex-shrink:0;}
  .main-head .spacer{flex:1;}
  .main-head .enc{font-size:11px;color:var(--muted);white-space:nowrap;}
  .notice{display:flex;align-items:center;gap:10px;padding:11px 14px;background:var(--accent-soft);
    border:1px solid #d5e6ff;border-radius:10px;color:#1e5fbf;font-size:12px;}
  .notice .pulse{width:8px;height:8px;border-radius:50%;background:var(--success);
    box-shadow:0 0 0 4px rgba(34,197,94,.15);flex-shrink:0;}
  .notice b{font-weight:600;}
  .notice .spacer{flex:1;}
  .notice .pill{font-size:10px;color:#5b7fb5;background:#fff;border:1px solid #d5e6ff;
    border-radius:999px;padding:3px 9px;white-space:nowrap;}
  .preview{flex:1;min-height:180px;border-radius:12px;border:1px solid #e1ebfb;
    background:radial-gradient(circle at 50% 35%,#fff 0,#f2f7ff 70%);
    display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;gap:8px;padding:20px;}
  .preview .art{width:92px;height:92px;border-radius:24px;background:#fff;border:1px solid #dbe8ff;
    box-shadow:0 8px 22px rgba(47,124,246,.10);display:flex;align-items:center;justify-content:center;
    font-size:42px;color:var(--accent);margin-bottom:4px;}
  .preview h2{margin:0;font-size:16px;font-weight:600;color:#344054;}
  .preview p{margin:0;font-size:12px;color:var(--muted);}
  .btn-primary-inline{margin-top:10px;padding:10px 22px;border:none;border-radius:9px;
    background:var(--accent);color:#fff;font-size:13px;font-weight:600;cursor:pointer;
    box-shadow:0 4px 12px rgba(47,124,246,.22);}
  .btn-primary-inline:hover{background:#1f6be0;}
  .tools{display:flex;gap:8px;flex-wrap:wrap;}
  .tool{flex:1;min-width:96px;display:flex;flex-direction:column;align-items:center;gap:5px;
    padding:10px 8px;border:1px solid var(--border);border-radius:10px;background:#fff;
    color:#667085;font-size:11px;transition:.15s;cursor:pointer;}
  .tool:hover{border-color:#cfe0ff;background:var(--accent-soft);color:var(--accent);}
  .tool svg{width:18px;height:18px;stroke:currentColor;fill:none;stroke-width:1.8;
    stroke-linecap:round;stroke-linejoin:round;}
  .cards{display:grid;grid-template-columns:1fr 1fr;gap:12px;}
  .card{background:var(--surface-2);border:1px solid var(--border);border-radius:10px;padding:12px 14px;min-width:0;}
  .card .label{font-size:11px;color:var(--muted);margin-bottom:6px;}
  .card .foot{font-size:10px;color:var(--muted);margin-top:6px;}
  .addr{font-family:ui-monospace,Consolas,monospace;font-size:12px;color:var(--accent);
    word-break:break-all;line-height:1.6;}
  .keybox{font-family:ui-monospace,Consolas,monospace;font-size:11px;color:#667085;
    word-break:break-all;line-height:1.6;user-select:all;}
  .mini-copy{margin-top:8px;background:none;border:none;color:var(--accent);font-size:11px;padding:0;cursor:pointer;}
  .mini-copy:hover{text-decoration:underline;}
  .statusbar{display:flex;gap:12px;flex-wrap:wrap;font-size:11px;color:var(--muted);}
  .statusbar span{background:#fff;border:1px solid var(--border);border-radius:999px;padding:4px 10px;}
  .statusbar b{color:#344054;font-weight:600;}
  .toast{position:fixed;bottom:26px;left:50%;transform:translateX(-50%) translateY(10px);
    background:#1f2a3d;color:#fff;padding:10px 20px;border-radius:9px;font-size:12px;
    opacity:0;transition:.25s;pointer-events:none;}
  .toast.show{opacity:1;transform:translateX(-50%) translateY(0);}
  @media(max-width:700px){.window{flex-direction:column;height:calc(100vh - 40px);}
    .side{width:100%;border-right:none;border-bottom:1px solid var(--border);}
    .cards{grid-template-columns:1fr;}}
</style>
</head>
<body>
<div class="window">
  <div class="side">
    <div class="logo"><span class="whale">🐳</span><div>MangyePilot<small>局域网直连版</small></div></div>

    <div class="group-label">我的设备</div>
    <div class="device">
      <span class="dot"></span>
      <span class="name">__HOSTNAME__</span>
      <span class="badge">在线</span>
    </div>

    <div class="group-label">远程协助</div>
    <button class="nav" onclick="openController()">
      <svg viewBox="0 0 24 24"><rect x="2" y="4" width="20" height="14" rx="2"/><path d="M8 21h8M12 18v3"/></svg>
      控制其他电脑
    </button>
    <button class="nav" onclick="copyAddr()">
      <svg viewBox="0 0 24 24"><rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>
      复制本机地址
    </button>
    <button class="nav" onclick="openReadme()">
      <svg viewBox="0 0 24 24"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg>
      使用说明
    </button>

    <div class="spacer"></div>
    <div class="side-foot">配置：exe 同目录<br>agent_config.json</div>
  </div>

  <div class="main">
    <div class="main-head">
      <h1>__HOSTNAME__</h1>
      <span class="online">在线</span>
      <span class="spacer"></span>
      <span class="enc">局域网直连 · 端到端加密</span>
    </div>

    <div class="notice">
      <span class="pulse"></span>
      <b>被控端已就绪</b>
      <span>本机正在等待连接</span>
      <span class="spacer"></span>
      <span class="pill">同一局域网内有效</span>
    </div>

    <div class="preview">
      <div class="art">🖥️</div>
      <h2>远程服务已启动</h2>
      <p>把下面的地址和密钥告诉对方，就能连接这台电脑</p>
      <button class="btn-primary-inline" onclick="openController()">控制其他电脑 →</button>
    </div>

    <div class="tools">
      <button class="tool" onclick="openController()">
        <svg viewBox="0 0 24 24"><rect x="2" y="4" width="20" height="14" rx="2"/><path d="M8 21h8M12 18v3"/></svg>
        控制其他电脑
      </button>
      <button class="tool" onclick="copyAddr()">
        <svg viewBox="0 0 24 24"><rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>
        复制地址
      </button>
      <button class="tool" onclick="copyKey()">
        <svg viewBox="0 0 24 24"><circle cx="7.5" cy="15.5" r="4.5"/><path d="m10.5 12.5 8-8M15 8l2 2M18 5l2 2"/></svg>
        复制密钥
      </button>
      <button class="tool" onclick="openReadme()">
        <svg viewBox="0 0 24 24"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg>
        使用说明
      </button>
      <button class="tool" onclick="quitProgram()">
        <svg viewBox="0 0 24 24"><path d="M12 2v10"/><path d="M6.3 6.3a8 8 0 1 0 11.4 0"/></svg>
        退出程序
      </button>
    </div>

    <div class="cards">
      <div class="card">
        <div class="label">本机地址（告诉对方填这个）</div>
        __ADDRS__
        <div class="foot">端口 __PORT__ · 关闭窗口或点「退出程序」即停止服务</div>
        <button class="mini-copy" onclick="copyAddr()">复制地址</button>
      </div>
      <div class="card">
        <div class="label">访问密钥（不要发给陌生人）</div>
        <div class="keybox" id="key">__KEY__</div>
        <div class="foot">指纹 <code>__FP__</code> · 拿到密钥就能控制这台电脑</div>
        <button class="mini-copy" onclick="copyKey()">复制密钥</button>
      </div>
    </div>

    <div class="statusbar">
      <span>捕获后端 <b>__BACKEND__</b></span>
      <span>帧率 <b>1 ~ __MAXFPS__ fps（默认 __FPS__）</b></span>
      <span>日志 <b>__LOG__</b></span>
    </div>
  </div>
</div>
<div class="toast" id="toast">已复制</div>

<script>
function copyText(text, msg){
  navigator.clipboard.writeText(text).then(()=>toast(msg)).catch(()=>{
    const ta=document.createElement('textarea');ta.value=text;document.body.appendChild(ta);
    ta.select();document.execCommand('copy');ta.remove();toast(msg);
  });
}
function copyKey(){ copyText(document.getElementById('key').textContent.trim(), '密钥已复制'); }
function copyAddr(){
  const el=document.querySelector('.addr');
  copyText(el ? el.textContent.trim() : location.host, '地址已复制');
}
function openController(){ window.location.href='/controller'; }
function openReadme(){ window.open('/readme','_blank'); }
function quitProgram(){
  if(!confirm('确定要停止本机服务并退出吗？')) return;
  fetch('/quit',{method:'POST'}).then(()=>{
    document.body.innerHTML='<div style="display:flex;height:100vh;align-items:center;justify-content:center;font:18px sans-serif;color:#667085">服务已停止，可以关闭此窗口</div>';
  }).catch(()=>alert('退出请求失败，请手动结束进程'));
}
function toast(msg){
  const t=document.getElementById('toast');t.textContent=msg;t.classList.add('show');
  setTimeout(()=>t.classList.remove('show'),1800);
}
</script>
</body>
</html>
"""


def console_html() -> str:
    ips = local_ips()
    # 只显示 IP:端口，方便直接复制到控制端的「对方地址」框
    addrs = "".join(f'<div class="addr">{ip}:{agent.CONFIG["port"]}</div>' for ip in ips)
    if not addrs:
        addrs = '<div class="addr">localhost:%s</div>' % agent.CONFIG["port"]
    key = agent.KEY.hex()
    backend = agent.get_capture().backend.upper()
    return (CONSOLE_HTML
            .replace("__HOSTNAME__", socket.gethostname())
            .replace("__ADDRS__", addrs)
            .replace("__PORT__", str(agent.CONFIG["port"]))
            .replace("__KEY__", key)
            .replace("__FP__", agent.KEY_FINGERPRINT)
            .replace("__BACKEND__", backend + ("（GPU 加速）" if backend == "DXGI" else "（软件）"))
            .replace("__MAXFPS__", str(agent.CONFIG.get("max_fps", 120)))
            .replace("__FPS__", str(agent.CONFIG.get("fps", 60)))
            .replace("__LOG__", _LOG_FILE.name))


async def console_handler(request):
    return web.Response(text=console_html(), content_type="text/html", charset="utf-8")


async def controller_handler(request):
    return web.FileResponse(agent.RES_DIR / "controller.html")


async def readme_handler(request):
    p = agent.RES_DIR / "README.md"
    if p.exists():
        return web.Response(text=p.read_text(encoding="utf-8"), content_type="text/plain; charset=utf-8")
    return web.Response(text="说明文件未打包", status=404)


async def mykey_handler(request):
    """仅本机可获取本机密钥，方便自动填充；局域网其他设备拒绝。"""
    peer = request.remote
    if peer not in ("127.0.0.1", "::1"):
        return web.json_response({"error": "forbidden"}, status=403)
    return web.json_response({"key": agent.KEY.hex(), "fingerprint": agent.KEY_FINGERPRINT})


def _is_local(request) -> bool:
    """AI 路由只允许本机访问：防止局域网他人借用本机 API key。"""
    return request.remote in ("127.0.0.1", "::1")


def _masked_ai_config() -> dict:
    """返回 AI 配置，API key 只显示是否已设置，绝不回传明文。"""
    import copy
    cfg = copy.deepcopy(agent.CONFIG.get("ai", {}))
    key = cfg.get("cloud", {}).get("api_key", "")
    cfg.setdefault("cloud", {})["has_key"] = bool(key)
    cfg["cloud"]["api_key"] = ""
    return cfg


async def ai_config_handler(request):
    """读取/更新 AI 配置（仅本机）。"""
    if not _is_local(request):
        return web.json_response({"error": "forbidden"}, status=403)

    if request.method == "GET":
        return web.json_response(_masked_ai_config())

    try:
        data = await request.json()
    except Exception:
        return web.json_response({"error": "bad json"}, status=400)

    ai = agent.CONFIG.setdefault("ai", {})
    if "enabled" in data:
        ai["enabled"] = bool(data["enabled"])
    if "provider" in data:
        p = data["provider"]
        if p not in ("none", "local", "cloud"):
            return web.json_response({"error": "invalid provider"}, status=400)
        ai["provider"] = p
    if "confirm_required" in data:
        ai["confirm_required"] = bool(data["confirm_required"])

    for section in ("local", "cloud"):
        if isinstance(data.get(section), dict):
            dst = ai.setdefault(section, {})
            for k in ("endpoint", "model"):
                if k in data[section]:
                    dst[k] = str(data[section][k])[:300]
            if section == "cloud":
                # 空字符串表示"不修改"——避免遮蔽后的空值抹掉真实 key
                if data[section].get("api_key"):
                    dst["api_key"] = str(data[section]["api_key"]).strip()
                if data[section].get("clear_key"):
                    dst["api_key"] = ""

    # 写回配置文件
    try:
        agent.CONFIG_FILE.write_text(
            json.dumps(agent.CONFIG, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception as e:
        log("[AI] 配置保存失败:", e)

    log("[AI] 配置已更新，provider =", ai.get("provider"))
    return web.json_response({"ok": True, "config": _masked_ai_config()})


async def ai_plan_handler(request):
    """自然语言 + 最近一帧 -> 经校验的候选指令（仅本机）。"""
    if not _is_local(request):
        return web.json_response({"error": "forbidden"}, status=403)

    ai = agent.CONFIG.get("ai", {})
    if not ai.get("enabled"):
        return web.json_response({"error": "AI 未启用"}, status=403)

    try:
        data = await request.json()
    except Exception:
        return web.json_response({"error": "bad json"}, status=400)

    instruction = str(data.get("instruction", "")).strip()[:500]
    screen_b64 = str(data.get("screen", ""))
    if not instruction:
        return web.json_response({"error": "指令为空"}, status=400)
    if not screen_b64:
        return web.json_response({"error": "没有可用的屏幕画面，请先建立连接"}, status=400)
    # base64 帧上限约 4MB，防止超大请求
    if len(screen_b64) > 4_000_000:
        return web.json_response({"error": "画面数据过大"}, status=413)

    try:
        from ai.hooks import validate_commands
        from ai.providers import get_provider
        provider = get_provider(ai.get("provider", "none"), ai)
        raw = await provider.plan(screen_b64, instruction)
        commands, rejected = validate_commands(raw)
        log(f"[AI] 规划完成：{len(commands)} 条指令，拒绝 {len(rejected)} 条")
        return web.json_response({
            "ok": True,
            "commands": commands,
            "rejected": rejected,
            "confirm_required": bool(ai.get("confirm_required", True)),
        })
    except Exception as e:
        msg = str(e)[:300]
        log("[AI] 规划失败:", msg)
        return web.json_response({"ok": False, "error": msg}, status=502)


async def quit_handler(request):
    """仅本机可关闭服务与窗口。"""
    peer = request.remote
    if peer not in ("127.0.0.1", "::1"):
        return web.json_response({"error": "forbidden"}, status=403)

    def _exit():
        # 先关原生窗口（pywebview 的 destroy 可从任意线程调用），
        # 主线程 start() 会返回，走正常收尾；再兜底退出进程。
        win = _NAV.get("window")
        if win is not None:
            try:
                win.destroy()
            except Exception:
                pass
        time.sleep(0.2)
        os._exit(0)

    threading.Timer(0.25, _exit).start()
    return web.json_response({"ok": True})


def build_app() -> web.Application:
    """控制台 + 被控端 共用一个本地服务。"""
    app = agent.build_app()
    # 注意：/ws 和 /health 来自 agent.build_app()
    app.router.add_get("/console", console_handler)
    app.router.add_get("/controller", controller_handler)
    app.router.add_get("/readme", readme_handler)
    app.router.add_get("/mykey", mykey_handler)
    app.router.add_route("*", "/ai/config", ai_config_handler)
    app.router.add_post("/ai/plan", ai_plan_handler)
    app.router.add_post("/quit", quit_handler)
    return app


def port_in_use(port: int) -> bool:
    """预检端口是否已被占用（可能已有另一个实例在运行）。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(0.3)
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    finally:
        s.close()


def pick_port(preferred: int, tries: int = 30) -> int:
    """端口被占时自动顺延找一个可用的，避免弹窗打断用户。"""
    if not port_in_use(preferred):
        return preferred
    for cand in range(preferred + 1, preferred + 1 + tries):
        if not port_in_use(cand):
            log(f"[提示] 端口 {preferred} 已被占用，自动改用 {cand}")
            return cand
    return -1


def main():
    port = pick_port(int(agent.CONFIG["port"]))
    if port < 0:
        msg = (
            f"端口 {int(agent.CONFIG['port'])} 及其后连续端口都被占用。\n\n"
            "请修改 agent_config.json 里的 port 后重试。"
        )
        log("[错误] 没有可用端口，程序退出")
        alert("MangyePilot · 端口占用", msg)
        return

    # 让 health / 控制台页面 / banner 都显示实际使用的端口
    agent.CONFIG["port"] = port

    print_banner(port)

    # 控制台服务绑定所有网卡（同一局域网可从浏览器访问），
    # 但真正敏感的控制通道在 /ws，有密钥认证。
    app = build_app()

    url = f"http://127.0.0.1:{port}/console"
    health_url = f"http://127.0.0.1:{port}/health"

    # aiohttp 服务放后台线程，主线程留给 GUI 消息循环（pywebview 要求主线程）。
    state = {"ready": threading.Event(), "error": None, "loop": None}
    threading.Thread(target=run_server_thread, args=(app, port, state), daemon=True).start()
    _NAV["loop"] = state  # 供 /quit 取用（当前 /quit 用 os._exit 兜底）

    # 关键：服务真正就绪后才显示窗口，杜绝 ERR_CONNECTION_REFUSED。
    ok, err = wait_service_ready(health_url, state, timeout=30)
    if not ok:
        log("[错误] 服务未能就绪:", err)
        alert("MangyePilot · 启动失败", f"本地服务未能启动：\n{err}\n\n详情见同目录的 运行日志.txt")
        return

    # 主线程打开原生软件窗口（阻塞直到窗口关闭）。
    try:
        open_native_window(url)
        log("[提示] 控制台窗口已关闭，服务停止")
    except Exception as e:
        # 降级：WebView2 不可用时退回浏览器 --app 模式，保证功能可用。
        detail = f"{type(e).__name__}: {e}"
        log("[警告] 原生窗口不可用，回退浏览器模式:", detail)
        try:
            proc = open_app_window(url)
            watch_app_window_blocking(proc)
        except Exception as e2:
            log("[错误] 浏览器模式也失败:", e2)
            alert("MangyePilot · 窗口错误", f"无法显示界面：\n{e2}\n\n请在浏览器打开：{url}")

    os._exit(0)


def print_banner(port):
    log("")
    log("=" * 60)
    log("  MangyePilot · 一体版")
    log("=" * 60)
    log(f"  密钥指纹 : {agent.KEY_FINGERPRINT}")
    log(f"  控制台   : http://127.0.0.1:{port}/console")
    log(f"  控制端   : http://127.0.0.1:{port}/controller")
    log(f"  配置目录 : {agent.BASE_DIR}")
    log(f"  捕获后端 : {agent.get_capture().backend.upper()}")
    log(f"  帧率范围 : 1 ~ {agent.CONFIG.get('max_fps', 120)} fps（默认 {agent.CONFIG.get('fps', 60)}）")
    log("=" * 60)
    log("  关闭控制台窗口即停止服务，也可点页面上的「退出程序」")
    log("=" * 60)
    log("")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        import traceback
        detail = traceback.format_exc()
        log(f"[致命错误] {e}\n{detail}")
        alert("MangyePilot · 启动失败", f"程序启动失败：\n{e}\n\n详情见同目录的 运行日志.txt")
