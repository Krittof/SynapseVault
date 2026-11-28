# SynapseVault 新手保姆级操作引导

[English Version](BEGINNER_GUIDE.md) | [返回项目主页](../README.zh-CN.md)

欢迎使用 **SynapseVault（突触记忆库）**！按照下面 6 个步骤，**5 分钟内即可在自己电脑上跑起来**——**不需要显卡、不需要付费 API、不需要安装第三方 Python 依赖**。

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
先保持这个窗口开着（后面第 6 步可以设为开机静默自启，以后就不用开窗口了）。

---

## 第 2 步：获取管理员密钥并登录网页控制台

新开一个终端窗口，在项目目录下运行：

```bash
python -m llm_memory.clients.cli token bootstrap
```

把输出里的 `lm2_...` 密钥复制下来，用浏览器打开 **`http://127.0.0.1:8775/`**，粘贴并点击 **「连接守护进程」**。

> 小贴士：登录后随时可以点右上角 **「? 新手引导」** 查看 4 步交互提示，也可以一键切换中/英文界面。

---

## 第 3 步：挂载你的第一个 AI 助手

进入左侧 **「Agent 挂载」**，找到你常用的软件卡片（Cursor、Claude Code / Desktop、Codex、DeepSeek Harness、Antigravity，或者在最下方添加自定义 Agent）。

### 三种接入模式怎么选？

点 **「权限设置」** 可以自由切换：

| 模式 | 效果说明 | 适合谁 |
| --- | --- | --- |
| **方式 A：全自动注入** | 每轮发消息前自动查记忆并塞进上下文（`dsh` 用原生宿主桥；Cursor / Claude 用内置 `hook-inject` 钩子，超时自动静默跳过不卡对话）。 | 最省心，不想每次提醒 AI 去查记忆。 |
| **方式 B：标准 MCP 工具** | 把 `memory_search`、`memory_capture` 等工具交给 AI，按需查询、写入或整理。 | 通用性最强，不需要时不占上下文。 |
| **方式 A + B 同时启用（推荐）** | 自动注入 + 完整 MCP 工具全都要。 | Cursor、Claude Code、`dsh` 的最佳体验。 |

选好后点 **「一键接入」**，把弹出来的配置片段复制粘贴到对应客户端（片段第一行已写明粘贴路径，且自动填好了你本机的 `python` 和 `PYTHONPATH`）。

---

## 第 4 步：一键导入本机旧聊天记录（严格只读，可选）

每个 Agent 卡片下方会自动列出本机扫描到的历史会话（默认收起，保持页面清爽）：

- 想全导入：直接勾选 **「全部历史会话（N 个）」**，无需展开即可一键导入；
- 想精选几条：点 **「按条挑选会话 ▾」**，按可读标题和工作区勾选后导入；
- 如果你的软件装在非默认盘符或便携目录：点顶部 **「自定义扫描路径」** 添加目录并刷新即可；
- **安全承诺**：全程严格只读，绝不改动或删除原软件任何文件，且自动拦截疑似密钥/Token。

---

## 第 5 步：开启「全自动监听 + 自动整理入库」（可选）

默认情况下后台不会偷偷扫盘或调用云端接口（空载仅约 17–25 MB 内存）。如果你想要完全省心的全自动闭环：

1. 进入左侧 **「三档检索 & 设置」** → 找到 **「全自动闭环：增量只读监听 & 云端/本地 LLM 自动整理」**。
2. 勾选 **「开启后台增量只读监听」**（每隔 60 秒只读抓取已挂载 Agent 的新增对话进入收件箱，不重复抓取旧内容）。
3. 填入任意 OpenAI 兼容的 Chat API（如 DeepSeek、OpenAI 或本机 Ollama 的 `/v1/chat/completions` 地址、模型名和加密保存的 API Key），点 **「测试整理 LLM 连通性」** 验证通过后，勾选 **「开启云端 / 本地 LLM 自动整理收件箱」**。
4. 点 **「保存自动化配置」** 立即生效。

---

## 第 6 步：设为开机静默自启（可选）

- **Windows 10 / 11（无黑框弹窗）**：
  ```powershell
  .\deploy\install.ps1 -Port 8775 -RegisterTask
  ```
- **Linux (`systemd --user`) / macOS (`launchd`)**：
  ```bash
  chmod +x ./deploy/install.sh
  ./deploy/install.sh --port 8775 --register-service
  ```

---

## 常见问题排查

- **刷新或重开浏览器又让输 Token**：出于安全考虑，Token 仅存浏览器当前会话内存；运行 `python -m llm_memory.clients.cli token bootstrap` 复制同一把本机管理员密钥即可。
- **提示「内容包含疑似密钥/敏感凭据，已自动拒绝写入」**：安全策略拦截了 API Key、私钥或你自定义的屏蔽词，移除敏感字符后再保存即可。
- **某个 Agent 报错 `403 client_unmounted`**：说明你在「Agent 挂载」里把它的开关暂时关掉了；重新拨开绿色开关即可秒级恢复，不需要重新生成配置。
