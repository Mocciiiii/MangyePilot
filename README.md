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
| 原生窗口 | 独立桌面程序窗口（WebView2），无浏览器地址栏，关窗即退出 |
| 本地记忆 | 设备地址与密钥保存在本机，可一键清除 |
| 观看模式 | 只接收画面，不发送任何键鼠指令 |
| AI 助手（可选） | 自然语言操作，本地/云端模型可切换；默认关闭，指令逐条确认后才执行 |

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
- 控制台有「复制密钥」按钮；控制端有「使用本机密钥」和「清除记录」（清除本机保存的地址与密钥）。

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
  "draw_cursor": false,
  "ai": {
    "enabled": false,
    "provider": "none",
    "confirm_required": true,
    "local": { "endpoint": "http://127.0.0.1:11434", "model": "qwen2.5-vl" },
    "cloud": { "endpoint": "https://api.openai.com", "model": "gpt-4o-mini", "api_key": "" }
  }
}
```

端口被占用时会自动顺延到下一个可用端口，控制台显示实际地址。帧率和画质可以在控制端侧栏实时调节，无需重连。AI 配置一般通过控制端的「AI 助手」弹层修改，不必手改 JSON；`api_key` 留空表示不修改。

## 目录结构

```
MangyePilot/
├── agent.py             # 被控端：截图、键鼠执行、WebSocket 服务
├── launcher.py          # 入口：控制台页面、端口探测、原生窗口启动
├── controller.html      # 控制端页面：Web Crypto 加密、画面与输入
├── installer.py         # 安装程序生成入口
├── build.spec           # 主程序 PyInstaller 配置
├── installer.spec       # 安装包 PyInstaller 配置
├── ai/                  # AI 远程控制模块（v1.1.1-beta，见下）
│   ├── hooks.py         # Provider 协议 + 指令白名单校验
│   └── providers.py     # 本地 Ollama / 云端 OpenAI 兼容 API
├── test_crypto.py       # 加密互通测试
├── test_e2e.py          # 端到端链路测试
├── test_ai.py           # AI 模块安全测试
├── .github/workflows/   # 自动构建
└── README.md
```

## AI 助手（v1.1.1-beta，测试版）

控制端工具栏的「AI 助手」可以用一句话描述操作意图，AI 看懂当前画面后给出键鼠指令，**经你逐条确认后**才会下发。

**两种模型来源，在弹层里切换：**

- **本地 Ollama**（默认推荐）：需要本机装 [Ollama](https://ollama.com) 并拉取一个视觉模型，如 `ollama pull qwen2.5-vl`。画面只在本机处理，不出网。默认端点 `http://127.0.0.1:11434`。
- **云端 API**：任何 OpenAI 兼容接口（OpenAI / 通义 / DeepSeek 等），填入端点、模型名和 API key。⚠️ **此模式会把当前屏幕画面上传到你配置的 API 服务**——这与本项目"无第三方"的初衷相悖，请选择你信任的服务。API key 只保存在控制方本机的 `agent_config.json`，不进加密通道、不发给被控端、不回传前端（页面只显示是否已设置）。

**安全边界（三层）：**

1. AI 只做决策，输出必须是白名单内的键鼠指令（与 `agent.execute_command` 严格一致：鼠标移动/点击/按键/滚动/输入文本）。文件、剪贴板、网络、进程等越权动作一律拦截。
2. `ai/hooks.py` 的 `validate_commands()` 逐条校验类型、坐标范围、文本长度、指令数量，越权的丢弃并给出原因。
3. 人工确认闸门默认开启：AI 给出的每条指令都列出来，你勾选确认后才执行；随时可以在设置里关掉这个确认（不建议）。

**重要**：AI 功能默认**整体关闭**，必须在弹层里勾选「启用 AI 助手」并选择模型来源才会生效。AI 路由（`/ai/config`、`/ai/plan`）只监听本机回环地址，局域网其他设备无法借用你的 API key。

实现上，核心链路只认 `AICommandProvider` 这个异步协议（`async def plan(screen_b64, instruction)`），本地和云端是两个实现，配置切换即可扩展第三种模型。

设计原则始终是：**AI 只做决策，执行层保持最小权限**。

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
