# MangyePilot

一套自控的局域网远程控制工具。没有账号、没有云端、没有第三方服务器，只在你的两台设备之间直连，全程 AES-256-GCM 加密。

> **MangyePilot** 的名称与标识归本项目所有。项目不含任何预置密钥、设备地址、机器名或遥测数据；密钥在首次启动时随机生成。

## 特性

| 特性 | 说明 |
|------|------|
| 局域网直连 | 不经过任何外部服务器，数据只在两台设备间流动 |
| 端到端加密 | AES-256-GCM，每条消息独立随机 nonce |
| 防重放 / 防篡改 | 握手带时间戳与一次性记录；GCM 认证标签 |
| 最小权限 | 只做截屏与键鼠输入，不碰文件、剪贴板、摄像头 |
| 高帧率 | DXGI 桌面复制，默认 60fps，1–120fps 可调 |
| 本地记忆 | 设备地址与密钥保存在本机浏览器，可一键清除 |
| 观看模式 | 只接收画面，不发送任何键鼠指令 |

## 安装（Windows）

1. 在**两台电脑**上分别运行 `MangyePilot-Setup.exe`，按向导完成安装（不需要管理员权限，默认装到 `%LOCALAPPDATA%\MangyePilot`）。
2. 两台电脑各自从开始菜单或桌面快捷方式启动 MangyePilot。窗口里会显示：
   - 本机地址（纯 `IP:端口`，不带 `http://`）
   - 访问密钥与指纹
   - 「控制其他电脑」按钮、捕获后端与帧率状态
3. 在其中一台点「控制其他电脑」→ 填入**对方**控制台显示的地址 → 点「使用本机密钥」→ 连接。

> 两台电脑要互相控制的话，两边都按同样方式连对方即可。

### 密钥怎么同步

程序**首次启动自动生成** `secret.key`，不会随安装包分发。要让 A 控制 B，需要把 **B 的密钥**填到 A 的控制端。请在两台设备之间通过你信任的渠道传递，不要发到公共平台。

- 若怀疑密钥泄露：在两台设备上分别删除 `secret.key` 并重启程序，各自会生成新密钥；然后把其中一台的新密钥同步到另一台，旧密钥作废。
- 控制台有「复制密钥」按钮；控制端有「使用本机密钥」和「清除记录」（清除本机浏览器里保存的地址与密钥）。

### 免安装版

直接运行 `MangyePilot.exe` 也可以使用，它会在同目录生成 `secret.key`、`agent_config.json` 和 `运行日志.txt`。

## 源码运行（开发用）

```bash
python -m pip install -r requirements.txt
python launcher.py
```

然后打开 `http://127.0.0.1:8765/console`（实际端口以控制台输出为准）。

## 配置

`agent_config.json`（不存在时首次启动自动生成）：

```json
{
  "port": 8765,
  "host": "0.0.0.0",
  "jpeg_quality": 70,
  "fps": 60,
  "max_fps": 120,
  "scale": 1.0,
  "capture": "auto",
  "skip_static": false,
  "draw_cursor": false
}
```

端口被占用时会自动顺延到下一个可用端口，控制台显示实际地址。帧率和画质可以在控制端侧栏实时调节，无需重连。

## 目录结构

```
MangyePilot/
├── agent.py             # 被控端：截图、键鼠执行、WebSocket 服务
├── launcher.py          # 入口：控制台页面、端口探测、浏览器启动
├── controller.html      # 控制端页面：Web Crypto 加密、画面与输入
├── installer.py         # 安装程序生成入口
├── build.spec           # 主程序 PyInstaller 配置
├── installer.spec       # 安装包 PyInstaller 配置
├── ai/                  # AI 远程控制模块扩展点（见下）
├── tests/               # 测试
├── .github/workflows/   # 自动构建
└── README.md
```

## AI 模块扩展点（规划中）

`ai/` 目录是为后续 AI 远程控制能力预留的扩展点，当前只提供接口约定，不参与现有运行链路：

- `ai/hooks.py` 定义 `AICommandProvider` 协议：`plan(screen: bytes, instruction: str) -> list[dict]`，返回经过校验的键鼠指令列表。
- AI 模块只能输出白名单指令（与 `agent.py` 的 `execute_command` 一致），不得直接访问文件系统或网络。
- 所有 AI 生成的指令必须经过人工确认开关（默认关闭）后才能下发。

设计原则是：**AI 只做决策，执行层保持最小权限**，避免把模型输出直接变成系统输入。

## 发布到 GitHub

源码可以公开——安全性建立在预共享密钥上，不依赖隐藏实现。但发布前请确认：

1. `.gitignore` 已忽略 `secret.key`、`agent_config.json`、`运行日志.txt`、`dist/`、`build/`、`*.zip`。
2. 用 `git grep '你的密钥前8位'` 确认没有任何提交包含真实密钥。误提交过密钥时，删除最新提交**没用**，Git 历史里还在——必须重置密钥并考虑清理历史。
3. 仓库中不含任何设备地址、机器名、日志文件、截图或打包缓存。构建产物只在 GitHub Actions 里生成，不入库。
4. 建议先建私有仓库，确认无误后再改为公开。

## 构建

```bash
pip install -r requirements.txt
pip install pyinstaller

pyinstaller --clean --noconfirm build.spec
pyinstaller --clean --noconfirm installer.spec
```

产物位于 `dist/`。`MangyePilot-Setup.exe` 内嵌主程序，但**不内嵌任何密钥或配置**。

## 常见问题

**Q：连接时提示认证失败？**
A：两端密钥不一致。确认复制的是完整的 64 位十六进制字符，没有多余空格或换行。

**Q：屏幕是黑的？**
A：被控端 Windows 处于锁屏状态。远程控制无法绕过锁屏，这是 Windows 的安全机制。

**Q：端口被占用？**
A：程序自动从 8765 往后寻找可用端口，并在控制台显示实际地址，无需手动改配置。

**Q：连不上？**
A：检查被控端 Windows 防火墙是否放行了对应端口的入站 TCP 连接，并确认两台设备在同一局域网。

**Q：卡顿？**
A：优先调低控制端侧栏的「画质」滑块；90/120fps 档受 JPEG 编码速度限制，实际帧率可能低于设定值。

## 许可

MIT License — 详见 [LICENSE](LICENSE)。
