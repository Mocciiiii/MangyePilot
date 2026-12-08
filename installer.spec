# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：生成带向导的安装程序。

注意：安装包内嵌主程序 MangyePilot.exe，但绝不内嵌 secret.key、
agent_config.json 或运行日志。密钥由主程序首次运行时生成。
"""

a = Analysis(
    ['installer.py'],
    pathex=[],
    binaries=[],
    datas=[
        ('dist/MangyePilot.exe', '.'),
        ('README.md', '.'),
        ('secret.key.example', '.'),
    ],
    hiddenimports=[
        'tkinter',
        'tkinter.ttk',
        'tkinter.filedialog',
        'tkinter.messagebox',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'aiohttp',
        'dxcam',
        'cv2',
        'numpy',
        'cryptography',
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
    name='MangyePilot-Setup',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='assets/icon.ico',
)
