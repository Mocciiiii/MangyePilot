# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：生成单文件 all-in-one 主程序。"""

import os
import sysconfig
import webview as _webview

# pythonnet 的 PyInstaller hook（带 Python.Runtime.dll），pywebview 的 WebView2 后端依赖它
_PYNET_HOOK = os.path.join(sysconfig.get_paths()["purelib"], "pythonnet", "_pyinstaller")
# WebView2 .NET 程序集（Microsoft.Web.WebView2.*.dll + WebView2Loader.dll）
_WEBVIEW_LIB = os.path.join(os.path.dirname(_webview.__file__), "lib")

a = Analysis(
    ['launcher.py'],
    pathex=['.'],
    binaries=[],
    datas=[
        ('controller.html', '.'),
        ('README.md', '.'),
        # pywebview 运行时程序集，保持 webview/lib 相对结构
        (_WEBVIEW_LIB, 'webview/lib'),
    ],
    hookspath=[_PYNET_HOOK],
    hiddenimports=[
        # AI 助手（v1.1.1-beta）
        'ai',
        'ai.hooks',
        'ai.providers',
        'aiohttp',
        'aiohttp.web',
        'mss',
        'mss.windows',
        'pyautogui',
        'PIL',
        'PIL.Image',
        'cryptography',
        'cryptography.hazmat.primitives.ciphers.aead',
        # 60fps 关键依赖
        'dxcam',
        'dxcam.dxcam',
        'dxcam.processor',
        'dxcam.processor.cv2_processor',
        'cv2',
        'numpy',
        # 原生窗口（WebView2 / pythonnet）
        'webview',
        'webview.platforms',
        'webview.platforms.win32',
        'clr',
        'clr_loader',
        'pythonnet',
    ],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'tkinter',
        'matplotlib',
        'pytest',
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='MangyePilot',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,         # 无黑框：日志写入同目录「运行日志.txt」，错误用消息框提示
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='assets/icon.ico',
)
