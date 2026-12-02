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

### 2. 多档自适应召回、MMR 去冗余、保障位与审计链路（v1.1）

1. **规范化与寒暄静音**：对纯寒暄（如 `你好` / `thanks`）自动静音（0 噪声注入）；对有效查询执行 NFKC 规范化、中文 2-gram 切分及精确标识符通道提取（端口号、错误码、文件名）。
2. **Tier 0 打分 + 双时态与温和衰减**：融合 SQLite FTS5 **BM25**、**3× 双语 `search_terms` 权重**、**子句级 MaxSim**、**双 Scope 联合召回**（当前项目 `project:<slug>` 享 `1.15×` 加权，同时联合 `personal` 个人基线）、**双时态 `as_of` 时间点过滤**，以及温和的 **时间衰减 × 访问强化**（`pinned` / `persona` / `user_profile` 豁免衰减）。
3. **Tier 1 并发竞速与 RRF 融合**：开启向量后优先命中内存 **Query Vector LRU 缓存**；实时向量请求与 Tier 0 并发竞速，严格受 **620–750 ms** 熔断保护，通过 **RRF（倒数排名融合）** 合并排序，网络异常或超时瞬间无感降级为 Tier 0。
4. **MMR 多样性重排与红线保障位**：候选池经过可插拔 **MMR（`DiversityReranker`，默认 `λ=0.72`）** 去冗余重排，防止 Top-3 极窄预算下近义条目扎堆挤掉并列事实；同时为显式 `pinned` 项目/全局红线保留独立**保障位**（`[PINNED #id vN ...]`），确保底线规则永不被挤出。
5. **持久化召回审计与安全封装**：每次召回自动写入 SQLite **`recall_traces`**（记录 `trace_id`、客户端、作用域、返回 `#id vN`、通道得分、MMR/保障位状态与降级原因），并在注入文本中透传 `trace_id` 与 `[#id vN @machine/client]` 溯源锚点。已抑制/已遗忘记忆严格隔离（泄露率 `0%`）。

```mermaid
flowchart TD
  subgraph Ingest["1. 写入与提炼链路"]
    SRC["多 Agent 对话与本地日志\n(Cursor / Claude / Codex / dsh / Antigravity)"] -->|"MCP / Hook / 严格只读扫描"| POL["密钥与屏蔽词拦截\n+ 5 元组幂等去重"]
    POL --> INBOX["收件箱 Staging Inbox (SQLite)"]
    INBOX -->|"WebUI / 整理者 Agent / 可选 LLM 自动整理"| DISTILL["原子记忆 + 双语 search_terms\n+ 1-hop 类型关系边 + 版本链"]
    DISTILL --> DB[("单文件 SQLite WAL + FTS5\n+ 召回审计表 + 可选向量缓存")]
  end

  subgraph Recall["2. 多档自适应召回与审计链路 (v1.1)"]
    Q["新会话查询\n(16 工具 MCP / Hook / 宿主召回)"] --> ABST{"是否为纯寒暄?"}
    ABST -->|"是"| EMPTY["静音返回空 (0 噪声)"]
    ABST -->|"否"| NORM["NFKC + 中文 2-gram + 标识符通道\n+ 双时态 as_of 有效期窗口"]
    NORM --> T0["Tier 0 核心召回\nBM25 + 3x 双语词 + 子句 MaxSim\n+ 双 Scope + 衰减/访问强化"]
    NORM --> T1{"已开启 Tier 1A/1B\n向量检索?"}
    T1 -->|"是 (LRU 缓存 + 750ms 竞速)"| VEC["余弦向量检索"]
    T1 -->|"否 / 超时自动降级"| RRF["RRF 融合 -> MMR 多样性重排\n+ 1-hop 关系扩展"]
    T0 --> RRF
    VEC --> RRF
    RRF --> GUARD["合并 Pinned 保障位 · 剔除抑制/遗忘\n写入 recall_traces 审计表"]
    GUARD --> OUT["注入可溯源精简上下文\n(trace_id + #id vN @machine/client)"]
  end

  DB -.-> T0
  DB -.-> VEC
  GUARD -.-> DB
```

---

## 优势区间与诚实定位

没有任何一套记忆系统能在所有场景通吃。SynapseVault 刻意瞄准了一块清晰、高频的**核心优势区间**，同时也坦诚列出哪些重型或异构场景更适合其他方案：

### SynapseVault 的核心优势区间（在哪里最能打）

| 维度 | SynapseVault v1.1 优势区间 | 实际工程收益 |
| --- | --- | --- |
| **跨多工具本地中枢** | 一套本地库统一联通 **Cursor、Claude Code、Codex、Antigravity、DeepSeek Harness (`dsh`) 及任意 MCP 客户端** | 告别每个 IDE 各维护一份碎片规则；**严格只读**扫描各软件历史，绝不改动原文件。 |
| **零运维超轻资源** | 纯 Python 3.11+ 标准库（`~17–25 MB` 内存、**`0 MB` 显存**、零 Docker / Postgres / Neo4j） | 轻薄本、无独显办公机、离线内网均可 1 分钟开箱即用。 |
| **强治理与全链路可审计** | 版本链（`memory_revisions`）、CAS 乐观锁、防复活墓碑、4 级 RBAC `scoped_tokens`、持久化 **`recall_traces`** 与 `[#id vN]` 逐条溯源 | 哪次注入出了错，可按 `trace_id` 或 `memory_id` 精准反查具体版本与得分，一键修订、抑制或写墓碑。 |
| **极窄预算下的召回质量** | **MMR 多样性重排** + **Pinned 红线保障位** + **MCP 3 层渐进披露**（`memory_index` → `memory_timeline` → `memory_get`） | 每轮被动注入压在 3–4 条时既不丢并列事实、也不漏项目红线；主动深挖同样极致省 Token。 |
| **模块化与平滑升级潜能** | 严格四层单向依赖 DAG + **8 个可热插拔 Layer 0 `Protocol` 协议槽** + AST 守卫单模块 `<= 550` 行上限 | 未来替换自定义重排器（`DiversityReranker`）、外部审计接收器（`RecallTraceStore`）、向量后端或导出器（`MemoryExporter`）均无需动核心逻辑。 |
| **规模甜蜜区** | 单库 **几十条到约 10,000 条** 经提炼的原子事实、个人偏好、项目规则与排错决策 | Tier 0 保持毫秒级响应且无索引膨胀。 |

### 非优势区间与诚实边界（哪些场景选别的更合适）

| 场景 / 需求 | 更适合的技术路线与代表项目 | SynapseVault 的立场 |
| --- | --- | --- |
| **整仓十万行源码 / 几百页原始 PDF 全文 RAG** | 专用代码索引 / 文档 RAG 引擎 | 本库面向高信噪比原子记忆与决策，不替代整仓源码搜索引擎。 |
| **百万级实体企业级时序知识图谱** | 独立数据库/图库架构（**Zep / Graphiti**、**Hindsight**、**Mem0** 集群版） | 为守住单文件零运维定位，刻意不引入 Neo4j / Postgres / Docker。 |
| **自带 Agent 运行时的自治记忆 OS** | 强绑定运行时框架（**Letta / MemGPT**） | 本库定位为工具无关的外部记忆中枢（MCP + Hook），不接管你的 Agent 主循环。 |
| **以 Obsidian 手写编辑为主的知识库** | 文件优先 Markdown 方案（**Basic Memory**、**ByteRover**） | 本库以 SQLite 为唯一事务真相源；需要人工通读或 Git diff 时，使用内置 `synapsevault export-md` 一键导出只读 Markdown 镜像即可。 |
| **公网多设备云同步** | 云端托管记忆 API（**Supermemory**、**Mem0 Cloud**） | Track 1 严格仅绑定 `127.0.0.1` 回环地址；未来多端同步通过已预留的 `SyncTransport` 协议槽在 Track 2 扩展。 |

---

## 核心实测效果（双基线透明评测）

为了避免“只跟低基线比”，我们将 **结构化检索消融对照**（同库对比不同结构化召回策略）与 **原始长历史冷启动对比** 分开呈现，所有结果均可一条命令本地复现。

### 1. 结构化检索消融对照（`python -m eval.benchmark_ablation` · v1.1）

在包含「3 倍近义重复簇 + 独立并列事实 + 项目 Pinned 红线 + 双时态覆盖」的复合评测集上实测：

| 召回策略 | 并列多事实覆盖率 | 红线保障位命中率 | 双时态 `as_of` 准确率 | 平均注入 Token | 召回审计覆盖 | P95 延迟 |
| --- | --- | --- | --- | --- | --- | --- |
| `Top-10` 未去冗余词法检索 | `100.0%` | `16.7%` | — | `184.0` | `0.0%` | `5.52 ms` |
| `Top-3` 纯近邻（无 MMR、无保障位） | `50.0%` *(近邻扎堆挤掉并列事实)* | `0.0%` | — | `72.8` | `0.0%` | `4.32 ms` |
| `Top-3` 纯 MMR（`λ=0.65`） | **`100.0%`**（**+50.0 pp**） | — | — | 约 `73` | — | `< 6 ms` |
| **SynapseVault v1.1** *(1 红线保障 + 3 MMR + `recall_traces`)* | **`100.0%`**（比 Top-3 **+50.0 pp**） | **`100.0%`** | **`100.0%`** | **`100.5`**（相对 Top-10 再省 **45.4%**） | **`100.0%`** | **`15.02 ms`** *(含 SQLite 审计落盘)* |

### 2. 双语抗干扰与原始历史压缩对比（`python -m eval.benchmark_v2` · Tier 0 · 0 显存）

| 评测维度 | 对比基线 | SynapseVault（Tier 0）实测 | 实际收益 |
| --- | --- | --- | --- |
| **相对原始全量历史的 Token 压缩** *(4 个真实会话)* | 仅用户发言 `27,502 tokens`（完整原始日志 `175 万 tokens`） | 每次 Top-3 精准注入平均仅 **`59.6 tokens`**（最高 `97`） | **相对全量重读省 99.78%（压缩 461×）** |
| **加快速度** | 扫盘 40 个本机原始日志 `233.2 ms` | 内核 P95 **`4.93 ms`**（1,000 条规模 P50 **`6.34 ms`**） | **快 47×**（千条规模仍快 **37×**） |
| **真实场景准确度** *(本机 12 题)* | 无记忆 `0%` · 普通关键词搜索 `58.3%` | **Recall@1 = `100.0%`**（12/12，MRR `1.000`） | 相对普通搜索 **+41.7 个百分点** |
| **双语抗干扰准确度** *(44 题 + 千条噪声)* | 普通搜索 `63.6%` R@1 / `68.2%` R@5 | **`97.73%` R@1 / `100.0%` R@5**，误泄率 **`0%`** | **+34.1 pp R@1 / +31.8 pp R@5** |
| **空载资源占用** | 常驻向量库 / 嵌入模型容器 | **约 `17–25 MB` 内存 · `0 MB` 显存** | 纯标准库 SQLite WAL + FTS5 |

---

## 核心特性

- **全 Agent 支持三种接入模式（自由选择）**：
  - **方式 A（每轮全自动注入）**：`dsh` 原生宿主桥；Claude Code (`UserPromptSubmit`)、Cursor (`beforeSubmitPrompt`) 及通用客户端调用内置 fail-closed `hook-inject` —— 现已自动透传 `trace_id`、`[PINNED #id vN ...]` 红线保障位与 `[#id vN @machine/client]` 溯源标签。
  - **方式 B（标准 MCP 工具 · 16 工具）**：纯标准库 MCP stdio 服务，除读写/整理/关联/向量工具外，新增 **3 层渐进披露**（`memory_index` / `memory_timeline` / `memory_get`）与 **`memory_traces`** 召回审计查询。
  - **方式 A + B 同时启用**：每轮自动带入记忆 + 完整 MCP 工具与渐进深挖能力。
- **可自定义记忆注入预算（省流 / 均衡 / 深度 / 自定义）**：支持在 WebUI 设置页、HTTP `/v1/config/recall-budget` 或 CLI（`synapsevault budget set --preset deep --client claude-code`）动态调整注入条数（`1~15` 条）、红线保障位（`0~5` 条）、字符上限（`240~8000` 字）与 MMR `λ`，支持全局默认 + 单客户端独立覆盖，改完即时生效无需重启客户端。
- **严格只读的跨平台历史会话扫描**：自动适配 Windows / macOS / Linux 标准路径与环境变量，按 Agent 归类（默认收起，支持勾选全部或单条挑选），支持 Antigravity、Codex、dsh（多帧 `.jsonl.zstd` + `projcache`）、Cursor（`agent-transcripts/*.jsonl` + 零锁只读 `state.vscdb`）、Claude Code 以及自定义扫描目录，绝不改动原软件文件。
- **可审计治理与只读 Markdown 镜像**：完整 `memory_revisions` 版本链、防复活墓碑、4 级 RBAC `scoped_tokens`、持久化 `recall_traces`（`synapsevault traces`）、红线置顶（`synapsevault pin <id>`），以及一键导出 Git-diff 友好的只读 Markdown 目录树（`synapsevault export-md --out ./mirror`）。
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

## 自定义记忆注入预算（按需平衡 Token 消耗与召回深度）

SynapseVault **并非固定只注入 3 条**。你可以随时按全局或按单个 Agent 客户端动态调节注入量，**改完即刻生效，无需重启或修改客户端 Hook 配置**：

| 档位预设 | 注入条数 (`limit`) | 红线保障位 | 字符上限 (`max_chars`) | MMR `λ` | 适用场景 |
| --- | :---: | :---: | :---: | :---: | --- |
| **`lean`（省流档）** | `3` 条 | `1` 条 | `900` 字 | `0.65` | 极致省 Token（约 60~80 tokens/轮） |
| **`balanced`（均衡默认）** | `4` 条 | `1` 条 | `1400` 字 | `0.72` | 日常多 Agent 协同主力（约 100~130 tokens/轮） |
| **`deep`（深度召回）** | `8` 条 | `2` 条 | `3200` 字 | `0.78` | 复杂跨模块重构、需要更全面上下文 |
| **`custom`（完全自定义）** | `1~15` 条 | `0~5` 条 | `240~8000` 字 | `0.05~1.0` | 按任务或客户端精细自定义 |

```bash
# 1. 全局切到省流档（3 条 / 900 字）或深度档（8 条 / 3200 字）
python -m llm_memory.clients.cli budget set --preset lean
python -m llm_memory.clients.cli budget set --preset deep

# 2. 按客户端分别配预算（Cursor 省流 3 条，Claude Code 深度 10 条）
python -m llm_memory.clients.cli budget set --client cursor --preset lean
python -m llm_memory.clients.cli budget set --client claude-code --limit 10 --guaranteed 2 --max-chars 4000

# 3. 查看当前全局与分客户端预算配置
python -m llm_memory.clients.cli budget show
```

- **WebUI 实时切换**：打开 **`http://127.0.0.1:8775/` → 设置页 → 自定义记忆注入预算**，可一键切 3 档、手动填参数查看预计 Token 消耗，或单独增删某个客户端的专属覆盖。
- **优先级规则**：`单次请求显式传参` > `单客户端专属覆盖` > `全局默认预算`（`dsh` 原生宿主桥为兼容冻结的 Node 适配器，条数在 `1~5` 条内可调）。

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
| **Windows 10 / 11** | Python 3.11+ 标准库，`msvcrt` 锁 | Windows DPAPI (`.dpapi`) | `.\deploy\install.ps1 -Port 8775 -RegisterTask`（无弹窗） | 全套 44 项测试通过 |
| **Linux (Ubuntu / Debian 等)** | Python 3.11+ 标准库，`fcntl` 锁 | `0600` 原子写入权限 | `./deploy/install.sh --port 8775 --register-service` (`systemd --user`) | 全套 44 项测试通过（GitHub CI & WSL2） |
| **macOS (Apple Silicon / Intel)** | Python 3.11+ 标准库，`fcntl` 锁 | `0600` 原子写入权限 | `./deploy/install.sh --port 8775 --register-service` (`launchd`) | 全套 44 项测试通过（GitHub CI） |

---

## 后续更新规划

- **用户自建分离式多仓库（Detached Multi-Vault + 指定 Agent 独占白名单）**：支持在任意路径自建多个物理隔离的 SQLite 记忆库，单独指定“某记忆库只给哪几个 Agent 使用”以及“某记忆库严格离线禁止云端外发”。详见 [docs/ROADMAP_MULTI_VAULT.md](docs/ROADMAP_MULTI_VAULT.md)。

## 安全说明与贡献

- 安全架构与漏洞反馈：[SECURITY.md](SECURITY.md)
- 架构红线与开发指南：[CONTRIBUTING.md](CONTRIBUTING.md)
- 开源协议：[MIT](LICENSE)
