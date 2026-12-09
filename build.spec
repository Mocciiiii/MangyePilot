# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：生成单文件 all-in-one 主程序。"""

a = Analysis(
    ['launcher.py'],
    pathex=['.'],
    binaries=[],
    datas=[
        ('controller.html', '.'),
        ('README.md', '.'),
    ],
    hiddenimports=[
        # AI 助手（v1.1.0-beta）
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
    ],
    hookspath=[],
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
