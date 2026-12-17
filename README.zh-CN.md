# SynapseVault（突触记忆库）

[English](README.md) | **简体中文** | [版本更新日志 (v2.5.0)](CHANGELOG.md) | [新手保姆级操作引导](docs/BEGINNER_GUIDE.zh-CN.md) | [完整操作手册](docs/USER_MANUAL.zh-CN.md) | [User Manual (EN)](docs/USER_MANUAL.md)

**SynapseVault（突触记忆库）**（`llm-memory-local`）是一个面向多 Agent 编程工作流的**超越传统纯向量 RAG、本地优先、纯 Python 3.11+ 标准库、零第三方依赖**的结构化统一长期记忆中枢。

让你在 **Cursor**、**Claude Code**、**OpenAI Codex**、**Antigravity**、**DeepSeek Harness (`dsh`)**、**WorkBuddy（腾讯）**、**豆包桌面端 (Doubao)** 及任意 MCP 客户端之间自由切换，不再反复重复你的个人习惯、项目架构决策和排错结论。

如果 SynapseVault 对你有帮助，欢迎[通过爱发电支持项目的持续开发和维护](https://afdian.com/a/synapsevault)。

> [!IMPORTANT]
> **守护进程常驻与 Direct-DB 离线兜底（`v2.2.0`）**：`v2.2.0` 起，MCP (`mcp_stdio`) 与 Hook (`hook_inject`) 在配置了 `LLM_MEMORY_DATA_DIR` / `--data-dir` 时，若本地守护进程未运行会**自动降级直连本地 SQLite 离线兜底**。但仍强烈建议在 Web 控制台登录弹窗或 **「设置 → 开机自启与后台常驻」** 中一键开启**开机后台自启**（免管理员权限、无黑框、仅占 `~17–25 MB` 内存、0 显存），以保持 Web 控制台、定时 LLM 自动整理与毫秒级热召回始终在线。

### 7 大预设 + 任意自定义 MCP 客户端接入对照（`v2.3.3`）

| 客户端 | 首轮 & 每轮自动注入 | 21 工具标准 MCP | 只读历史扫描 / 自动监听 | 接入要点（详参[操作手册 §3.6](docs/USER_MANUAL.zh-CN.md#36-各-agent-分步配置指南7-大客户端实测流程)） |
| :--- | :--- | :---: | :---: | :--- |
| **Antigravity** | **支持** — 内置插件包 [`plugins/antigravity/synapsevault`](plugins/antigravity/synapsevault)（`PreInvocation` 钩子 + 同轮去重） | 支持 | 支持 | 复制插件目录到 `~/.gemini/config/plugins/synapsevault`，并在「自定义 → 插件」中**手动启用一次** |
| **Claude Code** | **支持** — `UserPromptSubmit` Hook（`hook-inject --format claude-json`） | 支持 | 支持 | 控制台一键写入 MCP（同时覆盖 CLI 与 Desktop）+ Hook，重启一次即可 |
| **Cursor** | **支持** — `beforeSubmitPrompt` Hook（`hook-inject --format cursor-json`） | 支持 | 支持 | 控制台选「方式 A+B」一键同步写入 `~/.cursor/mcp.json` + `hooks.json`，重启一次即可 |
| **DeepSeek Harness (`dsh`)** | **支持** — 原生 `dsh-memory-recall` 宿主桥接（`/api/host-recall/query`） | 支持 | 支持 | 控制台一键写入 `cordis.patch.yml`（同步覆盖 `web` + `desktop` profile），重启 Host 一次即可 |
| **OpenAI Codex** | **规则驱动** *（暂无原生逐轮 Hook）* — 控制台提供硬触发 `AGENTS.md` 模板（轻调 `memory_index` ~15 Token/条） | 支持 | 支持 *（自动监听兜底）* | 一键写入 `~/.codex/config.toml` + 复制规则模板 |
| **WorkBuddy（腾讯）** | **MCP 按需主动调用** | 支持 | 支持 | 控制台一键写入 `~/.workbuddy/mcp.json`，在 WorkBuddy「自定义连接器」点一次 **「信任」** 即启用 `21/21` 工具 |
| **豆包桌面端 (Doubao)** | **MCP 按需主动调用** | 支持 | 对话内 `memory_capture` | 在豆包「工作 → 插件 → `+ 添加` → 新建自定义连接器 (`STDIO`)」填入命令/参数/Token 保存即可 |
| **其他任意 MCP 客户端** *（Trae / Qoder / MiniMax-Code / DuMate / 千问办公 / Windsurf / Kiro…）* | **Hook / 规则自适配**（Block 2 云端安全 AI 自配置） | 支持 | `memory_capture` + 可选本地日志目录 | 控制台点 **`+ 添加其他 MCP 客户端`** → 复制 Block 1 纯 JSON 粘贴（或点「✨ AI 一句话部署（无密钥）」发给你的编程 AI 助手写好结构再填密钥）→ 重启一次即可 |

> [!NOTE]
> **首次启用插件 / 连接器与永久常驻说明**：SynapseVault 是独立本地服务，不会入侵未接入的客户端，因此**每个客户端需首次接入一次**（写入/粘贴配置并重启；其中 **Antigravity** 需在插件页首次点一次「启用」，**WorkBuddy** 需在自定义连接器首次点一次「信任」）。配合开启守护进程开机自启（`python -m llm_memory.clients.cli autostart enable`），**首次启用后即永久保持打开**，后续开关机与重启客户端会自动握手变为 **`● 已生效`**（`v2.3.2+`），无需反复手动打开或发对话测试。

- **Antigravity 一体化插件包**：执行 `pip install --no-deps -e .` 后，将 `plugins/antigravity/synapsevault` 复制到 `~/.gemini/config/plugins/synapsevault`，在插件页一键启停即可同时生效自动注入 Hook、MCP 与规则。
- **0-Token 反思体检、滚动接力与单源 Playbook 继承（`v2.3.0`）**：
  - 「📥 收件箱与整理」内置 **「🌙 反思体检与去重（0-Token 确定性）」** 卡片（及 CLI `synapsevault reflect`），支持极性+标识符双门控去重/冲突分流、过期 `transient` 安全清理与 `reflect_apply` 一键原子回滚；冲突裁决弹窗新增「两方都不要」与「一键全拒绝」。
  - 支持 **项目/全局公平保障位**（`balanced` 档默认 `5` 条 / `2` 保障位 + 空槽互借）、**新会话首轮 72h 门控滚动 `handoff` 顺延**（`synapsevault handoff` / `POST /v1/handoff`）以及 **单源 Playbook 自动截断 `memory_get(#id)` 展开提示**。
- **Web 控制台侧边栏优化（`v2.2.0`）**：左侧导航栏支持实时显示记忆库/收件箱计数角标、底部版本号与离线兜底状态，以及一键折叠/展开（`« 收起侧栏` / `»`，持久化到 `localStorage`）。
- **自动检查更新与备份升级（`v2.1+`）**：服务启动及每 24 小时匿名检查 GitHub Release（可在设置关闭或设 `SYNAPSEVAULT_DISABLE_UPDATE_CHECK=1`），支持预检后一键备份升级并自动重启，失败自动回滚。
- **可选本地向量模型（Tier 1B — 仅附链接与 AI 一句话部署，常规 Release 不附带模型附件）**：
  - 推荐模型：`Qwen3-Embedding-0.6B-Q8_0.gguf`（约 610 MiB，Apache-2.0，SHA-256 `06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439`），仅用于纯离线跨语种语义补盲（默认 Tier 0 无需下载）。
  - 直接下载源：[HuggingFace 官方](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF/resolve/main/Qwen3-Embedding-0.6B-Q8_0.gguf) ｜ [HF-Mirror 国内高速镜像](https://hf-mirror.com/Qwen/Qwen3-Embedding-0.6B-GGUF/resolve/main/Qwen3-Embedding-0.6B-Q8_0.gguf) ｜ [GitHub 独立模型 Release](https://github.com/Krittof/SynapseVault/releases/tag/models-qwen3-embedding-0.6b)，或运行 `python deploy/fetch_local_model.py`（支持 `--source hf|hf-mirror|github` 与断点续传）。
  - **AI 一句话部署**（复制给任意编程 Agent 即可全自动完成）：
    > `请帮我为本机 SynapseVault 配置 Tier 1B 本地离线向量检索：运行 python deploy/fetch_local_model.py（网络慢时用 --source hf-mirror）下载并校验 Qwen3-Embedding-0.6B-Q8_0.gguf，安装或定位 llama.cpp 的 llama-server，把两者路径写入 SynapseVault 的 Tier 1B 设置并执行一次 backfill 验证。`
  - *注意：该模型仅用于向量检索，不能用于「LLM 自动整理」（自动整理请用 ≥ 7B 对话模型或云端 API）。*

---

## 设计思路与核心原理

### 1. 为什么不以“纯向量记忆库”打底？

把聊天记录切片扔进向量库、靠余弦相似度捞 Top-K 的传统 RAG 方案，已被实践证明做不好 Agent 长期记忆。当前主流编码 Agent（例如 Claude Code 的 `CLAUDE.md` + `MEMORY.md` 索引按需展开、Codex 的三级 `AGENTS.md` + `MEMORY.md`）都已放弃重型纯向量库，转向**分层结构化 + 索引渐进披露 + 显式整理**。

SynapseVault 沿着同一代结构化路线设计，并进一步打通**跨工具记忆孤岛**——针对纯向量记忆的 4 大硬伤逐一给出工程解法：

| 传统纯向量记忆的 4 大硬伤 | SynapseVault 的结构化解法 |
| --- | --- |
| **没有时间、版本与遗忘概念** *（昨天与今天的决策一起被捞出，模型自我打架）* | **双时态 `as_of` 有效期** + **CAS 乐观锁版本链**（`memory_revisions`）+ **`supersedes` / `contradicts` 关系边** + **温和衰减 / 软抑制 / 防复活墓碑** |
| **语义相似 ≠ 规则重要** *（“严禁删表”等底线红线与当前问句词面零交集，直接漏掉）* | 显式 **`pinned` 红线保障位**（`[PINNED #id vN ...]`），极窄预算下也永不被动态检索挤出 |
| **近义扎堆挤占 Top-K 窗口** *（3 条近义笔记霸占前 3，挤掉并列独立事实）* | 纯标准库 **MMR 多样性重排**（`ratio-to-max` 尺度不变归一化），复合多事实覆盖率从 `50.0%` → **`100.0%`** |
| **黑盒切片不可审阅、无法追责** *（答错了查不清到底注入了哪条记忆）* | 持久化 **`recall_traces`** 审计表（`trace_id` + `[#id vN @machine/client]`）、**16 工具 MCP 3 层渐进披露**（`memory_index` → `memory_timeline` → `memory_get`），以及一键只读 **Markdown 镜像**（`export-md`） |

### 2. 核心职责分离：遗忘生命周期治理 vs 可选向量“语义补盲”

SynapseVault 刻意把**“记与忘的治理”**和**“向量检索”**拆成两个正交层：

- **遗忘与生命周期治理（`Decay` / `Suppress` / `Tombstone` / `Revisions`）** 管的是**“哪些记忆依然有效”**：时效性强的短期碎片（`transient`）会随时间温和衰减，高频命中的经验获得有界访问强化（`pinned` / `persona` / `user_profile` 豁免衰减）；错误记忆可走版本修订、一键软抑制或写入永久防复活墓碑（后续只读重扫绝不复活）。
- **可选向量检索（`Tier 1A` / `Tier 1B`）** 只是**“语义补盲外挂”**，而**不是**主引擎：专门用于救回**零词面重叠**的跨语种或换词提问——例如库里只存了中文 `每天上午习惯喝冰美式咖啡`（未补英文词），用户却用英文问 `"What caffeinated beverage do I prefer in the morning?"`。开启后走 Query Vector LRU 缓存并在 **620–750 ms** 熔断窗口内与 Tier 0 做 RRF 融合，超时或离线瞬间无感回退 Tier 0。

### 3. 三档自适应检索引擎（默认 Tier 0 零显存主力）

默认零硬件、零 API 开箱即用（在经整理的双语记忆上 Tier 0 即可达到 `97.73%` Recall@1 / `100.0%` Recall@5），需要跨语种语义补盲时再按需开启 Tier 1：

| 档位 | 角色定位 | 运行依赖 | 内存 / 显存占用 | 检索策略 | 适用场景 |
| --- | --- | --- | --- | --- | --- |
| **Tier 0（默认主力）** | 零模型结构化词法 + 关系召回 | 纯 Python 3.11+ 标准库（SQLite WAL + FTS5） | 约 `17–25 MB` 内存 · **`0 MB` 显存** | NFKC + 中文 2-gram + BM25 + 3× 双语 `search_terms` + 子句 MaxSim + 双 Scope + 1-hop 关系 + MMR | 日常主力、无独显轻薄本、100% 纯离线隐私环境 |
| **Tier 1A（可选补盲）** | 云端 / 远程语义补盲外挂 | 任意 OpenAI 兼容 `/v1/embeddings` 接口 | 约 `20–28 MB` 内存 · **`0 MB` 显存** | Tier 0 + 向量余弦经 **RRF** 融合 + Query Vector LRU + **620–750 ms** 超时无感回退 Tier 0 | 零词面重叠的跨语种 / 换词模糊提问且不想本机跑模型 |
| **Tier 1B（可选补盲）** | 本机按需 GGUF 语义补盲 | 本机 `llama-server` + `.gguf` 向量模型 | **空闲 `0 MB` 显存**（补齐时拉起，跑完即退） | 离线批量补齐本地向量后，日常以纯离线混合 RRF 检索 | 有本机算力且要求 100% 离线语义补盲 |

### 4. 端到端写入、治理与召回流程图

1. **只读捕获与安全拦截**：通过 MCP `memory_capture`、`dsh` 原生桥、手动导入或可选后台只读监听采集发言（绝不改动原软件日志），经密钥/屏蔽词拦截与 5 元组幂等去重进入 **收件箱（Staging Inbox）**。
2. **提炼整理与生命周期落盘**：通过 WebUI、`curator` Agent 或可选 LLM 自动整理器提炼原子记忆（`user_profile` / `episode` / `transient`），补充双语 `search_terms` 与 1-hop 关系边，写入单文件 SQLite WAL（附带 CAS 版本链、双时态窗口与防复活墓碑）。
3. **自适应召回、MMR、保障位与审计**：自动静音寒暄，结合双时态 `as_of` 与温和衰减/访问强化在 Tier 0（及可选 Tier 1 RRF 竞速）打分，经 **MMR** 去冗余并合并 **Pinned 红线保障位**，严格剔除抑制/遗忘记忆（泄露率 `0%`），落盘 **`recall_traces`** 审计记录并封装 `<long_term_memory_context trace_id="...">`（带 `[#id vN @machine/client]` 溯源锚点）。

```mermaid
flowchart TD
  subgraph Ingest["1. 写入提炼与生命周期治理链路"]
    SRC["多 Agent 对话与本地日志\n(Cursor / Claude / Codex / dsh / Antigravity)"] -->|"MCP / Hook / 严格只读扫描"| POL["密钥与屏蔽词拦截\n+ 5 元组幂等去重"]
    POL --> INBOX["收件箱 Staging Inbox (SQLite)"]
    INBOX -->|"WebUI / 整理者 Agent / 可选 LLM 自动整理"| DISTILL["原子记忆 + 双语 search_terms\n+ 1-hop 关系边 + CAS 版本链"]
    DISTILL --> LIFE["生命周期治理\n双时态 as_of · 温和衰减 · 软抑制 · 防复活墓碑"]
    LIFE --> DB[("单文件 SQLite WAL + FTS5\n+ 召回审计表 + 可选向量缓存")]
  end

  subgraph Recall["2. 结构化召回、可选语义补盲与审计链路"]
    Q["新会话查询\n(Hook / 16 工具渐进披露 MCP / 宿主召回)"] --> ABST{"是否为纯寒暄?"}
    ABST -->|"是"| EMPTY["静音返回空 (0 噪声)"]
    ABST -->|"否"| NORM["NFKC + 中文 2-gram + 标识符通道\n+ 双时态 as_of 有效期过滤"]
    NORM --> T0["Tier 0 默认主力 (0 MB 显存)\nBM25 + 3x 双语词 + 子句 MaxSim\n+ 双 Scope + 衰减/访问强化"]
    NORM --> T1{"开启可选 Tier 1A/1B\n语义补盲外挂?"}
    T1 -->|"是 (LRU 缓存 + 750ms 竞速)"| VEC["余弦语义补盲\n(救回零词面重叠提问)"]
    T1 -->|"否 / 超时无感回退"| RRF["RRF 融合 -> MMR 多样性重排\n+ 1-hop 关系扩展"]
    T0 --> RRF
    VEC --> RRF
    RRF --> GUARD["合并 Pinned 红线保障位 · 阻断抑制/墓碑\n写入 recall_traces 审计表"]
    GUARD --> OUT["注入可审计自定义预算上下文\n(trace_id + #id vN @machine/client)"]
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
| **单工具内置 Markdown 记忆** | 各工具原生规则文件（**Claude Code `MEMORY.md`**、**Codex `AGENTS.md`**） | 二者互补而非互斥：仓库静态规范继续放 `CLAUDE.md`/`AGENTS.md`，用 SynapseVault 跨工具打通动态长期记忆并突破单文件长度上限。 |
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

### 3. 多 Seed 跨基线实战对战与规模曲线（`python -m eval.battle.run_battle` · 3 Seeds · 180 题）

完整评测协议、诚实边界说明（含零词法重叠跨语种 Tier 0 上限与可选 Tier 1 `--embed-url` 补齐）及 `100 → 5,000` 条规模曲线见 **[`eval/battle/README.md`](eval/battle/README.md)**（零依赖、2 秒本地一键复现）：

| 参测方案 | 6 维总分 | 核心 5 维 | 纠错更新 | 红线+MMR | 隐私零泄露 | 寒暄停顿 | 误导次数 | 泄露次数 | 召回 P50 | 平均 Token |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **SynapseVault Tier 0（零模型）** | **`85.0%`** | **`94.4%`** | **`91.7%`** | **`90.0%`** | **`100.0%`** | **`87.5%`** | **`0`** | **`0`** | `10.29 ms` | **`55`** |
| **BM25 Bigram（标准词法）** | `31.7%` | `35.2%` | `0.0%` | `50.0%` | `0.0%` | `0.0%` | `36` | `30` | `0.34 ms` | `78` |
| **Bare RAG（余弦 Top-K）** | `31.7%` | `35.2%` | `0.0%` | `50.0%` | `0.0%` | `0.0%` | `36` | `30` | `0.53 ms` | `78` |
| **朴素最近窗口（Last-K）** | `16.7%` | `18.5%` | `0.0%` | `0.0%` | `100.0%` | `0.0%` | `0` | `0` | `0.00 ms` | `105` |

- **规模压测（`python -m eval.battle.scale_bench`）**：在 `100 / 500 / 2,000 / 5,000` 条记忆下，Tier 0 均保持 **`100.0%` Recall@5**，P50 延迟 `8.5 / 12.5 / 56.8 / 211.7 ms`，SQLite 体积 `0.27 → 4.6 MB`，进程常驻内存 `12.6 → 27.4 MB`（`0 MB` 显存）。

### 4. 官方 `LongMemEval-S` 零泄漏权威基准实测（`v2.5.0` · 150 题分层抽样 · `$0` 本地 GPU）

基于 ICLR 2025 官方 **`LongMemEval-S`**（`xiaowu0162/longmemeval-cleaned`，单题 ~115k tokens / ~245 对话轮次）确定性 150 题分层子集，采用物理隔离盲录（Stage A 冻结 SQLite SHA-256）+ 全程本地推理（`Qwen3-Embedding-0.6B-Q8_0` + 可选 `bge-reranker-v2-m3-Q8_0`，零云端 API 费用）：

| 参测基线 (`K=5`, `n=150` 官方分层) | Overall **Recall@5** | Overall **Hit@5** | Overall **NDCG@5** | `knowledge-update` R@5 | `single-session-preference` NDCG@5 | `temporal-reasoning` NDCG@5 | **`_abs` 拒答准确率** |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `naive_bm25` | `86.82%` | `94.33%` | `0.8270` | `95.45%` | `0.5479` | `0.7590` | `0.0%` (0/9) |
| `naive_dense` (`Qwen3-Embedding-0.6B`) | `87.70%` | `96.45%` | `0.8578` | `95.45%` | `0.7846` | `0.7277` | `0.0%` (0/9) |
| **SynapseVault `Tier 0`（零模型 CPU）** | **`88.50%`** | `96.45%` | `0.8537` | **`97.73%`** | `0.5291` | `0.7811` | `0.0%` (0/9) |
| **SynapseVault v2.5（混合检索 + 本地重排 + 校准拒答）** | **`89.95%`** | **`98.58%`** | **`0.9022`** | **`97.73%`** | **`0.8889`** | **`0.8210`** | **`66.67%`** (6/9) |

- **核心结论**：即使零模型纯 CPU 的 **Tier 0 (`88.50%` Recall@5)** 也已同时超越 `naive_bm25` (`86.82%`) 与 `naive_dense` (`87.70%`)；开启 v2.5.0 自适应稠密 RRF + 可选本地 Cross-Encoder 重排 (`reranker_local.py`) + 校准拒答门控 (`fidelity_gate.py`) 后，**Recall@5 达 `89.95%`**、**Hit@5 达 `98.58%`**、**NDCG@5 达 `0.9022`（领先纯向量 `+0.0444`）**、**`_abs` 拒答率 `66.67%`**（纯向量/BM25 均为 `0%`），且 `$0` 云端成本。
- **LoCoMo-10 全量对话实测（5,882 条原始对话，1,536 正样本 + 446 对抗题）**：引入时间意图路由 (`temporal_ops.py`) + 会话多样性 (`apply_session_diversity`) + 说话人归属校准拒答 (`fidelity_gate.py`) 后，全量原始对话 Hit@10 提升至 **`81.64%`（`+4.75 pp`）**，Cat 5 对抗误注入率直降 **`-39.01 pp`**（`95.29%` → `56.28%`）。

---

## `v2.5.0` 检索精度与跨平台加固亮点

- **时间意图路由与历史免衰减（`core/temporal_ops.py`, `core/rerank.py`）**：纯标准库确定性解析中英文绝对/相对日期，识别历史/时间问句（`"when"`、`"2023"`、`"多久"`、`"之前/之后"`），自动关闭时间衰减惩罚，避免陈年关键事实被新闲聊淹没。
- **分数感知自适应稠密 RRF 与主体锚点（`core/retrieval.py`, `core/lexical_norm.py`）**：在偏好/概念类低词面重叠查询下自动提升语义向量权重（`single-session-preference` NDCG@5 `0.7846` → **`0.8889`**），并支持专有名词锚点与对话说话人归属识别（`extract_dialogue_speaker`）。
- **可选本地 Cross-Encoder 重排与校准拒答门控（`core/reranker_local.py`, `core/fidelity_gate.py`）**：支持本地环回 `llama-server` 零云费重排（`tier2_hybrid_rerank`）与受保护字面量/说话人谓词/重排阈值校准拒答（查无此据零字节输出）。
- **会话多样性、缓存加速与 Windows UTF-8 根治**：`apply_session_diversity()` 防止同会话轮次挤占 Top-K；`VectorCacheStore` 零每读 SHA-256；词法 shortlist 后置 `clause_maxsim_score()`；全面根治中文 Windows GBK/cp936 下 MCP stdio/CLI/守护进程乱码与编码崩溃。

---

## `v2.0.0` 重大版本更新亮点（100% 无损兼容 v1.x）

> 从 `v1.x` 升级全自动无损完成（SQLite 表结构 `v2 -> v5` 自动平滑迁移，零破坏性接口变动，依旧保持零三方 Python 依赖与零外部 CDN）。完整变更记录见 [CHANGELOG.md](CHANGELOG.md)。

- **高影响决策统一弹窗（记忆冲突仲裁 + 本机环境配置）**：互相矛盾的 `contradicts` 记忆与本机路径/代理/内网配置汇总至同一逐条确认弹窗，自动按「人工确认 > 代码实测 > 文档摘录 > Agent 推断 > 红线 > 更新时间」标出 **`★ 推荐默认`**，支持 **`⏮ 上一条` / `⏭ 跳过看下一条`**（保留行内编辑草稿）、`改采纳另一方`、`保留双方共存`，以及 **`⚡ 一键按推荐默认处理全部冲突`** 与 **可回滚的一键全部允许**。
- **备份优先「⚡ 一键自动写入配置」与 4 态诚实连接状态**：支持 Antigravity / Cursor / Claude / Codex / DeepSeek Harness (`dsh`) 自动探测配置文件路径（如 `~/.dsh/profiles/web/cordis.patch.yml`、`~/.cursor/mcp.json` 等），严格执行目录+文件名白名单与 symlink/junction 防护，强制先 **`dry_run` 预览**再自动生成唯一 `.bak-synapsevault-*` 备份后原子合并（绝不覆盖其他现有插件，支持一键卸载）；界面如实区分 **`● 已生效`**（已收到真实通信）、**`✓ 已写入 · 待重启`**、**`⏳ 待粘贴生效`** 与 **`未接入`**，并支持一键 **`取消接入 / 断开接入（撤销密钥）`**（已导入记忆完整保留不丢失）。
- **历史会话导入状态追踪 & 注入回声彻底过滤**：每个 Agent 与每条历史会话实时展示 **`✓ 已导入 X/N`** / **`✓ 已导入`** / **`🔄 有新发言 (+K)`**，支持跨重新接入的 3 层幂等去重；自动剥离 `<long_term_memory_context>` 与 `[记忆 #N | Top-K]` 等历史注入包裹块，彻底杜绝记忆回声污染。*（设计说明：原始聊天记录默认先进「收件箱」缓冲，以便开启可选 LLM 自动整理或由整理者 Agent 自动滤掉“你好”类寒暄、只提炼干货；本机环境路径/代理则刻意拦在「待确认」等你拍板。）*
- **新一代零闪屏双主题 Web 控制台**：顶部一键切换 **浅色 / 深色主题**（同步适配 2D/3D Canvas 图谱）、全站 CSS Grid 平滑向下展开手风琴（彻底根治点击闪屏）、记忆库 **按模块精准筛选下拉框**、清爽 **`⋯`** 浮动菜单新增一键 **`🔒 永久保鲜` (`user_profile`)**、顶部 **`活跃记忆` / `收件箱`** 快捷跳转胶囊，以及 **9 步局部高亮聚光灯交互新手引导**。
- **两轮独立对抗安全审计与 ARM64 兼容验证**：历经 2 轮独立对抗子代理审计（`0` P0 遗留），**63/63** 全量单测与 5 项架构守卫全绿，原生通过 **ARM64 Linux CI (`ubuntu-24.04-arm`)** 兼容测试。

---

## 核心特性

- **全 Agent 支持三种接入模式（自由选择）**：
  - **方式 A（每轮全自动注入）**：`dsh` 原生宿主桥；Claude Code (`UserPromptSubmit`)、Cursor (`beforeSubmitPrompt`) 及通用客户端调用内置 fail-closed `hook-inject` —— 自动透传 `trace_id`、`[PINNED #id vN ...]` 红线保障位、`auth=<来源权威度>` 溯源标签与 `[CONFLICT with=...]` 冲突提示。
  - **方式 B（标准 MCP 工具 · 21 工具）**：纯标准库 MCP stdio 服务，覆盖读写/整理/关联/向量、**3 层渐进披露**（`memory_index` / `memory_timeline` / `memory_get`）、**`memory_traces`** 审计、**`memory_pin`** 红线、**`memory_module`** 模块包、**`memory_reclassify`** 重分类/晋升、**`memory_batch`** 批量纠错回滚与 **`memory_reviews`** 本机配置逐条审批。
  - **方式 A + B 同时启用**：每轮自动带入记忆 + 完整 MCP 工具与渐进深挖能力。
- **本机环境模块 (`env:<machine>`)、逐条弹窗决策与 2D/3D 模块联动图谱（`v1.4.0`）**：
  - **三层作用域与跨机强隔离（`personal` / `env:<machine>` / `project:<slug>`）**：本机代理、工具链路径、内网服务器等归入 `env:<machine>`，本机所有项目共享、换机全链路自动隔离，并可在「模块 & 动态主题」页独立卸挂/归档。
  - **逐条弹窗审批 + 可回滚一键允许**：自动整理识别出的本机网络/路径/端口候选自动进入待决队列，控制台弹窗逐条决策（允许写入 `env:<machine>` / 留在原项目 / 升格纯全局 / 丢弃，支持行内微调），并支持**一键全部允许**（写入 `batch_audit_log`，随时一键原子回滚并复原待审队列）。
  - **纯 Canvas 2D 平面 / 3D 星图双模式关系图谱（零 CDN、零 WebGL）**：支持按模块/专题/类型切换分组，悬停节点即刻高亮同模块全部记忆并绘制 2D 模块边界凸包与防溢出浮窗、顶部模块胶囊一键锁定聚焦、右侧检查器邻接点跳转及 3D 轨道旋转 4 套预设视角。
- **全自动全局升格、大规模批量纠错与自适应弹性注入（`v1.3.0`）**：
  - **自动语义分流 + 防泄漏护栏**：后台 LLM Auto-Curator 自动把通用跨项目技巧与日常习惯升格进 `personal`（强制 `pinned=False`），并用确定性正则护栏拦截任何夹带项目 slug、本地路径或内网 IP/域名的记忆扣回 `project:<slug>`（支持 `auto`/`confirm` 双模式，全批次可回滚）。
  - **单条原地重分类/晋升 & 两阶段批量纠错**：支持原地修改 `scope`/`kind`、一键去敏晋升全局 `personal`，以及按筛选条件/多选框批量 `move_scope` / `reclassify` / `replace` / `supersede` / `suppress` / `restore` / `forget`，强制 `dry_run` 预览 + `confirm_token` 确认 + 事务级一键 `rollback_batch`。
  - **自适应弹性注入截断**：双门限相关性断崖截断（`min_score` + `min_ratio_to_top`），无相关记忆自动注 `0` 条、单点问题只注 `1` 条、复杂多事实自动展开至上限（`pinned` 红线与 `contradicts` 冲突对豁免）。
- **4 级来源权威度与冲突保护召回（`v1.2.0`）**：针对“代码实测 A → 人工口头 B → 业务文档 C”等多源真相冲突，按 `human_verified（人工确认）> code_observed（代码实测）> doc_extracted（文档摘录）> agent_inferred（Agent 推断）` 温柔加权；对已被活跃 `supersedes` 边取代的旧记忆自动双时态折叠（历史时间点 `as_of` 仍可回溯）；对已确认 `contradicts` 冲突对**豁免 MMR 去重误杀**并打 `[CONFLICT]` 提示，迫使模型向人核实而非自作主张选错。
- **模块化记忆包：核心记忆 vs 项目/客户模块一键卸挂（`v1.2.0`）**：将常驻核心记忆（`personal`）与具体项目/客户包（`project:<slug>` / `#topic`）清晰拆分；客户任务完成后，在 WebUI「动态主题」页、CLI（`synapsevault module unmount --scope project:client-x`）或 MCP 一键**「解除挂载」**即可立刻退出后续注入（零删数据、随时一键恢复），也支持整包归档或永久遗忘（内置防误删保护，禁止整包永久删除核心 `personal`）。
- **可自定义记忆注入预算（省流 / 均衡 / 深度 / 自定义）**：支持在 WebUI 设置页、HTTP `/v1/config/recall-budget` 或 CLI（`synapsevault budget set --preset deep --client claude-code`）动态调整注入条数（`1~15` 条）、红线保障位（`0~5` 条）、字符上限（`240~8000` 字）与 MMR `λ`，支持全局默认 + 单客户端独立覆盖，改完即时生效无需重启客户端。
- **严格只读的跨平台历史会话扫描**：自动适配 Windows / macOS / Linux 标准路径与环境变量，按 Agent 归类（默认收起，支持勾选全部或单条挑选），支持 Antigravity、Codex、dsh（多帧 `.jsonl.zstd` + `projcache`）、Cursor（`agent-transcripts/*.jsonl` + 零锁只读 `state.vscdb`）、Claude Code 以及自定义扫描目录，绝不改动原软件文件。
- **可审计治理与只读 Markdown 镜像**：完整 `memory_revisions` 版本链、防复活墓碑、4 级 RBAC `scoped_tokens`、持久化 `recall_traces`（`synapsevault traces`）、红线置顶（`synapsevault pin <id>`），以及一键导出 Git-diff 友好的只读 Markdown 目录树（`synapsevault export-md --out ./mirror`）。
- **可选全自动闭环（默认关闭、零后台开销）**：开启后定期只读追踪已挂载 Agent 的新增对话进入收件箱，并调用任意 OpenAI 兼容 LLM API 自动提炼为高质量记忆与双语检索词。
- **零 CDN 中文/英文控制台**：内置 Agent 快捷挂载、记忆库检索修订、动态主题、收件箱整理、2D 关系图谱与 4 步交互新手引导。

---

## 3 步快速开始

> 第一次接触 MCP 或本地记忆库？强烈推荐先看 **[新手保姆级操作引导](docs/BEGINNER_GUIDE.zh-CN.md)**；日常运维、管理面板 7 个页面、完整 CLI/MCP 手册与排障速查请看 **[完整操作手册](docs/USER_MANUAL.zh-CN.md)**。

```bash
# 第 1 步：克隆并一键安装桌面应用快捷方式与启动（需要 Python 3.11+，无需 pip install）
git clone https://github.com/Krittof/SynapseVault.git
cd SynapseVault
python -m llm_memory.clients.cli app shortcut install   # 创建带专属图标的桌面快捷方式（无黑框）
python -m llm_memory.clients.cli app launch             # 自动启动守护进程 + 托盘守护 + 独立隔离窗口

# 第 2 步：获取本机管理员 Token（首次在面板粘贴并勾选记住即可）
python -m llm_memory.clients.cli token bootstrap
```

**第 3 步**：在自动弹出的独立控制台窗口中粘贴 `lm2_...` 令牌登录，在 **「Agent 挂载」** 选好接入模式（方式 A / 方式 B / A+B）后点 **「一键接入」** 复制配置即可。

> **桌面应用、独立隔离窗口与托盘守护（`v2.4+`）**：双击桌面 **SynapseVault** 快捷方式（或 Windows 右下角系统托盘图标）会自动启动守护进程并拉起独立隔离窗口（自动按 Edge → Chrome → Brave → Vivaldi → Chromium 探测，使用独立 `webui-profile-<browser>` 目录，**零个人浏览器账号/书签/扩展信息**，均未安装时自动回退到默认浏览器）；托盘右键菜单支持暂停/恢复注入、重启服务及 **「彻底关闭记忆库」**。也可随时在面板 **设置 → 开机自启、桌面快捷方式与后台常驻** 中一键创建/移除桌面快捷方式。另有可选独立 3D 记忆星图桌面端位于 [`ui/desktop-3d/`](ui/desktop-3d/)（`cd ui/desktop-3d && npm install && npm start`）。详见 [完整操作手册 §1](docs/USER_MANUAL.zh-CN.md#1-管理面板-ui-位置与打开方式)。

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
3. **启动本地服务并创建桌面快捷方式**：先检查 `http://127.0.0.1:8775/v1/health` 是否已在运行；若未运行，启动本地守护进程（Windows 推荐 `python -m llm_memory.clients.cli app launch --no-browser` 以同时拉起系统托盘守护，或 `python -m llm_memory.clients.cli daemon --port 8775`）。同时执行 `python -m llm_memory.clients.cli app shortcut install` 为我创建带专属图标的**桌面快捷方式**（双击无黑框、以独立隔离窗口打开面板且不含个人浏览器账号信息，托盘右键可彻底关闭），并询问我是否需要开启开机静默自启（`python -m llm_memory.clients.cli autostart enable`）。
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
