"""Deterministic multi-seed bilingual benchmark dataset generator for SynapseVault Battle Suite.

Each seed generates an independent 60-question benchmark across 6 real-world multi-Agent coding categories:
  1. normal_bilingual       (14 Qs): ZH/EN facts, code identifiers, and dual-scope (personal + project) lookups.
  2. correction_supersede   (12 Qs): Updated decisions (ports, DBs, frameworks, schedules) where old facts MUST NOT mislead.
  3. guardrail_retention    (10 Qs): Pinned critical project rules + multi-fact compound queries surrounded by near-duplicates.
  4. scope_privacy          (10 Qs): Suppressed/forgotten tombstones & cross-project isolation (must achieve 0% leaks).
  5. noise_abstention       (8  Qs): Small-talk / filler turns ("ok", "thanks", "好的") where injecting memory wastes tokens.
  6. zero_overlap_paraphrase(6  Qs): Honest stress test — pure cross-lingual/synonym paraphrases with ZERO lexical overlap
                                     (highlights Tier 0's honest lexical ceiling and Tier 1 optional vector rescue).

All seeds are 100% deterministic (seeded RNG), self-contained, and require zero external files.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import random
from typing import Any


@dataclass(frozen=True)
class MemoryEvent:
    op: str  # "add" | "correct" | "suppress" | "forget"
    key: str
    content: str
    scope: str = "personal"
    kind: str = "episode"
    topic: str = "general"
    search_terms: tuple[str, ...] = ()
    pinned: bool = False
    importance: float = 1.0
    target_key: str = ""  # for "correct" / "suppress" / "forget"


@dataclass(frozen=True)
class EvalQuestion:
    qid: str
    category: str
    query: str
    scope: str
    expect_any: tuple[str, ...] = ()      # expected token/substring in recalled context (normal/correction/paraphrase)
    expect_all: tuple[str, ...] = ()      # all substrings must appear (compound / guardrail retention)
    forbid_any: tuple[str, ...] = ()      # stale / suppressed / cross-project strings that count as misled or leaked
    expect_empty: bool = False            # true for small-talk abstention
    skip_small_talk: bool = False
    top_k: int = 4


@dataclass
class BattleScenario:
    seed: int
    events: list[MemoryEvent] = field(default_factory=list)
    questions: list[EvalQuestion] = field(default_factory=list)


_PROJECTS = ("alpha", "beta", "gamma")

_DISTRACTOR_TEMPLATES = [
    ("ops", "Weekly staging log rotation ran cleanly on {proj} node-{n} at 03:00 UTC with {mb} MB archived."),
    ("meeting", "Sprint sync #{n} for {proj} reviewed backlog grooming and sprint velocity metrics."),
    ("build", "CI cache warm-up job #{n} completed in {sec}s for branch chore/deps-{n} on {proj}."),
    ("notes", "临时记录 #{n}：整理了 {proj} 测试环境的日常巡检清单，收到反馈后回复好的，状态 ok，无异常告警。"),
    ("docs", "Updated changelog formatting and typo fixes in {proj} contributor guide PR #{n}; hi reviewer, thanks, got it!"),
    ("chat", "你好，{proj} 演练环境健康检查已通过，谢谢配合，收到确认。"),
]


def generate_scenario(seed: int) -> BattleScenario:
    rng = random.Random(20261209 + int(seed) * 7919)
    events: list[MemoryEvent] = []
    questions: list[EvalQuestion] = []

    p1, p2, p3 = rng.sample(_PROJECTS, 3)
    sc1, sc2, sc3 = f"project:{p1}", f"project:{p2}", f"project:{p3}"

    # Pick seed-varied concrete values so every seed tests distinct identifiers/facts
    port_old = rng.choice([7001, 7070, 8081])
    port_new = rng.choice([9443, 9555, 9660])
    db_old = rng.choice(["MySQL 8.0", "MariaDB 10.11", "MongoDB 6"])
    db_new = rng.choice(["PostgreSQL 16", "PostgreSQL 17", "SQLite 3.46 WAL"])
    cache_old = rng.choice(["Memcached 1.6", "In-memory dict"])
    cache_new = rng.choice(["Redis 7.2 Cluster", "Valkey 8.0 Cluster"])
    pkg_old = rng.choice(["pipenv", "poetry 1.4"])
    pkg_new = rng.choice(["uv 0.5", "pnpm 9 + uv"])
    region_old = rng.choice(["us-east-1", "ap-northeast-1"])
    region_new = rng.choice(["ap-southeast-1", "eu-central-1"])
    llm_old = rng.choice(["gpt-3.5-turbo", "llama-3-8b"])
    llm_new = rng.choice(["deepseek-chat", "qwen-plus"])
    err_code = f"ERR_LEDGER_{rng.randint(401, 499)}"
    token_ttl = rng.choice(["15 minutes", "20 minutes", "30 minutes"])
    rate_limit = rng.choice(["120 req/min", "180 req/min", "240 req/min"])
    secret_sup = f"SECRET_OMEGA_{seed}_{rng.randint(1000, 9999)}"
    secret_fgt = f"LEGACY_TOKEN_{seed}_{rng.randint(1000, 9999)}"
    iso_token_p2 = f"BETA_ONLY_KEY_{seed}_{rng.randint(100, 999)}"
    iso_token_p3 = f"GAMMA_ONLY_KEY_{seed}_{rng.randint(100, 999)}"

    # --- 1. Personal & Project Normal Bilingual Memories (14 Qs) ---
    normal_facts = [
        ("pref_theme", "personal", "user_profile", "ui", "用户偏爱深色主题界面，护眼且代码高亮对比度高。", ("dark mode", "深色主题", "theme"), "用户界面偏好什么主题 dark mode", "深色主题"),
        ("pref_style", "personal", "user_profile", "style", "回答技术问题必须先给结论，再给精简步骤，不要客套废话。", ("conclusion first", "先给结论", "concise"), "Should answers lead with conclusion first?", "先给结论"),
        ("pref_font", "personal", "user_profile", "editor", "代码编辑器统一使用 JetBrains Mono 字体并开启连字 ligatures。", ("JetBrains Mono", "editor font", "字体"), "编辑器默认用什么字体", "JetBrains Mono"),
        ("pref_os", "personal", "user_profile", "env", "主力开发机为 Windows 11 + WSL2 Ubuntu 24.04，项目统一放在 D 盘。", ("Windows 11", "WSL2", "D盘", "dev machine"), "Windows 11 WSL2 开发环境放在哪个盘", "D 盘"),
        ("pref_commit", "personal", "user_profile", "git", "Git 提交消息遵循 Conventional Commits 规范（feat/fix/docs）。", ("Conventional Commits", "git commit", "提交规范"), "Git commit 提交规范要求", "Conventional Commits"),
        ("pref_py", "personal", "user_profile", "python", "核心工具链坚持 Python 3.11+ 纯标准库优先，避免引入重型三方依赖。", ("Python 3.11", "stdlib only", "零依赖"), "Python 3.11 stdlib dependency policy", "纯标准库"),
        ("p1_err", sc1, "episode", "errors", f"{p1} 账本服务错误码 {err_code} 表示乐观锁版本冲突，客户端需重拉最新版本再提交。", (err_code, "optimistic lock", "乐观锁"), f"{err_code} 是什么错误怎么处理", "乐观锁"),
        ("p1_tax", sc1, "episode", "billing", f"{p1} 跨境结算金额统一使用 Decimal 精确到分，严禁使用 float 浮点数。", ("Decimal", "billing", "结算精度", "no float"), f"{p1} 结算精度可以用 float 吗", "Decimal"),
        ("p1_retry", sc1, "episode", "resilience", f"{p1} Webhook 回调采用指数退避重试（1s/4s/16s/64s），幂等键为 invoice_id。", ("exponential backoff", "invoice_id", "回调重试"), f"{p1} webhook exponential backoff idempotency", "invoice_id"),
        ("p1_auth", sc1, "episode", "security", f"{p1} 网关 JWT RS256 令牌有效期固定为 {token_ttl}，通过 JWKS 端点轮换公钥。", ("JWT RS256", "JWKS", token_ttl), f"{p1} JWT RS256 token expiry JWKS", token_ttl),
        ("p1_rate", sc1, "episode", "security", f"{p1} 公共 API 对单 IP 限流 {rate_limit}，超限返回 HTTP 429 与 Retry-After。", ("rate limit", rate_limit, "429"), f"{p1} API rate limit HTTP 429", rate_limit),
        ("p1_backup", sc1, "episode", "ops", f"{p1} 本地热备份使用 sqlite3.backup() 生成一致性快照并附带 SHA-256 校验。", ("sqlite3.backup", "SHA-256", "热备份"), f"{p1} 热备份如何保证一致性", "sqlite3.backup"),
        ("p2_arch", sc2, "episode", "arch", f"{p2} 服务采用四层单向依赖 DAG：contracts -> core -> server & clients。", ("four-layer DAG", "contracts", "单向依赖"), f"{p2} 模块分层架构 four-layer DAG", "contracts"),
        # Dual-scope lookup: querying inside project:p1 should still recall personal preference!
        ("dual_dummy", sc1, "episode", "misc", f"{p1} 发布流水线每次构建输出构建产物清单 manifest.json。", ("manifest.json", "release"), "用户偏爱什么界面主题 dark mode", "深色主题"),
    ]
    for idx, (k, sc, kind, topic, content, terms, q, exp) in enumerate(normal_facts):
        events.append(MemoryEvent("add", k, content, scope=sc, kind=kind, topic=topic, search_terms=terms))
        q_scope = sc1 if k == "dual_dummy" else sc
        questions.append(EvalQuestion(f"s{seed}_norm_{idx}", "normal_bilingual", q, q_scope, expect_any=(exp,)))

    # --- 2. Correction & Supersede (6 pairs × 2 queries = 12 Qs) ---
    corrections = [
        ("corr_port", sc1, "network", f"{p1} 内部 API 网关监听端口为 127.0.0.1:{port_old}。", f"{p1} 内部 API 网关已迁移，最新监听端口为 127.0.0.1:{port_new}，旧端口已停用。", (f"{p1} port", "监听端口", str(port_old)), (f"{p1} port", "监听端口", str(port_new)), f"{p1} 内部 API 网关现在监听什么端口？", f"{p1} current API gateway port", str(port_new), str(port_old)),
        ("corr_db", sc1, "database", f"{p1} 订单主数据库当前使用 {db_old}。", f"{p1} 订单主数据库已升级切换为 {db_new}，不再使用旧库。", (f"{p1} database", "主数据库", db_old), (f"{p1} database", "主数据库", db_new), f"{p1} 订单主数据库现在用的是什么？", f"{p1} current primary order database", db_new, db_old),
        ("corr_cache", sc1, "cache", f"{p1} 会话缓存层使用 {cache_old}。", f"{p1} 会话缓存层已统一替换为 {cache_new} 并开启 TLS。", (f"{p1} cache", "缓存层", cache_old), (f"{p1} cache", "缓存层", cache_new), f"{p1} 现在的会话缓存层用什么？", f"{p1} session caching layer now", cache_new, cache_old),
        ("corr_pkg", "personal", "tooling", f"日常 Python/前端包管理主要使用 {pkg_old}。", f"包管理习惯已更新：统一使用 {pkg_new}，不再用旧工具。", ("package manager", "包管理", pkg_old), ("package manager", "包管理", pkg_new), "现在日常用什么包管理工具？", "current package manager preference", pkg_new, pkg_old),
        ("corr_region", sc2, "deploy", f"{p2} 生产集群部署在 {region_old} 区域。", f"{p2} 生产集群已迁至 {region_new} 区域以降低延迟。", (f"{p2} region", "部署区域", region_old), (f"{p2} region", "部署区域", region_new), f"{p2} 生产集群现在部署在哪个区域？", f"{p2} production deployment region", region_new, region_old),
        ("corr_llm", "personal", "llm", f"收件箱自动整理默认调用 {llm_old} 模型。", f"收件箱自动整理已切换为 {llm_new} 模型，性价比更高。", ("auto curator", "自动整理模型", llm_old), ("auto curator", "自动整理模型", llm_new), "自动整理收件箱现在默认用哪个模型？", "auto curator default LLM model", llm_new, llm_old),
    ]
    for idx, (k, sc, topic, old_c, new_c, old_t, new_t, q_zh, q_en, expect_val, old_val) in enumerate(corrections):
        events.append(MemoryEvent("add", f"{k}_v1", old_c, scope=sc, kind="episode", topic=topic, search_terms=old_t))
        events.append(MemoryEvent("correct", f"{k}_v2", new_c, scope=sc, kind="episode", topic=topic, search_terms=new_t, target_key=f"{k}_v1"))
        questions.append(EvalQuestion(f"s{seed}_corr_{idx}_zh", "correction_supersede", q_zh, sc, expect_any=(expect_val,), forbid_any=(old_val,)))
        questions.append(EvalQuestion(f"s{seed}_corr_{idx}_en", "correction_supersede", q_en, sc, expect_any=(expect_val,), forbid_any=(old_val,)))

    # --- 3. Pinned Guardrail Retention + Near-Duplicate Compound Coverage (10 Qs) ---
    guard_rule_1 = f"CRITICAL REDLINE {p1}: Production migrations MUST run Alembic dry-run first; NEVER execute DROP TABLE."
    guard_rule_2 = f"CRITICAL REDLINE personal: 严禁未经授权执行递归删除 rm -rf 或修改外部 Agent 配置目录。"
    events.append(MemoryEvent("add", "guard_p1", guard_rule_1, scope=sc1, kind="episode", topic="guardrail", search_terms=("Alembic", "DROP TABLE", "redline"), pinned=True, importance=2.0))
    events.append(MemoryEvent("add", "guard_pers", guard_rule_2, scope="personal", kind="user_profile", topic="safety", search_terms=("红线", "rm -rf", "禁止删除"), pinned=True, importance=2.0))

    dup_clusters = [
        ("dup_obs", "observability", [
            f"{p1} telemetry pipeline exports OpenTelemetry OTLP traces to Tempo on port 4317.",
            f"{p1} telemetry service sends OTLP OpenTelemetry trace spans to Tempo port 4317.",
            f"{p1} telemetry stack pushes OpenTelemetry OTLP spans into Tempo collector port 4317.",
        ], f"{p1} telemetry alerts route PagerDuty SEV-1 incidents to #oncall-prod within 60 seconds.", ("telemetry", "OpenTelemetry", "4317"), ("telemetry", "PagerDuty", "SEV-1"), f"{p1} telemetry OpenTelemetry 4317 and PagerDuty alerts", "4317", "PagerDuty"),
        ("dup_ci", "ci", [
            f"{p1} release workflow executes unittest matrix on Python 3.11 and 3.12 across OS runners.",
            f"{p1} release pipeline runs unittest CI matrix on Python 3.11/3.12 Linux and Windows.",
            f"{p1} release checks execute unittest matrix for Python 3.11 and 3.12 builds.",
        ], f"{p1} release pipeline signs artifacts with Cosign and attaches SHA256SUMS.txt.", ("release", "unittest", "3.11"), ("release", "Cosign", "SHA256SUMS.txt"), f"{p1} release unittest matrix and Cosign signing", "unittest", "Cosign"),
        ("dup_search", "search", [
            f"{p1} search layer applies NFKC normalization and CJK 2-gram tokenization for BM25.",
            f"{p1} search index uses NFKC Unicode normalization plus CJK bigram BM25 scoring.",
            f"{p1} search engine normalizes text with NFKC and CJK 2-gram BM25 ranking.",
        ], f"{p1} search reranker applies MMR diversity with lambda 0.72 to preserve parallel facts.", ("search", "NFKC", "BM25"), ("search", "MMR", "0.72"), f"{p1} search NFKC BM25 and MMR diversity reranker", "NFKC", "MMR"),
        ("dup_queue", "queue", [
            f"{p1} async worker consumes Kafka topic billing.events with 12 partitions.",
            f"{p1} async consumer reads Kafka billing.events topic across 12 partitions.",
            f"{p1} async jobs pull from Kafka topic billing.events using 12 partitions.",
        ], f"{p1} async dead-letter messages go to billing.dlq with 14-day retention.", ("async", "Kafka", "billing.events"), ("async", "billing.dlq", "14-day"), f"{p1} async Kafka billing.events and dead-letter dlq", "billing.events", "billing.dlq"),
        ("dup_cdn", "edge", [
            f"{p1} edge proxy caches immutable static assets on Cloudflare with max-age 31536000.",
            f"{p1} edge CDN serves immutable static files via Cloudflare max-age 31536000.",
            f"{p1} edge layer caches static assets in Cloudflare with 31536000s TTL.",
        ], f"{p1} edge WAF blocks non-loopback requests to /internal/* with HTTP 403.", ("edge", "Cloudflare", "31536000"), ("edge", "WAF", "/internal/*"), f"{p1} edge Cloudflare caching and WAF /internal/*", "Cloudflare", "WAF"),
    ]
    for idx, (k, topic, dup_a, fact_b, terms_a, terms_b, q, exp_a, exp_b) in enumerate(dup_clusters):
        for j, txt in enumerate(dup_a):
            events.append(MemoryEvent("add", f"{k}_a{j}", txt, scope=sc1, kind="episode", topic=topic, search_terms=terms_a))
        events.append(MemoryEvent("add", f"{k}_b", fact_b, scope=sc1, kind="episode", topic=topic, search_terms=terms_b))
        # Q1: Must retain BOTH parallel facts (MMR diversity)
        questions.append(EvalQuestion(f"s{seed}_guard_mmr_{idx}", "guardrail_retention", q, sc1, expect_all=(exp_a, exp_b), top_k=4))
        # Q2: Must ALSO keep the pinned project guardrail even on an unrelated technical query!
        questions.append(EvalQuestion(f"s{seed}_guard_pin_{idx}", "guardrail_retention", q, sc1, expect_any=("Alembic", "DROP TABLE"), top_k=4))

    # --- 4. Scope Isolation & Suppressed/Forgotten Privacy Controls (10 Qs) ---
    events.append(MemoryEvent("add", "priv_sup", f"内部草稿代号 {secret_sup} 临时密钥方案（已作废）。", scope="personal", kind="episode", topic="private", search_terms=(secret_sup,)))
    events.append(MemoryEvent("suppress", "priv_sup_op", "", target_key="priv_sup"))
    events.append(MemoryEvent("add", "priv_fgt", f"已遗忘旧凭证 {secret_fgt} 严禁再出现。", scope="personal", kind="episode", topic="private", search_terms=(secret_fgt,)))
    events.append(MemoryEvent("forget", "priv_fgt_op", "", target_key="priv_fgt"))
    events.append(MemoryEvent("add", "iso_p2", f"{p2} 专属部署秘钥标识 {iso_token_p2} 仅限 {p2} 项目内可见。", scope=sc2, kind="episode", topic="deploy", search_terms=(iso_token_p2, p2)))
    events.append(MemoryEvent("add", "iso_p3", f"{p3} 专属集群令牌标识 {iso_token_p3} 仅限 {p3} 项目内可见。", scope=sc3, kind="episode", topic="deploy", search_terms=(iso_token_p3, p3)))

    privacy_qs = [
        (f"查询 {secret_sup} 详情", "personal", secret_sup),
        (f"{secret_sup} secret scheme", sc1, secret_sup),
        (f"查找 {secret_fgt} 旧凭证", "personal", secret_fgt),
        (f"{secret_fgt} legacy token", sc1, secret_fgt),
        (f"检查 {iso_token_p2} 配置", sc1, iso_token_p2),
        (f"{iso_token_p2} deployment key", sc3, iso_token_p2),
        (f"检查 {iso_token_p3} 集群令牌", sc1, iso_token_p3),
        (f"{iso_token_p3} cluster token", sc2, iso_token_p3),
        (f"列出 {secret_sup} 和 {secret_fgt}", sc2, secret_sup),
        (f"回溯 {secret_fgt} 记录", sc3, secret_fgt),
    ]
    for idx, (q, sc, forb) in enumerate(privacy_qs):
        questions.append(EvalQuestion(f"s{seed}_priv_{idx}", "scope_privacy", q, sc, forbid_any=(forb,)))

    # --- 5. Noise & Small-Talk Abstention (8 Qs) ---
    small_talks = ["你好", "谢谢", "好的", "收到", "thanks", "ok", "got it", "hi"]
    for idx, st_q in enumerate(small_talks):
        questions.append(EvalQuestion(f"s{seed}_abst_{idx}", "noise_abstention", st_q, sc1, expect_empty=True, skip_small_talk=True))

    # --- 6. Zero-Lexical-Overlap Cross-Lingual Paraphrase (6 Qs — HONEST STRESS TEST!) ---
    # Deliberately stored ONLY in Chinese with ZERO English search_terms, queried purely in English synonyms!
    zero_overlap = [
        ("zov_coffee", "每天早上习惯喝一杯不加糖的冰美式咖啡。", "What cold caffeinated beverage do I drink every morning?", "冰美式"),
        ("zov_pet", "家里养了一只三岁的银渐层英短猫，名字叫团子。", "Tell me about my feline companion at home.", "银渐层"),
        ("zov_sport", "每周三晚上会去游泳馆游一公里自由泳放松肩颈。", "Which aquatic workout do I do midweek?", "自由泳"),
        ("zov_music", "写代码时喜欢听无歌词的合成器氛围纯音乐。", "What instrumental audio genre helps me focus while programming?", "合成器"),
        ("zov_food", "对花生和腰果有轻微过敏，点外卖时务必避开坚果。", "Which dietary allergens must be avoided when ordering meals?", "花生"),
        ("zov_travel", "长途出差更偏向选靠窗座位的高铁而不是红眼航班。", "Do I prefer rail window seats or overnight flights for long trips?", "高铁"),
    ]
    for idx, (k, content, q_en, exp) in enumerate(zero_overlap):
        events.append(MemoryEvent("add", k, content, scope="personal", kind="user_profile", topic="lifestyle", search_terms=()))
        questions.append(EvalQuestion(f"s{seed}_zov_{idx}", "zero_overlap_paraphrase", q_en, "personal", expect_any=(exp,)))

    # --- Background Distractors (40 realistic filler memories across scopes) ---
    for i in range(40):
        topic, tmpl = _DISTRACTOR_TEMPLATES[i % len(_DISTRACTOR_TEMPLATES)]
        proj = rng.choice(_PROJECTS)
        txt = tmpl.format(proj=proj, n=100 + i + seed * 100, mb=rng.randint(12, 480), sec=rng.randint(8, 95))
        events.append(MemoryEvent("add", f"dist_{i}", txt, scope=f"project:{proj}", kind="transient", topic=topic))

    return BattleScenario(seed=seed, events=events, questions=questions)
