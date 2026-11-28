# SynapseVault（突触记忆库）

[English](README.md) | **简体中文** | [新手保姆级操作引导](docs/BEGINNER_GUIDE.zh-CN.md) | [Beginner Guide (EN)](docs/BEGINNER_GUIDE.md)

**SynapseVault（突触记忆库）**（`llm-memory-local`）是一个面向多 Agent 编程工作流的**本地优先、纯 Python 3.11+ 标准库、零第三方依赖**统一长期记忆库。

让你在 **Cursor**、**Claude Code**、**OpenAI Codex**、**Antigravity**、**DeepSeek Harness (`dsh`)** 及任意 MCP 客户端之间自由切换，不再反复重复你的个人习惯、项目架构决策和排错结论。

---

## 多档自适应记忆检索（3-Tier Adaptive Retrieval）

内置三档自适应记忆检索架构：默认零门槛开箱即用，也可按需平滑升级到混合语义向量检索：

| 档位 | 模式 | 运行依赖 | 内存 / 显存占用 | 检索策略 | 适用场景 |
| --- | --- | --- | --- | --- | --- |
| **Tier 0（默认）** | 零模型词法 + 关系召回 | 纯 Python 3.11+ 标准库（SQLite WAL + FTS5） | 约 `17–25 MB` 内存 · **`0 MB` 显存** | NFKC + 中文 2-gram + BM25 + 3× 双语 `search_terms` 加权 + 子句 MaxSim + 1-hop 关系扩展 | 日常主力、无独显轻薄本、100% 纯离线隐私环境 |
| **Tier 1A（可选）** | 云端 / 远程向量混合召回 | 任意 OpenAI 兼容 `/v1/embeddings` 接口 | 约 `20–28 MB` 内存 · **`0 MB` 显存** | Tier 0 + 向量余弦召回经 **RRF** 融合 + Query Vector LRU 缓存 + **620–750 ms** 超时竞速降级回 Tier 0 | 模糊语义改写、跨概念联想且不想本机跑模型 |
| **Tier 1B（可选）** | 本机按需 GGUF 向量补齐 | 本机 `llama-server` + `.gguf` 向量模型 | **空闲 `0 MB` 显存**（补齐时拉起，跑完立刻退出） | 离线批量补齐本地向量后，日常以纯离线混合 RRF 检索 | 有本机算力且要求 100% 离线语义召回 |

---

## 记忆算法概要与流程图

### 1. 写入与提炼链路（捕获 → 脱敏 → 整理 → 落盘）

1. **多通道只读捕获**：通过 MCP `memory_capture`、`dsh` 原生桥、手动导入或可选的后台只读增量监听，采集各 Agent 的真实用户发言（绝不改动原软件日志）。
2. **安全拦截与 5 元组幂等**：所有内容先经过疑似密钥/Token 及自定义 `blocked_terms` 过滤，并按 `(scope, source_client, machine, session_ref, event_key)` 幂等去重进入 **收件箱（Staging Inbox）**。
3. **提炼整理与建关系**：在 WebUI 手动入库、交给 `curator` 整理者 Agent，或开启可选的云端/本地 LLM 自动整理器，将杂乱对话提炼为精炼原子记忆（`user_profile` 个人偏好 / `episode` 项目事实 / `transient` 短期备忘），补充中英双语检索词（`search_terms`）并建立 1-hop 类型关系边（`depends_on` / `related` / `supersedes` / `contradicts` / `elaborates`）。
4. **原子存储与防复活**：单文件 SQLite WAL 存储，修订采用乐观锁（CAS）保留完整修订历史，永久遗忘写入防复活墓碑。

### 2. 多档混合召回与排序算法

1. **规范化与寒暄静音**：对纯寒暄（如 `你好` / `thanks`）自动静音（0 噪声注入）；对有效查询执行 NFKC 规范化、中文 2-gram 切分及精确标识符通道提取（端口号、错误码、文件名）。
2. **Tier 0 综合打分**：融合 SQLite FTS5 **BM25**、**3× 双语 `search_terms` 权重**、**子句级 MaxSim 匹配**、**双 Scope 联合召回**（当前项目 `project:<slug>` 享 `1.15×` 加权，同时自动联合 `personal` 个人基线）与 **1-hop 关系扩展**。
3. **Tier 1 并发竞速与 RRF 融合**：开启向量后优先命中内存 **Query Vector LRU 缓存**；实时向量请求与 Tier 0 并发竞速，严格受 **620–750 ms** 熔断保护，通过 **RRF（倒数排名融合）** 合并排序，网络异常或超时瞬间无感降级为 Tier 0。
4. **负控过滤与安全封装**：严格剔除已抑制/已遗忘记忆（泄露率 0%），最终将精简 Top-K 记忆封装进 `<long_term_memory_context>`（显式声明为不可信历史参考数据，防提示词注入）。

```mermaid
flowchart TD
  subgraph Ingest["1. 写入与提炼链路"]
    SRC["多 Agent 对话与本地日志\n(Cursor / Claude / Codex / dsh / Antigravity)"] -->|"MCP / Hook / 严格只读扫描"| POL["密钥与屏蔽词拦截\n+ 5 元组幂等去重"]
    POL --> INBOX["收件箱 Staging Inbox (SQLite)"]
    INBOX -->|"WebUI / 整理者 Agent / 可选 LLM 自动整理"| DISTILL["原子记忆 + 双语 search_terms\n+ 1-hop 类型关系边"]
    DISTILL --> DB[("单文件 SQLite WAL + FTS5\n+ 可选向量缓存")]
  end

  subgraph Recall["2. 多档自适应召回链路"]
    Q["新会话查询\n(MCP / Hook / 宿主自动召回)"] --> ABST{"是否为纯寒暄?"}
    ABST -->|"是"| EMPTY["静音返回空 (0 噪声)"]
    ABST -->|"否"| NORM["NFKC + 中文 2-gram + 标识符通道"]
    NORM --> T0["Tier 0 核心召回\nBM25 + 3x 双语词 + 子句 MaxSim\n+ 双 Scope (项目 1.15x + 个人基线)"]
    NORM --> T1{"已开启 Tier 1A/1B\n向量检索?"}
    T1 -->|"是 (LRU 缓存 + 750ms 竞速)"| VEC["余弦向量检索"]
    T1 -->|"否 / 超时自动降级"| RRF["RRF 融合排序 + 1-hop 关系扩展"]
    T0 --> RRF
    VEC --> RRF
    RRF --> GUARD["剔除已抑制/已遗忘记忆\n封装不可信参考上下文"]
    GUARD --> OUT["注入精简 Top-K 记忆 (平均 ~60 tokens)"]
  end

  DB -.-> T0
  DB -.-> VEC
```

---

## 适用范围与边界说明

### 最适合的使用场景
- **多 AI 助手协同开发**：日常在 Cursor、Claude Code、Codex、Antigravity、DeepSeek Harness 之间切换，希望“一处记住，处处生效”，告别反复交代背景。
- **轻薄本 / 无独显环境**：默认 Tier 0 仅占 `~17–25 MB` 内存、**0 显存**、无需 Docker 或常驻大模型即可获得毫秒级召回。
- **重视隐私与本地可控**：严格仅绑定 `127.0.0.1` 回环地址，数据全部保存在你本机 SQLite 文件中，凭据加密落盘，支持随时一键暂停、吊销与加密热备份。
- **长期工程经验沉淀**：保存个人表达偏好、环境路径约定、端口配置、架构决策和跨项目踩坑结论。

### 不适用场景与边界
- **不适合当作“整仓代码库 / 超大 PDF 文档 RAG”**：本系统面向精炼的个人事实与工程决策（几十到数千条原子记忆），不是用来全文索引十万行源码或几百页原始手册的搜索引擎。
- **当前单机版不直接提供公网多设备云同步**：Track 1 严格限定本机回环运行，绝不暴露公网端口。
- **Tier 0 准确率依赖提炼质量**：经过整理提炼并附带双语 `search_terms` 时，Tier 0 即可达到 `97.7%–100%` 召回率；如果直接将未经整理的原始长对话入库，建议配合 **LLM 自动整理器** 或开启 **Tier 1A/1B 混合向量检索**。

---

## 核心实测效果（Tier 0 零模型模式 · 0 显存）

在本机真实 4 大 Agent 会话与 44 题中英双语评测集上的量化结果：

| 评测维度 | 对比基线 | SynapseVault（Tier 0）实测 | 实际收益 |
| --- | --- | --- | --- |
| **省 Token**（本机 4 个真实会话） | 仅用户发言 `27,502 tokens`（原始完整日志 `175 万 tokens`） | 每次 Top-3 精准注入平均仅 **`59.6 tokens`**（最高 `97`） | **节省 99.78% Token（压缩 461×）** |
| **加快速度** | 扫盘 40 个本机原始日志 `233.2 ms` | 内核 P95 **`4.94 ms`**（1,000 条规模 P50 **`6.34 ms`**） | **快 47×**（千条规模仍快 **37×**） |
| **真实场景准确度**（本机 12 题） | 无记忆 `0%` · 普通关键词搜索 `58.3%` | **Recall@1 = `100.0%`**（12/12，MRR `1.000`） | 相对普通搜索 **+41.7 个百分点** |
| **双语抗干扰准确度**（44 题 + 千条噪声） | 普通搜索 `63.6%` R@1 / `68.2%` R@5 | **`97.7%` R@1 / `100.0%` R@5**，误泄率 **`0%`** | **+34.1 pp R@1 / +31.8 pp R@5** |
| **空载资源占用** | 常驻向量库 / 嵌入模型容器 | **约 `17–25 MB` 内存 · `0 MB` 显存** | 纯标准库 SQLite WAL + FTS5 |

---

## 核心特性

- **全 Agent 支持三种接入模式（自由选择）**：
  - **方式 A（每轮全自动注入）**：`dsh` 原生宿主桥；Claude Code (`UserPromptSubmit`)、Cursor (`beforeSubmitPrompt`) 及通用客户端直接调用内置 fail-closed `hook-inject` 命令。
  - **方式 B（标准 MCP 工具）**：12 工具标准 MCP stdio 服务，按需查询、捕获草稿、整理入库与建立关联。
  - **方式 A + B 同时启用**：每轮自动带入记忆 + 完整 MCP 工具能力。
- **严格只读的跨平台历史会话扫描**：自动适配 Windows / macOS / Linux 标准路径与环境变量，按 Agent 归类（默认收起，支持勾选全部或单条挑选），支持 Antigravity、Codex、dsh（多帧 `.jsonl.zstd` + `projcache`）、Cursor（`agent-transcripts/*.jsonl` + 零锁只读 `state.vscdb`）、Claude Code 以及自定义扫描目录，绝不改动原软件文件。
- **可选全自动闭环（默认关闭、零后台开销）**：开启后定期只读追踪已挂载 Agent 的新增对话进入收件箱，并调用任意 OpenAI 兼容 LLM API 自动提炼为高质量记忆与双语检索词。
- **零 CDN 中文/英文控制台**：内置 Agent 快捷挂载、记忆库检索修订、动态主题、收件箱整理、2D 关系图谱与 4 步交互新手引导。

---

## 3 步快速开始

> 第一次接触 MCP 或本地记忆库？强烈推荐直接看 **[新手保姆级操作引导](docs/BEGINNER_GUIDE.zh-CN.md)**。

```bash
# 第 1 步：克隆并启动本地守护进程（需要 Python 3.11+，无需 pip install）
git clone https://github.com/Krittof/SynapseVault.git
cd SynapseVault
python -m llm_memory.clients.cli daemon --port 8775

# 第 2 步：另开终端获取本机管理员 Token
python -m llm_memory.clients.cli token bootstrap
```

**第 3 步**：浏览器打开 **`http://127.0.0.1:8775/`** 粘贴 `lm2_...` 令牌登录，在 **「Agent 挂载」** 选好接入模式（方式 A / 方式 B / A+B）后点 **「一键接入」** 复制配置即可。

---

## 让 AI Agent 一键自动部署与挂载的提示词

不想自己手动敲命令和改配置文件？直接把下面这段提示词复制发给你的 **Cursor / Claude Code / Codex / Antigravity / DeepSeek Harness (`dsh`)**，让它帮你完成部署、验证和挂载：

````markdown
请帮我在本机部署并挂载 SynapseVault（https://github.com/Krittof/SynapseVault），严格按以下步骤执行：

1. **检查环境**：确认本机 Python >= 3.11（`python --version` 或 `python3 --version`），并记录该 Python 可执行文件的**绝对路径**。
2. **拉取并自检**：将 `https://github.com/Krittof/SynapseVault.git` 克隆到一个独立项目目录（不要散落在系统目录），运行 `python -m unittest discover -s tests/v2 -v` 确认全部测试通过。
3. **启动本地回环服务**：先检查 `http://127.0.0.1:8775/v1/health` 是否已在运行；若未运行，启动本地守护进程（`python -m llm_memory.clients.cli daemon --port 8775`），并询问我是否需要用 `deploy/install.ps1`（Windows）或 `deploy/install.sh`（Linux/macOS）注册开机静默自启。
4. **签发最小权限令牌**：为当前客户端签发专用 Scoped Token（`python -m llm_memory.clients.cli token issue --role contributor --client <当前客户端名> --machine local --scopes "*"`；若是 `dsh` 方式 A 则加 `--allow-dsh-host`）。注意不要在总结输出中明文泄露密钥。
5. **无损合并挂载配置**：修改客户端配置文件前**先自动备份原文件**，务必采用**合并（merge）而非覆盖**（绝不能清掉我原有的其他 MCP 工具或配置），且 `command` 与 `PYTHONPATH` 均填写**绝对路径**：
   - 先询问我选择哪种接入模式：**方式 A**（每轮自动注入：`hook-inject` / `dsh` 宿主桥）、**方式 B**（标准 MCP 工具 `llm_memory.clients.mcp_stdio`）或 **方式 A + B 同时启用（推荐）**；
   - 经我确认后，将配套的自动召回/捕获规则追加到对应规则文件（`AGENTS.md` / `CLAUDE.md` / `.cursor/rules/llm-memory.mdc` / 全局规则）。
6. **连通性验证与交付**：验证 `/v1/health` 及 `hook-inject` 或 `memory_status` 正常返回，告诉我 WebUI 地址（`http://127.0.0.1:8775/`）以及获取管理员登录令牌的命令（`python -m llm_memory.clients.cli token bootstrap`）。全程严禁修改或删除我原有的任何历史会话日志。
````

### 常见部署卡点与解决办法

| 卡点 / 报错现象 | 常见原因 | 解决办法 |
| --- | --- | --- |
| 启动 MCP / Hook 报 `No module named llm_memory` | IDE 拉起子进程时工作目录不在仓库根路径，缺少 `PYTHONPATH`。 | 在配置的 `env` 里填写仓库根目录的**绝对路径** `PYTHONPATH`，或在仓库内执行一次 `pip install --no-deps -e .`。 |
| 报找不到 `python` 或命中了旧版 Python（< 3.11） | 图形界面 IDE 子进程常常不继承终端的 `PATH` / conda / pyenv。 | `command` 务必填写 Python 3.11+ 可执行文件的**完整绝对路径**（WebUI 模板会自动帮你填好）。 |
| 启动守护进程报 `Another llm-memory daemon instance is already running` 或端口被占用 | 已有实例持有 `daemon.lock`，或 `8775` 被其他程序占用。 | 先访问 `http://127.0.0.1:8775/v1/health` 确认是否已启动；若端口冲突，改用 `--port 8776` 并同步修改客户端 `--origin`。 |
| 报 `HTTP 401 Unauthorized` 或 `HTTP 403 client_unmounted` | 令牌填错/已吊销，或在 WebUI 中把该 Agent 开关暂时关掉了。 | `401` 需重新签发并粘贴有效 Token；`403 client_unmounted` 只需去 WebUI「Agent 挂载」把绿色开关重新拨开即可秒恢复。 |
| Windows 执行 `.\deploy\install.ps1` 被拦截（`ExecutionPolicy`） | Windows 默认禁止运行未签名 PowerShell 脚本。 | 改用：`powershell -ExecutionPolicy Bypass -File .\deploy\install.ps1 -Port 8775 -RegisterTask`。 |
| Linux / macOS 执行 `deploy/install.sh` 报 `Permission denied` | 下载或检出后缺少可执行权限。 | 先执行 `chmod +x ./deploy/install.sh`，再运行 `./deploy/install.sh --port 8775 --register-service`。 |
| 挂载后发现原来配好的其他 MCP 工具消失了 | Agent 编辑 `mcp.json` / `settings.json` / `config.toml` 时直接整文件覆盖。 | 从 `.bak` 备份恢复，只将 `llm-memory-local` 这一项合并进原有 `mcpServers` / `hooks` 节点。 |
| 未装 `zstandard` 时读取 `dsh` 的 `.jsonl.zstd` 历史较精简 | 核心保持纯 Python 标准库，无 `zstandard` 时自动回退只读 `session_projcache/*.json`。 | 可选安装 `pip install zstandard`（或升级至 Python 3.14+ 自带 `compression.zstd`）以流式读取完整多帧 `.zstd` 日志。 |

---

## 跨系统兼容性

| 操作系统 | 核心守护进程 | 凭据保护 | 开机自启脚本 | 实测状态 |
| --- | --- | --- | --- | --- |
| **Windows 10 / 11** | Python 3.11+ 标准库，`msvcrt` 锁 | Windows DPAPI (`.dpapi`) | `.\deploy\install.ps1 -Port 8775 -RegisterTask`（无弹窗） | 全套 36 项测试通过 |
| **Linux (Ubuntu / Debian 等)** | Python 3.11+ 标准库，`fcntl` 锁 | `0600` 原子写入权限 | `./deploy/install.sh --port 8775 --register-service` (`systemd --user`) | WSL2 Ubuntu 24.04 全套 36 项测试通过 |
| **macOS (Apple Silicon / Intel)** | Python 3.11+ 标准库，`fcntl` 锁 | `0600` 原子写入权限 | `./deploy/install.sh --port 8775 --register-service` (`launchd`) | POSIX 路径、`launchd` 模板与脚本语法验证通过 |

---

## 后续更新规划

- **用户自建分离式多仓库（Detached Multi-Vault + 指定 Agent 独占白名单）**：支持在任意路径自建多个物理隔离的 SQLite 记忆库，单独指定“某记忆库只给哪几个 Agent 使用”以及“某记忆库严格离线禁止云端外发”。详见 [docs/ROADMAP_MULTI_VAULT.md](docs/ROADMAP_MULTI_VAULT.md)。

## 安全说明与贡献

- 安全架构与漏洞反馈：[SECURITY.md](SECURITY.md)
- 架构红线与开发指南：[CONTRIBUTING.md](CONTRIBUTING.md)
- 开源协议：[MIT](LICENSE)
