# SynapseVault 完整操作手册（v2.5.0）

[English Version](USER_MANUAL.md) | [新手保姆级引导](BEGINNER_GUIDE.zh-CN.md) | [返回项目主页](../README.zh-CN.md)

本手册涵盖 **SynapseVault（突触记忆库）v2.5.0** 的日常运维、管理面板 UI（含可折叠侧边栏、顶栏一键刷新、实时计数角标与 **0-Token 反思体检去重卡片**）、**7 大 Agent 分步接入配置（Antigravity / Cursor / Claude / Codex / `dsh` / WorkBuddy / 豆包桌面端）**、**v2.5.0 检索与精准度升级（时间意图路由、自适应向量 RRF 融合、可选本地 Cross-Encoder 重排、同会话多样性限流、校准拒答闸门与 Windows GBK UTF-8 零乱码修复）**、**项目/全局公平保障位与新会话首轮滚动 `handoff` 顺延**、**单源 Playbook 自动展开**、Direct-DB 停机离线兜底、可选本地小模型下载源与 AI 一句话部署、全部 CLI 命令（含 `handoff` / `reflect`）、21 个 MCP 工具、全自动全局升格、大规模批量纠错与回滚、模块化记忆包卸挂与加密备份恢复流程。

---

> [!IMPORTANT]
> **守护进程与 Direct-DB 离线兜底说明（`v2.2.0`）**：
> - `v2.2.0` 起，MCP (`mcp_stdio`) 与 Hook (`hook_inject`) 在配置了 `LLM_MEMORY_DATA_DIR` / `--data-dir` 时，若本地守护进程未启动，会**自动降级直连本地 SQLite 完成召回与入箱（Direct-DB 离线兜底）**，不再完全失效。
> - 但仍强烈建议在登录配 Token 弹窗或 **「设置 → 开机自启与后台常驻」** 中一键开启**开机后台自启**（免管理员权限、无黑框、仅占 `~17–25 MB` 内存、0 显存），以保持 Web 管理面板、定时 LLM 自动整理、后台向量补齐与毫秒级热召回始终就绪。

## 1. 管理面板 UI 位置与打开方式

SynapseVault 提供 **两套本地管理界面**，全部仅连接本机 `127.0.0.1` 回环地址，无外部 CDN、无云端遥测：

### 1.1 内置网页管理面板（Web Console UI — 推荐主力）
- **源码位置**：仓库目录 `ui/web-console/`（入口 `index.html` + `app.js` + `views/*.js` 7 个原生 ES 模块，**零构建、无需安装 Node.js**）。
- **托管机制**：由 Python 守护进程自动托管静态资源，**不需要单独启动前端服务**。
- **首选打开方式：桌面快捷方式 + 系统托盘守护（首次配好后完全替代命令行与浏览器输网址）**：
  1. **首次初始化**（创建带专属图标的桌面快捷方式，自动启动守护进程与 Windows 托盘，并弹出零个人浏览器账号信息的独立隔离窗口）：
     ```bash
     python -m llm_memory.clients.cli app shortcut install
     python -m llm_memory.clients.cli app launch
     python -m llm_memory.clients.cli token bootstrap
     ```
     *（如果你是先手动打开 `http://127.0.0.1:8775/` 登录的，首次登录弹窗也已默认勾选 **「同时创建桌面快捷方式」**；也可随时在 **设置 → 开机自启、桌面快捷方式与后台常驻** 中一键创建或移除。）*
  2. **之后日常使用（彻底告别黑框与敲命令）**：
     - 直接**双击桌面 `SynapseVault` 图标**（或左键点击 Windows 右下角系统托盘图标）即可；
     - 若守护进程未运行会自动静默拉起，若已打开面板会直接置顶已有独立窗口（按 Edge → Chrome → Brave → Vivaldi → Chromium 自动探测并使用独立 `webui-profile-<browser>` 目录，均未安装时回退到系统默认浏览器）；
     - 关闭独立窗口仅关闭界面、不中断后台记忆服务；如需彻底退出，右键托盘图标点击 **「彻底关闭记忆库」** 即可干净关闭守护进程与托盘。
- **备选方式（手动命令行 + 普通浏览器）**：
  - 执行 `python -m llm_memory.clients.cli daemon --port 8775`，再运行 `python -m llm_memory.clients.cli token bootstrap` 获取 `lm2_...` 令牌，浏览器访问 **`http://127.0.0.1:8775/`** 登录即可。
  - 右上角支持一键切换 **中文 / English** 与随时打开 **「? 新手引导」**。

#### Web 管理面板 7 大标签页与侧边栏速览

- **侧边栏小优化（`v2.2.0`）**：左侧导航栏支持实时显示 **「🧠 记忆库」活跃条数** 与 **「📥 收件箱」待整理角标**（有待整理草稿时琥珀色高亮）；底部内置 **「« 收起侧栏 / » 展开」** 一键折叠为 64px 极简图标栏（状态持久化至 `localStorage`，适配小屏与分屏），并常驻版本号与 `离线兜底就绪` 状态提示。

| 标签页 | 模块路径 | 核心操作 |
| :--- | :--- | :--- |
| **⚡ Agent 挂载** | `ui/web-console/views/agents.js` | 一键生成/写入 Antigravity / Cursor / Claude / Codex / `dsh` / **WorkBuddy（腾讯）** / **豆包桌面端** / 自定义 Agent 配置；切换方式 A/B/A+B；绿色开关秒级启停某客户端；只读扫描并选择性导入历史会话 |
| **🧠 记忆库** | `ui/web-console/views/memories.js` | 中英混合秒搜、按作用域/类型筛选、查看详情与修订历史、CAS 乐观锁编辑、软抑制/恢复、永久遗忘（写入防复活墓碑） |
| **🗂 动态主题** | `ui/web-console/views/topics.js` | 按主题标签聚合浏览知识分布 |
| **📥 收件箱与整理** | `ui/web-console/views/inbox.js` | 审核各 Agent 捕获或导入的原始草稿，手动提炼转正或跳过 |
| **🕸 2D 关系图谱** | `ui/web-console/views/graph2d.js` | 交互式浏览记忆节点与 1-hop 类型关系边（`depends_on` / `related` / `supersedes` / `contradicts` / `elaborates`） |
| **🔐 权限与治理** | `ui/web-console/views/governance.js` | 签发/吊销 4 级 RBAC `scoped_tokens`；按机器/客户端来源屏蔽或放行；编辑与发布全局 Persona 核心与敏感词黑名单；复制 MCP 配置模板 |
| **⚙ 三档检索 & 设置** | `ui/web-console/views/settings.js` | **自定义记忆注入预算**（`lean`/`balanced`/`deep`/分客户端覆盖 + 实时 Token 预估）；切换 Tier 0 / Tier 1A / Tier 1B 向量配置与补齐；开启全自动只读监听与 LLM 自动整理；创建/校验加密热备份；可选 Persona 观察器开关 |

### 1.2 独立 3D 语义星图桌面客户端（可选）
- **源码位置**：仓库目录 `ui/desktop-3d/`（完全解耦的 Electron 可视化客户端，关闭窗口绝不影响后台守护进程或 MCP 连接）。
- **打开方式**（需本机已安装 Node.js）：
  ```bash
  cd ui/desktop-3d
  npm install
  npm start
  ```
  启动后填写本地守护进程地址 `http://127.0.0.1:8775` 与令牌即可查看 3D 语义星图。

---

## 2. 本地数据目录与文件位置

默认数据目录自动遵循各操作系统标准规范（可通过全局参数 `--data-dir <路径>` 或 `--db <sqlite路径>` 覆盖，放在子命令前后均可）：

| 操作系统 | 默认数据目录 |
| :--- | :--- |
| **Windows** | `%LOCALAPPDATA%\llm-memory-local\` |
| **macOS** | `~/Library/Application Support/llm-memory-local/` |
| **Linux** | `${XDG_DATA_HOME:-~/.local/share}/llm-memory-local/` |

目录内核心文件：
- `memory_v2.sqlite3`（+ `-wal` / `-shm`）：单文件 SQLite 记忆库（Schema v3，包含记忆、修订链、墓碑、关系、收件箱、令牌哈希、召回审计表、可选向量缓存）。
- `admin_token.dpapi`（Windows DPAPI 加密）或 `admin_token.txt`（POSIX `0600` 权限）：本机引导管理员令牌。
- `embed_config.dpapi` / `.json`、`automation_config.dpapi` / `.json`：加密保存的可选向量与自动整理配置（API Key 永不明文回显）。
- `connection.json` 与 `daemon.lock`：当前运行端口信息与单实例防重锁。

---

## 3. 全量 CLI 命令速查

所有命令均可通过 `python -m llm_memory.clients.cli <子命令>` 执行（若执行过 `pip install --no-deps -e .`，也可直接运行 `synapsevault <子命令>`）：

### 3.1 服务与接入
```bash
# 启动回环 HTTP 守护进程（自带 Web 管理面板）
python -m llm_memory.clients.cli daemon --port 8775

# 启动 16 工具标准 MCP stdio 服务（通常由 IDE 自动拉起）
python -m llm_memory.clients.cli mcp --origin http://127.0.0.1:8775 --token-file <令牌文件>

# 查看库统计、global_revision、向量覆盖率与表计数
python -m llm_memory.clients.cli status

# Prompt Hook 自动注入（Claude UserPromptSubmit / Cursor beforeSubmitPrompt）
# 省略 --limit 时自动继承服务端实时 recall_budget
python -m llm_memory.clients.cli hook-inject --origin http://127.0.0.1:8775 --format text --prompt "你的问题" --cwd "/path/to/repo"
```

### 3.2 4 级 RBAC 令牌管理
```bash
# 获取或初始化本机管理员令牌（用于登录 WebUI）
python -m llm_memory.clients.cli token bootstrap

# 为指定客户端签发最小权限令牌（role: admin | curator | contributor | reader）
python -m llm_memory.clients.cli token issue --role contributor --client cursor --machine local --scopes "*"

# 列出全部令牌（仅显示元数据与状态，不回显明文）
python -m llm_memory.clients.cli token list

# 即时吊销指定令牌
python -m llm_memory.clients.cli token revoke tok_xxxxxxxxxxxx
```

### 3.3 检索、捕获、红线置顶与自定义注入预算（v1.1.1）
```bash
# 本地检索（默认开启 MMR；支持 --no-mmr / --mmr-lambda / --as-of 双时态回溯）
python -m llm_memory.clients.cli search "Redis pool" --scope project:shop --limit 5

# 快速投递原始笔记到 Staging Inbox（<5ms，过安全拦截）
python -m llm_memory.clients.cli capture "结算服务统一采用 Decimal 四舍五入" --scope project:shop --client cli

# 置顶 / 取消置顶项目或全局红线保障位，并可选指定权重与来源权威度
python -m llm_memory.clients.cli pin 12 --importance 2.0 --authority human_verified
python -m llm_memory.clients.cli pin 12 --unpin

# 模块化记忆包管理：核心记忆 (personal) vs 项目/客户模块一键卸挂、恢复、归档或删除 (v1.2.0)
python -m llm_memory.clients.cli module list
python -m llm_memory.clients.cli module unmount --scope project:client-alpha --reason "客户项目已结项"
python -m llm_memory.clients.cli module remount --scope project:client-alpha
python -m llm_memory.clients.cli module unmount --topic alpha-migration
python -m llm_memory.clients.cli module suppress --scope project:client-alpha
python -m llm_memory.clients.cli module forget --scope project:client-alpha --reason "合同终止"

# 查看 / 修改自定义记忆注入预算（即时生效，无需重启客户端）
python -m llm_memory.clients.cli budget show
python -m llm_memory.clients.cli budget set --preset lean          # 省流档：3条 / 900字
python -m llm_memory.clients.cli budget set --preset balanced      # 均衡档：4条 / 1400字
python -m llm_memory.clients.cli budget set --preset deep          # 深度档：8条 / 3200字
python -m llm_memory.clients.cli budget set --client cursor --preset lean
python -m llm_memory.clients.cli budget set --client claude-code --limit 10 --guaranteed 2 --max-chars 4000
python -m llm_memory.clients.cli budget set --client cursor --clear-client
```

### 3.4 召回审计与只读 Markdown 镜像导出
```bash
# 查看最近 20 条持久化召回审计记录（支持按客户端/作用域/记忆 ID 反查）
python -m llm_memory.clients.cli traces --limit 20
python -m llm_memory.clients.cli traces --client cursor --memory-id 12

# 单向确定性导出只读 Markdown 目录树 + INDEX.md（Obsidian / Git diff 友好）
python -m llm_memory.clients.cli export-md --out ./memory-mirror
python -m llm_memory.clients.cli export-md --out ./memory-mirror --scope project:shop
```

### 3.5 可选向量补齐、加密热备份与迁移
```bash
# Tier 1A：调用 OpenAI 兼容 API 批量补齐缺失向量
python -m llm_memory.clients.cli backfill --embed-url https://api.example.com/v1/embeddings --embed-model text-embedding-3-small

# Tier 1B：按需拉起本机 llama-server 补齐 GGUF 向量（跑完立刻退出，空闲 0 显存）
python -m llm_memory.clients.cli backfill --llama-server /path/to/llama-server --model /path/to/embed.gguf

# 加密热备份（支持 Windows DPAPI 或跨平台口令加密，通过环境变量传口令）
python -m llm_memory.clients.cli backup create --out ./backups/vault.llmmem.bak --mode passphrase
python -m llm_memory.clients.cli backup verify ./backups/vault.llmmem.bak
python -m llm_memory.clients.cli backup restore ./backups/vault.llmmem.bak --target ./restored.sqlite3

# 从旧版 v1 SQLite 无损只读迁移
python -m llm_memory.clients.cli migrate --v1-db /path/to/old.sqlite3
```

---

## 3.6 各 Agent 分步配置指南（7 大客户端实测流程）

> 统一前提：先在仓库目录执行 `pip install --no-deps -e .`，启动守护进程并打开 Web 控制台 `http://127.0.0.1:8775/`，在 **「⚡ Agent 挂载」** 为对应客户端签发 Token（可点击「⚡ 一键自动写入配置」自动备份并写入配置文件）。

| 客户端 | 推荐接入方式 | 关键配置步骤（实测验证） |
| :--- | :--- | :--- |
| **Antigravity** | 一体化插件包（自动注入 + MCP） | 将 `plugins/antigravity/synapsevault` 复制到 `~/.gemini/config/plugins/synapsevault`，在插件页启用即可同时生效 `PreInvocation` 每轮自动注入（带同轮去重）、21 工具 MCP 与冲突裁决规则。 |
| **Cursor** | Hook 自动注入 + MCP | 在「⚡ Agent 挂载」选 Cursor 点击一键写入（自动合并 `~/.cursor/mcp.json` 与 `beforeSubmitPrompt` Hook），重启 Cursor 生效。 |
| **Claude Code / Desktop** | Hook 自动注入 + MCP | 在「⚡ Agent 挂载」选 Claude 点击一键写入（合并 `UserPromptSubmit` Hook 与 MCP JSON），重启客户端生效。 |
| **OpenAI Codex** | 标准 MCP (TOML) + 硬触发规则 | 一键写入 `~/.codex/config.toml` 的 `[mcp_servers.synapsevault]`，并将控制台生成的 `AGENTS.md` 硬触发模板（轻调 `memory_index`，约 15 tokens/条）复制到全局或项目 `AGENTS.md`。 |
| **DeepSeek Harness (`dsh`)** | 原生宿主桥接 + MCP | 一键写入 `cordis.patch.yml`（同时支持 Web/Desktop Profile），启用原生 `/api/host-recall/query` 自动注入与标准 MCP。 |
| **WorkBuddy（腾讯）** | 一键写入 `mcp.json` + UI 信任确认 | 1. 在「⚡ Agent 挂载」选 **WorkBuddy（腾讯）**，点「⚡ 一键自动写入配置」（自动备份并写入 `~/.workbuddy/mcp.json`）；<br>2. 打开 WorkBuddy 客户端，进入 **「专家·技能·连接器 → 连接器 → 右上角「自定义连接器」→ MCP 服务管理」**；<br>3. 找到 `llm_memory`，点击蓝色 **「信任」** 按钮（WorkBuddy 安全沙箱要求首次手动确认），绿点亮起并显示 **`21/21 个工具已启用`** 即生效。 |
| **豆包桌面端 (Doubao)** | 自定义连接器 (`STDIO`) | 1. 在「⚡ Agent 挂载」选 **豆包桌面端**，生成专属 Token；<br>2. 打开豆包桌面端进入 **「工作 → 插件 → 右上角「+ 添加」→ 新建自定义连接器」**；<br>3. `服务器名称` 填 `synapsevault`，`传输类型` 选 **`STDIO`**；<br>4. `命令` 填本机 Python 路径（如 `python` 或 `...\python.exe`）；<br>5. `参数` 逐行点 `+ 添加` 填入两行：`-m` 与 `llm_memory.clients.mcp_stdio`；<br>6. `环境变量` 逐行点 `+ 添加` 填入：`LLM_MEMORY_TOKEN = <你的 Token>`，可选加 `LLM_MEMORY_DATA_DIR = <你的数据目录>`（启用停机离线兜底）；<br>7. 点 **「保存」**（提示「连接器已安装」），切回 **「工作 → 本地电脑」** 对话即可调用 21 个 MCP 工具。*(注：豆包本地数据库已加密，历史记忆建议在对话中直接让豆包调用 `memory_capture` 写入。)* |

---

## 3.7 可选本地向量模型（Tier 1B）下载源与 AI 一句话部署

> **说明**：SynapseVault 默认 **Tier 0（纯 SQLite + FTS5 + 双语 MaxSim + MMR，0 显存）** 即可达到 `97.73%` Recall@1 / `100.0%` Recall@5，**无需下载任何模型**。仅当你希望在 **100% 纯离线** 环境下补齐“零词面重叠的跨语种/换词模糊提问”时，才需按需开启 Tier 1B。
> 推荐模型为 **`Qwen3-Embedding-0.6B-Q8_0.gguf`**（约 610 MiB / 639 MB，Apache-2.0，SHA-256：`06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439`）。为保持常规版本 Release 轻量并满足自升级包上限，**常规版本 Release 不附带模型二进制附件**，请通过以下任意源下载：

- **下载源 1（HuggingFace 官方）**：`https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF/resolve/main/Qwen3-Embedding-0.6B-Q8_0.gguf`
- **下载源 2（国内高速镜像 HF-Mirror）**：`https://hf-mirror.com/Qwen/Qwen3-Embedding-0.6B-GGUF/resolve/main/Qwen3-Embedding-0.6B-Q8_0.gguf`
- **下载源 3（GitHub 独立模型 Release 镜像）**：`https://github.com/Krittof/SynapseVault/releases/tag/models-qwen3-embedding-0.6b`
- **命令行一键下载校验**：`python deploy/fetch_local_model.py`（默认按 `hf -> hf-mirror -> github` 顺序自动切换，支持断点续传与 `HTTPS_PROXY`，也可用 `--source hf-mirror` 指定源）。

### AI 一句话部署（直接复制给你的任意编程 Agent）

```text
请帮我为本机 SynapseVault 配置 Tier 1B 本地离线向量检索：运行 python deploy/fetch_local_model.py（若网络慢优先用 --source hf-mirror）下载并校验 Qwen3-Embedding-0.6B-Q8_0.gguf，检查或安装对应系统的 llama.cpp（获取 llama-server 可执行文件路径），然后在 SynapseVault 本地设置中填入 llama-server 与模型路径并执行一次 backfill 向量补齐验证。
```

> 注意：`Qwen3-Embedding-0.6B` 仅用于向量检索，不能用于「LLM 自动整理收件箱」（自动整理请使用 ≥ 7B 本地对话模型或云端低价 API 如 `deepseek-chat`）。

---

## 4. 21 个标准 MCP 工具速查

| 分类 | 工具名 | 用途 | 最低角色要求 |
| :--- | :--- | :--- | :--- |
| **3 层渐进披露（推荐省流）** | `memory_index` | **第 1 层**：返回每条约 15–20 tokens 的极简目录（ID、版本、标题、得分） | `reader` |
| | `memory_timeline` | **第 2 层**：查看某条记忆的同作用域时序邻域与 1-hop 关系边 | `reader` |
| | `memory_get` | **第 3 层**：按选定 ID 批量拉取完整正文、关系与可选修订历史 | `reader` |
| **检索与状态** | `memory_search` | 完整检索（支持 `mmr`、`mmr_lambda`、双时态 `as_of`） | `reader` |
| | `memory_status` | 查看库统计、版本、暂停状态、向量覆盖与内存占用 | `reader` |
| | `memory_traces` | 按客户端、作用域或 `memory_id` 查询持久化召回审计日志 | `reader` |
| **写入与整理** | `memory_capture` | 将原始对话/决策快速投递至 Staging Inbox（默认写入入口） | `contributor` |
| | `memory_consolidate_pull` | 拉取脱敏后的收件箱整理任务包（带 `claim_token`） | `curator` |
| | `memory_consolidate_commit` | 原子提交提炼后的正式记忆、关系边与已处理收件箱 ID | `curator` |
| | `memory_relate` | 在两条活跃记忆之间创建 1-hop 类型关系边 | `curator` |
| **管理员治理** | `memory_add` | 直接写入正式记忆（支持 `source_authority`、`pinned`、`importance`） | `admin` |
| | `memory_correct` | 带 CAS 乐观锁版本号修订记忆并写入 `memory_revisions` | `admin` |
| | `memory_pin` | 置顶/取消红线保障位，或更新 `importance` / `source_authority` | `admin` |
| | `memory_module` | 列出核心 vs 项目/主题模块，或一键 `unmount`/`remount`/`suppress`/`restore`/`forget` | `reader`（list）/`admin`（写） |
| | `memory_reclassify` | 原地迁移/重分类（`scope`/`kind`/`topic`/`authority`）或一键去敏晋升全局 `personal` | `admin` |
| | `memory_batch` | 两阶段大规模批量纠错（`dry_run` → `confirm_token`）、查批次与按 `batch_id` 一键回滚 | `admin` |
| | `memory_suppress` | 软抑制（`suppress`）或恢复（`restore`）单条记忆 | `admin` |
| | `memory_forget` | 永久遗忘并写入防复活墓碑（`curator` 调此工具返回 403） | `admin` |
| | `memory_reviews` | 查看或处理待确认的记忆冲突（`contradicts`）与本机环境配置审核项 | `admin` |
| **向量同步** | `memory_vectors_missing` | 列出某逻辑指纹下缺失向量的活跃记忆 | `curator` |
| | `memory_vectors_upsert` | 批量写入 L2 归一化 float32 向量至 `embedding_cache` | `curator` |

---

## 5. 日常治理与“答错反查”标准操作流程（SOP）

当某次对话中 AI 引用了过时或错误的记忆时，按以下 3 步闭环处理：

1. **精准定位**：查看注入上下文里的 `trace_id` 或 `[#id vN]`，或运行：
   ```bash
   python -m llm_memory.clients.cli traces --client cursor --limit 10
   ```
   确认具体是哪一条 `#id`、哪一个版本、走哪个通道排进了 Top-K。
2. **分情况处置**（在 WebUI **「🧠 记忆库」** 或 CLI/MCP 操作）：
   - **事实更新了**：走 **编辑修订（`correct`）**，保留版本链，旧内容不再召回；
   - **暂时不想生效**：点 **软抑制（`suppress`）**，随时可恢复；
   - **彻底错误/绝不能再出现**：点 **永久遗忘（`forget`）**，写入防复活墓碑，后续只读扫描也不会复活。
3. **防止再漏关键规则**：若某条项目底线规则没召回，直接对其执行 `pin` 置顶，并确保该客户端的注入预算中 `max_guaranteed >= 1`。

---

## 6. 运维与故障排查速查

| 现象 | 排查与解决方法 |
| :--- | :--- |
| 浏览器访问 `http://127.0.0.1:8775/` 失败 | 1. 运行 `curl http://127.0.0.1:8775/v1/health` 确认守护进程存活；<br>2. 检查系统代理是否把 `127.0.0.1` / `localhost` 加入绕过列表；<br>3. 检查是否因端口冲突改用了其他 `--port`。 |
| 守护进程提示 `daemon.lock` 已被占用 | 说明后台已有实例运行，先访问 `/v1/health` 确认；无需重复启动。 |
| 客户端报 `401 Unauthorized` | Token 填错或已被吊销；在 WebUI「🔐 权限与治理」或 CLI `token issue` 重新签发。 |
| 客户端报 `403 client_unmounted` | 在 WebUI「⚡ Agent 挂载」中该客户端的开关被关掉了，重新拨开绿色开关秒恢复。 |
| 想临时暂停全部记忆注入与写入 | 在 WebUI 顶部点全局暂停，或调用 `POST /v1/pause {"paused": true}`；恢复时设为 `false`。 |
| 想把全部记忆迁移到新电脑 | 使用 `backup create --mode passphrase` 生成加密热备份，在新电脑执行 `backup restore` 即可完整还原记忆、版本链、关系、墓碑与审计记录。 |
| 中文 Windows 下 MCP stdio / CLI 返回中文乱码或编码报错 | 已在 `v2.4.1+` 彻底修复：`mcp_stdio` 直接向 `sys.stdout.buffer` 写入 UTF-8 字节，CLI/守护进程启动时强制 UTF-8 `reconfigure`，即使宿主在 `cp936`/GBK 且 `PYTHONUTF8=0` 下也不再乱码。 |

---

## 7. v2.4.1 – v2.5.0 核心升级与实测基准

- **Windows GBK / 非 UTF-8 彻底防乱码（`v2.4.1`）**：`mcp_stdio` 直接向 `sys.stdout.buffer` 写入 UTF-8 字节，CLI 与守护进程入口统一 `reconfigure(encoding="utf-8", errors="replace")`，且自动生成的 stdio 配置模板内置 `"PYTHONUTF8": "1"` 双保险。
- **零哈希向量缓存与延迟精排（`v2.4.1`）**：`VectorCache` 默认启用 `2048` 容量内存 LRU（按 `(memory_id, fp, content_version)` 索引，消除每次读取的 SHA-256 计算），并将 `clause_maxsim_score` 延后至词法初筛后执行。
- **时间意图路由（`v2.5.0`，`temporal_ops.py`）**：自动识别历史/时间类问题（如年份、年月、`when`、时长、`before`/`after`），自动关闭新近度衰减，避免历史事实被时间惩罚压低。
- **自适应向量 RRF 融合与同会话多样性（`v2.5.0`）**：当词法匹配度偏低（`top_lex_msim < 0.35`，如偏好/概念类问句）时自动提高向量语义权重；Top-5 增加同会话前缀限流，防止单一长对话挤占跨会话证据。
- **可选本地 Cross-Encoder 重排与校准拒答闸门（`v2.5.0`）**：通过 `reranker_local.py` 支持本地回环 `llama-server --reranking`（如 `bge-reranker-v2-m3-Q8_0`），配合 `fidelity_gate.py`（说话人归属校验 + 谓词锚点覆盖 + Cross-Encoder 下限）拦截不可回答/诱导问题中的误注入。

### 实测本地零费用基准（`$0` API 成本）

| 权威基准 | 检索引擎配置 | 核心实测结果 |
| :--- | :--- | :--- |
| **ICLR 2025 `LongMemEval-S`（150-QA，`K=5`）** | `ours_tier0`（零模型纯 CPU） | Recall@5 **`88.50%`** · Hit@5 `96.45%` · NDCG@5 `0.8537` |
| **ICLR 2025 `LongMemEval-S`（150-QA，`K=5`）** | `ours_hybrid_rerank`（本地 `Qwen3-Embed-0.6B` + `bge-reranker-v2-m3`） | Recall@5 **`89.95%`** · Hit@5 **`98.58%`** · NDCG@5 **`0.9022`** · 拒答 `_abs` **`66.67%`**（BM25/Dense 为 `0.0%`） |
| **LoCoMo-10 全量原始对话（5,882 轮）** | `v2.5.0` 混合检索 + 本地重排 + 拒答闸门 | 正样本 Hit@1/5/10 **`59.44% / 75.85% / 81.64%`** · Cat 5 误注入 **`56.28%`**（较基线下降 `-39.01 pp`） |
