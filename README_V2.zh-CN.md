# DSHMemory v2（`llm-memory-local`）

[English](README_V2.md) | **简体中文**

**DSHMemory v2（`llm-memory-local`）** 是跨平台（Windows / Linux / macOS）、仅监听本机回环（`127.0.0.1:8775`）、**纯 Python 3.11+ 标准库零第三方必选依赖**的单机多 Agent 统一长期记忆库，面向 `DeepSeek Harness (dsh)`、`Antigravity`、`Codex`、`Claude Code`、`Cursor` 等所有支持 MCP stdio 或本地 HTTP 的 AI 助手。

## 核心特性

- **纯标准库零必选依赖**：`llm_memory/` 核心仅使用 Python 3.11+ 标准库，无需 `pip install` 任何第三方包。
- **超轻后台常驻**：Tier 0 零模型默认模式后台私有常驻内存 **`<= 25 MiB`**、空闲显存 **`0 MB`**。
- **四层单向依赖模块化架构**：
  - Layer 0：`llm_memory/contracts.py`（5 个核心 `Protocol` 接口，纯标准库）
  - Layer 1：`llm_memory/core/`（SQLite WAL 存储、向量缓存、1-hop 关系与动态主题、Staging Inbox 整理、安全策略、四级 Scoped Token 鉴权、治理与人设、加密热备份、三档检索、Gram PCA 3D 投影、按需向量补齐）
  - Layer 2：`llm_memory/server/`（极薄 `daemon.py` 外壳 + 按域拆分的 4 组路由：`routes_core.py`、`routes_inbox.py`、`routes_admin.py`、`routes_dsh_compat.py`）
  - Layer 3：`llm_memory/clients/`（Keep-Alive `http_client.py`、12 工具标准 `mcp_stdio.py`、统一 `cli.py`）
  - 可选插件（`optional/`）：严格懒加载，默认关闭（`persona_observer`、`dsh_zst_collector`）
- **四级 Scoped Token 最小权限**：`admin` / `curator` / `contributor` / `reader`，数据库仅存 SHA-256 哈希，强制绑定 `machine` 身份与 `allowed_scopes`，`curator` 禁止永久 `forget`，支持按端即时吊销（下一次请求立即 `401`）。
- **三档自适应检索 + 750ms 竞速降级**：
  - **Tier 0（默认）**：NFKC + CJK 2-gram + BM25 + 3× 双语 `search_terms` 加权 + 技术标识精确通道 + 子句 MaxSim + 1-hop 关系自动联想 + `project:<slug>` (1.15×) & `personal` 双域联合召回。
  - **Tier 1A**：OpenAI 兼容 `/v1/embeddings` API 热切换 + Query Vector LRU 缓存 + 620–750ms 超时无缝降级回 Tier 0。
  - **Tier 1B**：本地 `llama-server --embeddings` 按需批量补齐，算完立刻终止进程，空闲显存恒为 `0 MB`。
- **`dsh` 零修改兼容**：完整兼容 v1.0 的 5 个 `/api/*` 端点与严格 `fail-closed` 校验，无需改动现有 `adapter/index.mjs` 与 `adapter/host-recall.mjs`。
- **零 CDN 双语内置 WebUI + 彻底解耦的 Electron 3D 语义星图**：
  - 访问 `http://127.0.0.1:8775/` 即可使用内置 WebUI（中英文切换、`?` 帮助说明、一键复制各 Agent 的 MCP 配置与提示词模板）。
  - 独立 `ui/desktop-3d/` 通过 `ApiClient(baseUrl, token)` 连接后台守护进程，关闭 3D 窗口不会中断守护进程或任何 MCP/`dsh` 连接。

---

## 快速开始

### 1. 启动本机守护进程

```bash
python -m llm_memory.clients.cli daemon --port 8775
```

浏览器打开 `http://127.0.0.1:8775/` 即可进入轻量 WebUI 控制台。

### 2. 为各个 Agent 签发最小权限 Token

```bash
# IDE / 编程 Agent（可检索 + 捕获至 Staging Inbox）
python -m llm_memory.clients.cli token issue --role contributor --client antigravity --machine my-pc --scopes "*"

# 整理者（可归纳入库与建立关联边，禁止永久遗忘）
python -m llm_memory.clients.cli token issue --role curator --client codex --machine my-pc --scopes "*"

# dsh 宿主兼容 Token
python -m llm_memory.clients.cli token issue --role contributor --client dsh-cli --machine my-pc --allow-dsh-host
```

### 3. 接入 MCP Agent（Antigravity / Codex / Claude Code / Cursor）

```json
{
  "mcpServers": {
    "llm-memory": {
      "command": "python",
      "args": [
        "-m", "llm_memory.clients.mcp_stdio",
        "--origin", "http://127.0.0.1:8775"
      ],
      "env": {
        "LLM_MEMORY_TOKEN": "<替换为签发的 Token>"
      }
    }
  }
}
```

### 4. 从 v1.0 无损只读迁移

```bash
python -m llm_memory.clients.cli migrate --v1-db <v1_memory.sqlite3> --v2-db <v2_memory.sqlite3>
```

迁移过程以只读模式打开源库，绝不修改 v1.0 源库文件，且支持幂等重复执行。

### 5. 启动独立 Electron 3D 语义星图（按需）

```bash
cd ui/desktop-3d
npm install
npx electron . --origin http://127.0.0.1:8775 --token "<reader 或 admin Token>"
```

### 6. 跨平台后台自启安装

- **Windows 10/11**：`.\deploy\install.ps1 -Port 8775 -RegisterTask`（通过 `conhost.exe --headless` 静默常驻，无弹窗）
- **Linux (`systemd --user`) / macOS (`launchd`)**：`./deploy/install.sh --port 8775 --register-service`

---

## 测试与评测

```bash
# 运行架构守卫与 M1–M4 全量测试
python -m unittest discover -s tests/v2 -v

# 运行中英双语 Tier 0 检索评测（Recall@5 >= 95%）
python -m eval.benchmark_v2
```
