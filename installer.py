"""MangyePilot 安装程序生成入口。

支持三种运行方式：
  无参数              -> 图形安装向导
  --install-dir DIR --silent    -> 静默安装（用于自动化验证）
  --uninstall --install-dir DIR --silent -> 静默卸载

安装包内只携带主程序与文档，不携带任何密钥、配置或日志。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import winreg
from pathlib import Path

APP = "MangyePilot"
VERSION = "1.1.1-beta"
UNINSTALL_KEY = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP}"

CREATE_NO_WINDOW = 0x08000000


def resource(name: str) -> Path:
    base = getattr(sys, "_MEIPASS", str(Path(__file__).resolve().parent))
    return Path(base) / name


def default_install_dir() -> Path:
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / APP


def is_frozen() -> bool:
    return getattr(sys, "frozen", False)


def _run_powershell(command: str) -> None:
    subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
        creationflags=CREATE_NO_WINDOW,
        capture_output=True,
        check=False,
        timeout=30,
    )


def shortcut_paths() -> list[Path]:
    desktop = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop"
    start = (
        Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
        / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    )
    return [desktop / f"{APP}.lnk", start / f"{APP}.lnk"]


def make_shortcuts(install_dir: Path) -> None:
    exe = install_dir / f"{APP}.exe"
    for lnk in shortcut_paths():
        if not lnk.parent.exists():
            continue
        # 路径中的引号做转义，避免 PowerShell 解析出错
        escaped = lambda p: str(p).replace('"', '\\"')
        ps = (
            '$ws = New-Object -ComObject WScript.Shell\n'
            f'$s = $ws.CreateShortcut("{escaped(lnk)}")\n'
            f'$s.TargetPath = "{escaped(exe)}"\n'
            f'$s.WorkingDirectory = "{escaped(install_dir)}"\n'
            f'$s.Description = "{APP} - 局域网远程控制"\n'
            '$s.Save()\n'
        )
        _run_powershell(ps)


def remove_shortcuts() -> None:
    for lnk in shortcut_paths():
        try:
            lnk.unlink()
        except FileNotFoundError:
            pass


def write_uninstall_key(install_dir: Path) -> None:
    try:
        key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY)
        winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, APP)
        winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, VERSION)
        winreg.SetValueEx(key, "Publisher", 0, winreg.REG_SZ, APP)
        winreg.SetValueEx(key, "InstallLocation", 0, winreg.REG_SZ, str(install_dir))
        winreg.SetValueEx(
            key, "UninstallString", 0, winreg.REG_SZ,
            f'"{install_dir / (APP + "-Setup.exe")}" --uninstall --silent',
        )
        winreg.CloseKey(key)
    except OSError:
        pass  # 注册表写入失败不影响程序本身的使用


def delete_uninstall_key() -> None:
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY)
    except OSError:
        pass


def install(target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)

    bundled_main = resource(f"{APP}.exe")
    if not bundled_main.exists():
        raise FileNotFoundError(f"安装包缺少主程序: {bundled_main}")

    shutil.copy2(bundled_main, target / f"{APP}.exe")

    for name in ("README.md", "secret.key.example"):
        src = resource(name)
        if src.exists():
            shutil.copy2(src, target / name)

    # 把安装包自身复制为卸载器
    if is_frozen():
        shutil.copy2(Path(sys.executable), target / f"{APP}-Setup.exe")

    make_shortcuts(target)
    write_uninstall_key(target)


def uninstall(target: Path) -> None:
    remove_shortcuts()
    delete_uninstall_key()
    # 只删除程序文件，保留 secret.key / agent_config.json / 运行日志.txt 等用户数据
    for name in (f"{APP}.exe", f"{APP}-Setup.exe", "README.md", "secret.key.example"):
        try:
            (target / name).unlink()
        except FileNotFoundError:
            pass


def run_silent(args: list[str]) -> None:
    target: Path | None = None
    if "--install-dir" in args:
        target = Path(args[args.index("--install-dir") + 1]).expanduser()
    if "--uninstall" in args:
        uninstall(target or default_install_dir())
        return
    install(target or default_install_dir())


def run_wizard() -> None:
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox

    root = tk.Tk()
    root.title(f"{APP} 安装")
    root.resizable(False, False)
    root.geometry("520x340")

    target = tk.StringVar(value=str(default_install_dir()))
    frame = ttk.Frame(root, padding=20)
    frame.pack(fill="both", expand=True)

    title = ttk.Label(frame, text=f"{APP} {VERSION}", font=("Microsoft YaHei UI", 16, "bold"))
    title.pack(anchor="w")
    subtitle = ttk.Label(frame, text="局域网直连 · 无需管理员权限", foreground="#667085")
    subtitle.pack(anchor="w", pady=(2, 16))

    body = ttk.Label(
        frame,
        text=(
            "安装程序会把主程序放到你选择的目录，\n"
            "并创建桌面与开始菜单快捷方式。\n\n"
            "安装包不含任何密钥：程序首次启动时\n"
            "会自动生成 secret.key。"
        ),
        justify="left",
        font=("Microsoft YaHei UI", 10),
    )
    body.pack(anchor="w")

    dir_frame = ttk.LabelFrame(frame, text="安装位置", padding=8)
    dir_frame.pack(fill="x", pady=(16, 0))
    ttk.Entry(dir_frame, textvariable=target).pack(side="left", fill="x", expand=True, padx=(0, 6))

    def choose_dir() -> None:
        chosen = filedialog.askdirectory(initialdir=target.get())
        if chosen:
            target.set(chosen)

    ttk.Button(dir_frame, text="浏览...", command=choose_dir, width=10).pack(side="right")

    note = ttk.Label(
        frame,
        text="卸载时只删除程序文件，secret.key 等个人数据会保留。",
        foreground="#667085",
        font=("Microsoft YaHei UI", 9),
    )
    note.pack(anchor="w", pady=(12, 0))

    def do_install() -> None:
        try:
            install(Path(target.get()).expanduser())
        except Exception as exc:  # noqa: BLE001 - 安装器需要给出明确提示
            messagebox.showerror("安装失败", str(exc))
            return
        messagebox.showinfo("安装完成", f"{APP} 已安装到:\n{target.get()}")
        root.destroy()

    buttons = ttk.Frame(frame)
    buttons.pack(fill="x", pady=(18, 0))
    ttk.Button(buttons, text="取消", command=root.destroy, width=10).pack(side="right")
    ttk.Button(buttons, text="安装", command=do_install, width=10).pack(side="right", padx=(0, 8))

    root.mainloop()


if __name__ == "__main__":
    argv = sys.argv[1:]
    if argv:
        run_silent(argv)
    else:
        run_wizard()
