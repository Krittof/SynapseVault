# SynapseVault 新手保姆级操作引导（v1.1.1）

[English Version](BEGINNER_GUIDE.md) | [完整操作手册](USER_MANUAL.zh-CN.md) | [返回项目主页](../README.zh-CN.md)

欢迎使用 **SynapseVault（突触记忆库）**！按照下面步骤，**5 分钟内即可在自己电脑上跑起来**——**不需要显卡、不需要付费 API、不需要安装第三方 Python 依赖**。

---

## 准备工作

- 电脑已安装 **Python 3.11 或更高版本**（命令行运行 `python --version` 或 `python3 --version` 确认）。
- 无需 `pip install` 任何依赖包，纯标准库直接运行。

---

## 第 1 步：启动本机记忆库服务

在项目目录下打开终端，运行：

- **Windows (PowerShell)**：
  ```powershell
  python -m llm_memory.clients.cli daemon --port 8775
  ```
- **macOS / Linux**：
  ```bash
  python3 -m llm_memory.clients.cli daemon --port 8775
  ```

看到输出包含 `"ok": true, "origin": "http://127.0.0.1:8775"` 就说明启动成功了。
先保持这个窗口开着（后面第 7 步可以设为开机静默自启，以后就不用开窗口了）。

---

## 第 2 步：打开网页管理面板（Web Console UI）并登录

### 管理面板 UI 在哪里？怎么打开？
- **Web 管理控制台（默认主力，零构建、无需装 Node.js）**：
  - 静态页面源码位于仓库 **`ui/web-console/`**，**直接由第 1 步的 Python 守护进程自动托管**，不需要单独启动前端服务。
  - **打开方式**：确认第 1 步守护进程正在运行后，直接用浏览器访问 **`http://127.0.0.1:8775/`**（如果你启动时换了端口，比如 `--port 8776`，就访问 `http://127.0.0.1:8776/`）。
- **独立 3D 语义星图桌面端（可选增强）**：
  - 源码位于仓库 **`ui/desktop-3d/`**（Electron 客户端，关闭窗口不影响后台记忆服务）。
  - **打开方式**：进入 `ui/desktop-3d/` 执行 `npm install && npm start`，填上 `http://127.0.0.1:8775` 和令牌即可浏览 3D 星图。

### 获取本机管理员密钥并登录 Web 面板
新开一个终端窗口，在项目目录下运行：

```bash
python -m llm_memory.clients.cli token bootstrap
```

把输出里的 `lm2_...` 密钥复制下来，回到浏览器 **`http://127.0.0.1:8775/`**，粘贴并点击 **「连接守护进程」**。

> 小贴士：登录后随时可以点右上角 **「? 新手引导」** 查看 4 步交互提示，也可以一键切换 **中 / 英文** 界面。

---

## 第 3 步：挂载你的第一个 AI 助手

进入顶部导航 **「⚡ Agent 挂载」**，找到你常用的软件卡片（Cursor、Claude Code / Desktop、Codex、DeepSeek Harness、Antigravity，或者在最下方添加自定义 Agent）。

### 三种接入模式怎么选？

点 **「权限设置」** 可以自由切换：

| 模式 | 效果说明 | 适合谁 |
| --- | --- | --- |
| **方式 A：全自动注入** | 每轮发消息前自动查记忆并注入上下文（`dsh` 用原生宿主桥；Cursor / Claude 用内置 fail-closed `hook-inject`，带 `trace_id`、`[PINNED #id vN]` 红线位与来源锚点）。 | 最省心，不想每次提醒 AI 去查记忆。 |
| **方式 B：标准 MCP 工具（16 工具）** | 把 `memory_search`、`memory_capture`、**3 层渐进披露**（`memory_index` / `memory_timeline` / `memory_get`）与 `memory_traces` 审计工具交给 AI 按需调用。 | 通用性最强，不需要时不占上下文。 |
| **方式 A + B 同时启用（推荐）** | 自动注入 + 16 个完整 MCP 工具全都要。 | Cursor、Claude Code、`dsh` 的最佳体验。 |

选好后点 **「一键接入」**，把弹出来的配置片段复制粘贴到对应客户端（片段第一行已写明粘贴路径，且自动填好了你本机的 `python` 和 `PYTHONPATH`）。

---

## 第 4 步：按需自定义记忆注入量与置顶红线（v1.1.1 新增）

SynapseVault **不是写死只注入 3 条**，你可以随时在 **「⚙ 三档检索 & 设置」→「自定义记忆注入预算」** 热切换（改完即生效，无需重启客户端）：

- **一键切 3 档**：**省流档（3 条 / 900 字）** · **均衡默认（4 条 / 1400 字）** · **深度召回（8 条 / 3200 字）**，也可手动调到 `1~15` 条与 `240~8000` 字，或按客户端单独配预算（例如给 `cursor` 配 3 条、给 `claude-code` 配 8 条）。
- **置顶项目红线（Pinned 保障位）**：对“禁止删生产表”“统一用 pnpm/uv”这类底线规则，执行 `python -m llm_memory.clients.cli pin <记忆ID>` 置顶后，每轮注入都会为它保留固定保障位，永不被动态召回挤出。
- **出事反查与导出**：怀疑某次注入错了，运行 `python -m llm_memory.clients.cli traces --limit 10` 精准反查；想用 Obsidian 或 Git 审阅记忆库，运行 `python -m llm_memory.clients.cli export-md --out ./mirror` 导出只读 Markdown 镜像。

---

## 第 5 步：一键导入本机旧聊天记录（严格只读，可选）

每个 Agent 卡片下方会自动列出本机扫描到的历史会话（默认收起，保持页面清爽）：

- 想全导入：直接勾选 **「全部历史会话（N 个）」**，无需展开即可一键导入；
- 想精选几条：点 **「按条挑选会话 ▾」**，按可读标题和工作区勾选后导入；
- 如果你的软件装在非默认盘符或便携目录：点顶部 **「自定义扫描路径」** 添加目录并刷新即可；
- **安全承诺**：全程严格只读，绝不改动或删除原软件任何文件，且自动拦截疑似密钥/Token。

---

## 第 6 步：开启「全自动监听 + 自动整理入库」（可选）

默认情况下后台不会偷偷扫盘或调用云端接口（空载仅约 17–25 MB 内存）。如果你想要完全省心的全自动闭环：

1. 进入 **「⚙ 三档检索 & 设置」** → 找到 **「全自动闭环：增量只读监听 & 云端/本地 LLM 自动整理」**。
2. 勾选 **「开启后台增量只读监听」**（每隔 60 秒只读抓取已挂载 Agent 的新增对话进入收件箱，不重复抓取旧内容）。
3. 填入任意 OpenAI 兼容的 Chat API（如 DeepSeek、OpenAI 或本机 Ollama 的 `/v1/chat/completions` 地址、模型名和加密保存的 API Key），点 **「测试整理 LLM 连通性」** 验证通过后，勾选 **「开启云端 / 本地 LLM 自动整理收件箱」**。
4. 点 **「保存自动化配置」** 立即生效。

---

## 第 7 步：设为开机静默自启（可选）

- **Windows 10 / 11（无黑框弹窗）**：
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\deploy\install.ps1 -Port 8775 -RegisterTask
  ```
- **Linux (`systemd --user`) / macOS (`launchd`)**：
  ```bash
  chmod +x ./deploy/install.sh
  ./deploy/install.sh --port 8775 --register-service
  ```

---

## 常见问题排查

- **刷新或重开浏览器又让输 Token**：出于安全考虑，Token 仅存浏览器当前会话内存；运行 `python -m llm_memory.clients.cli token bootstrap` 复制同一把本机管理员密钥即可。
- **浏览器打不开 `http://127.0.0.1:8775/`**：先确认第 1 步的 `daemon` 正在运行（或访问 `http://127.0.0.1:8775/v1/health` 看是否返回 `"status": "ok"`）；若本机开了全局代理，请确保 `127.0.0.1` / `localhost` 在代理绕过列表中。
- **提示「内容包含疑似密钥/敏感凭据，已自动拒绝写入」**：安全策略拦截了 API Key、私钥或你自定义的屏蔽词，移除敏感字符后再保存即可。
- **某个 Agent 报错 `403 client_unmounted`**：说明你在「Agent 挂载」里把它的开关暂时关掉了；重新拨开绿色开关即可秒级恢复，不需要重新生成配置。

> 更多全量 CLI 命令、16 个 MCP 工具清单、7 大面板详解、加密备份恢复与故障排查，请查阅 **[完整操作手册（USER_MANUAL.zh-CN.md）](USER_MANUAL.zh-CN.md)**。
