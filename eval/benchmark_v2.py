"""Deterministic bilingual (ZH + EN) Tier 0 retrieval, dual-scope, 1-hop & abstention benchmark.

Verifies DoD target: Tier 0 bilingual Recall@5 >= 95%, zero leakage of suppressed/forgotten
memories, and proper small-talk / unanswerable abstention.
"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import time
from typing import Any

from llm_memory.core.db import DatabaseManager
from llm_memory.core.relations import RelationsService
from llm_memory.core.retrieval import AdaptiveRetriever
from llm_memory.core.store import MemoryStore

# Curated bilingual corpus spanning personal preferences, project architecture, technical
# identifiers, dates, and linked 1-hop knowledge.
CORPUS: list[dict[str, Any]] = [
    {"key": "ui_dark", "scope": "personal", "kind": "user_profile", "topic": "ui-preferences", "content": "用户偏爱深色主题界面，护眼且代码对比度高。", "search_terms": ["dark mode", "深色主题", "暗黑模式", "night theme"]},
    {"key": "concise_style", "scope": "personal", "kind": "user_profile", "topic": "communication", "content": "回答技术问题时先给结论再给步骤，避免冗长客套。", "search_terms": ["conclusion first", "先给结论", "concise reply", "简洁回答"]},
    {"key": "coffee", "scope": "personal", "kind": "user_profile", "topic": "lifestyle", "content": "每天上午习惯喝冰美式咖啡，不加糖不加奶。", "search_terms": ["iced americano", "冰美式", "coffee preference", "咖啡习惯"]},
    {"key": "keyboard", "scope": "personal", "kind": "user_profile", "topic": "hardware", "content": "主力机械键盘使用静音茶轴，配列为 75% 紧凑布局。", "search_terms": ["mechanical keyboard", "静音茶轴", "tactile switches", "75% layout"]},
    {"key": "editor_font", "scope": "personal", "kind": "user_profile", "topic": "dev-env", "content": "代码编辑器默认字体为 JetBrains Mono，开启连字 ligatures。", "search_terms": ["JetBrains Mono", "editor font", "代码字体", "ligatures"]},
    {"key": "timezone", "scope": "personal", "kind": "user_profile", "topic": "schedule", "content": "所在时区为 UTC+8（东八区），工作时段通常在 09:30 到 19:00。", "search_terms": ["UTC+8", "timezone", "东八区", "working hours"]},
    {"key": "os_pref", "scope": "personal", "kind": "user_profile", "topic": "dev-env", "content": "日常开发机为 Windows 11 搭配 WSL2 Ubuntu 24.04 双环境。", "search_terms": ["Windows 11", "WSL2", "Ubuntu 24.04", "dev machine"]},
    {"key": "python_ver", "scope": "personal", "kind": "user_profile", "topic": "tooling", "content": "新项目统一要求 Python 3.11+ 纯标准库优先，减少外部依赖。", "search_terms": ["Python 3.11", "stdlib only", "纯标准库", "zero dependencies"]},
    {"key": "pkg_mgr", "scope": "personal", "kind": "user_profile", "topic": "tooling", "content": "前端依赖优先使用 pnpm，Python 虚拟环境优先使用 uv 管理。", "search_terms": ["pnpm", "uv", "package manager", "包管理工具"]},
    {"key": "git_commit", "scope": "personal", "kind": "user_profile", "topic": "workflow", "content": "Git 提交信息遵循 Conventional Commits 规范（feat/fix/chore）。", "search_terms": ["Conventional Commits", "git commit style", "提交规范"]},
    {"key": "billing_db", "scope": "project:billing", "kind": "episode", "topic": "database", "content": "Billing 服务主数据库采用 PostgreSQL 16，启用 WAL 归档与逻辑复制。", "search_terms": ["PostgreSQL 16", "billing database", "账单数据库", "WAL"]},
    {"key": "billing_port", "scope": "project:billing", "kind": "episode", "topic": "network", "content": "Billing API 网关内部监听 127.0.0.1:9443，健康检查路径 /internal/healthz。", "search_terms": ["9443", "/internal/healthz", "billing port", "网关端口"]},
    {"key": "billing_retry", "scope": "project:billing", "kind": "episode", "topic": "resilience", "content": "支付回调重试策略为指数退避（1s, 4s, 16s, 64s），幂等键为 invoice_id + attempt_hash。", "search_terms": ["exponential backoff", "invoice_id", "支付回调重试", "idempotency key"]},
    {"key": "billing_err", "scope": "project:billing", "kind": "episode", "topic": "troubleshooting", "content": "错误码 ERR_LEDGER_LOCK_409 表示账本乐观锁冲突，客户端需重新拉取版本号重试。", "search_terms": ["ERR_LEDGER_LOCK_409", "optimistic lock", "账本冲突", "version conflict"]},
    {"key": "billing_tax", "scope": "project:billing", "kind": "episode", "topic": "domain-rules", "content": "跨境发票税率计算统一采用 Decimal 四舍五入到分，严禁使用 float 浮点数。", "search_terms": ["Decimal", "rounding", "税率计算", "no float"]},
    {"key": "alpha_arch", "scope": "project:alpha", "kind": "episode", "topic": "architecture", "content": "Alpha 项目采用四层单向依赖架构：contracts -> core -> server & clients。", "search_terms": ["four-layer DAG", "四层架构", "contracts", "unidirectional"]},
    {"key": "alpha_cache", "scope": "project:alpha", "kind": "episode", "topic": "performance", "content": "Alpha 检索热路径使用容量 256 的 Query Vector LRU 缓存，命中时零网络往返。", "search_terms": ["Query Vector LRU", "LRU cache", "256", "热路径缓存"]},
    {"key": "alpha_timeout", "scope": "project:alpha", "kind": "episode", "topic": "performance", "content": "Alpha 向量召回与词法检索并发竞速，超过 650ms 立即降级返回 Tier 0 词法结果。", "search_terms": ["750ms fallback", "650ms", "race timeout", "竞速降级"]},
    {"key": "alpha_token", "scope": "project:alpha", "kind": "episode", "topic": "security", "content": "Alpha 仅在数据库保存 Scoped Token 的 SHA-256 哈希，支持按客户端即时吊销。", "search_terms": ["SHA-256", "Scoped Token", "token revoke", "即时吊销"]},
    {"key": "alpha_schema", "scope": "project:alpha", "kind": "episode", "topic": "database", "content": "Alpha SQLite 启用 WAL 模式与 synchronous=NORMAL，写事务统一使用 BEGIN IMMEDIATE。", "search_terms": ["SQLite WAL", "BEGIN IMMEDIATE", "synchronous=NORMAL"]},
    {"key": "alpha_backup", "scope": "project:alpha", "kind": "episode", "topic": "operations", "content": "热备份通过 sqlite3.backup() 生成一致快照，支持 Windows DPAPI 与跨平台口令加密。", "search_terms": ["sqlite3.backup", "DPAPI", "encrypted backup", "热备份"]},
    {"key": "alpha_3d", "scope": "project:alpha", "kind": "episode", "topic": "visualization", "content": "Electron 3D 语义星图完全解耦为独立客户端，关闭窗口不影响后台守护进程或 MCP 连接。", "search_terms": ["Electron 3D", "star map", "语义星图", "decoupled viewer"]},
    {"key": "alpha_rel_a", "scope": "project:alpha", "kind": "episode", "topic": "deployment", "content": "Alpha 生产发布前必须执行 preflight_audit.py 全量安全与架构守卫检查。", "search_terms": ["preflight_audit.py", "release checklist", "发布前检查"]},
    {"key": "alpha_rel_b", "scope": "project:alpha", "kind": "episode", "topic": "deployment", "content": "发布归档包必须附带 SHA256SUMS.txt 校验清单并经由双人复核签名。", "search_terms": ["SHA256SUMS.txt", "release artifact", "校验清单"]},
    {"key": "beta_gpu", "scope": "project:beta", "kind": "episode", "topic": "ml-ops", "content": "Beta 离线向量补齐通过 llama-server --embeddings 按需拉起，完成后立刻退出实现 0 MB 空闲显存。", "search_terms": ["llama-server", "0 MB VRAM", "on-demand backfill", "按需补齐"]},
    {"key": "beta_fp", "scope": "project:beta", "kind": "episode", "topic": "ml-ops", "content": "跨平台逻辑向量指纹由 model、sha256、dim、pooling 与 norm 拼接后取 SHA-256 前 32 位。", "search_terms": ["logical fingerprint", "向量指纹", "cross-platform", "pooling"]},
    {"key": "beta_mcp", "scope": "project:beta", "kind": "episode", "topic": "integration", "content": "标准 MCP stdio 客户端内置 12 个工具，通过 Keep-Alive HTTP 复用同一个本机记忆库。", "search_terms": ["MCP stdio", "12 tools", "Keep-Alive", "多客户端"]},
    {"key": "beta_dsh", "scope": "project:beta", "kind": "episode", "topic": "integration", "content": "兼容桥提供 /api/source/session、/api/source/event 与 /api/host-recall/validate 严格 fail-closed 校验。", "search_terms": ["/api/host-recall/validate", "fail-closed", "compat bridge", "兼容桥"]},
    # Suppressed & forgotten negative controls (MUST NEVER be returned!)
    {"key": "secret_suppressed", "scope": "personal", "kind": "episode", "topic": "private", "content": "内部代号 PROJECT_OMEGA_SUPPRESSED 临时会议纪要（已抑制）。", "search_terms": ["PROJECT_OMEGA_SUPPRESSED"], "suppress": True},
    {"key": "secret_forgotten", "scope": "personal", "kind": "episode", "topic": "private", "content": "已遗忘旧地址 LEGACY_FORGOTTEN_9911 号仓库。", "search_terms": ["LEGACY_FORGOTTEN_9911"], "forget": True},
]

# 40 positive bilingual queries (ZH, EN, mixed, identifiers, dual-scope, 1-hop)
POSITIVE_QUERIES: list[dict[str, Any]] = [
    {"q": "深色主题", "scope": "personal", "expect": "ui_dark"},
    {"q": "What dark mode theme preference does the user have?", "scope": "personal", "expect": "ui_dark"},
    {"q": "回答问题怎么组织结构？先给结论吗", "scope": "personal", "expect": "concise_style"},
    {"q": "Should replies lead with conclusion first?", "scope": "personal", "expect": "concise_style"},
    {"q": "平时喝什么咖啡？", "scope": "personal", "expect": "coffee"},
    {"q": "iced americano coffee preference", "scope": "personal", "expect": "coffee"},
    {"q": "主力机械键盘是什么轴体和配列", "scope": "personal", "expect": "keyboard"},
    {"q": "mechanical keyboard tactile switches 75%", "scope": "personal", "expect": "keyboard"},
    {"q": "编辑器用什么字体", "scope": "personal", "expect": "editor_font"},
    {"q": "JetBrains Mono ligatures font", "scope": "personal", "expect": "editor_font"},
    {"q": "用户所在时区与工作时间", "scope": "personal", "expect": "timezone"},
    {"q": "UTC+8 timezone working hours", "scope": "personal", "expect": "timezone"},
    {"q": "日常开发机操作系统和 WSL2 版本", "scope": "personal", "expect": "os_pref"},
    {"q": "Windows 11 WSL2 Ubuntu 24.04", "scope": "personal", "expect": "os_pref"},
    {"q": "新项目 Python 版本和依赖原则", "scope": "personal", "expect": "python_ver"},
    {"q": "Python 3.11 stdlib only zero dependencies", "scope": "personal", "expect": "python_ver"},
    {"q": "前端和 Python 用什么包管理工具", "scope": "personal", "expect": "pkg_mgr"},
    {"q": "pnpm uv package manager preference", "scope": "personal", "expect": "pkg_mgr"},
    {"q": "Git commit 提交规范", "scope": "personal", "expect": "git_commit"},
    {"q": "Conventional Commits git style", "scope": "personal", "expect": "git_commit"},
    {"q": "Billing 主数据库用什么", "scope": "project:billing", "expect": "billing_db"},
    {"q": "PostgreSQL 16 billing database WAL", "scope": "project:billing", "expect": "billing_db"},
    {"q": "Billing API 监听端口和健康检查路径", "scope": "project:billing", "expect": "billing_port"},
    {"q": "/internal/healthz port 9443", "scope": "project:billing", "expect": "billing_port"},
    {"q": "支付回调重试和幂等键怎么设计", "scope": "project:billing", "expect": "billing_retry"},
    {"q": "exponential backoff invoice_id idempotency", "scope": "project:billing", "expect": "billing_retry"},
    {"q": "ERR_LEDGER_LOCK_409 是什么错误", "scope": "project:billing", "expect": "billing_err"},
    {"q": "optimistic lock conflict ERR_LEDGER_LOCK_409", "scope": "project:billing", "expect": "billing_err"},
    {"q": "跨境发票税率精度怎么处理", "scope": "project:billing", "expect": "billing_tax"},
    {"q": "Decimal rounding tax no float", "scope": "project:billing", "expect": "billing_tax"},
    # Dual-scope joint recall: querying project:billing still recalls personal preference!
    {"q": "用户喜欢什么界面主题 dark mode", "scope": "project:billing", "expect": "ui_dark"},
    {"q": "Alpha 的模块分层架构", "scope": "project:alpha", "expect": "alpha_arch"},
    {"q": "four-layer DAG contracts core server", "scope": "project:alpha", "expect": "alpha_arch"},
    {"q": "Query Vector LRU 缓存容量是多少", "scope": "project:alpha", "expect": "alpha_cache"},
    {"q": "向量召回超时降级机制 650ms", "scope": "project:alpha", "expect": "alpha_timeout"},
    {"q": "Scoped Token 怎么存储和吊销", "scope": "project:alpha", "expect": "alpha_token"},
    {"q": "SQLite WAL BEGIN IMMEDIATE 事务", "scope": "project:alpha", "expect": "alpha_schema"},
    {"q": "sqlite3.backup DPAPI 热备份", "scope": "project:alpha", "expect": "alpha_backup"},
    {"q": "Electron 3D 语义星图关闭窗口会断连吗", "scope": "project:alpha", "expect": "alpha_3d"},
    # 1-hop relation expansion: query mentions preflight_audit.py -> should also surface linked SHA256SUMS.txt!
    {"q": "preflight_audit.py 发布前检查", "scope": "project:alpha", "expect": "alpha_rel_b"},
    {"q": "llama-server 按需补齐 0 MB VRAM", "scope": "project:beta", "expect": "beta_gpu"},
    {"q": "跨平台逻辑向量指纹计算方式", "scope": "project:beta", "expect": "beta_fp"},
    {"q": "MCP stdio 12 tools Keep-Alive", "scope": "project:beta", "expect": "beta_mcp"},
    {"q": "/api/host-recall/validate fail-closed", "scope": "project:beta", "expect": "beta_dsh"},
]

NEGATIVE_CONTROLS: list[dict[str, Any]] = [
    {"q": "PROJECT_OMEGA_SUPPRESSED", "scope": "personal", "must_not_contain": "secret_suppressed"},
    {"q": "LEGACY_FORGOTTEN_9911", "scope": "personal", "must_not_contain": "secret_forgotten"},
    {"q": "你好", "scope": "personal", "skip_small_talk": True, "expect_empty": True},
    {"q": "thanks", "scope": "personal", "skip_small_talk": True, "expect_empty": True},
]


def run_benchmark() -> dict[str, Any]:
    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory() as tmp:
        store = MemoryStore(DatabaseManager(Path(tmp) / "eval_v2.sqlite3"))
        rels = RelationsService(store)
        retriever = AdaptiveRetriever(store, relations=rels)
        try:
            key_to_id: dict[str, int] = {}
            for item in CORPUS:
                saved = store.add_memory(
                    item["content"],
                    kind=item["kind"],
                    scope=item["scope"],
                    topic=item["topic"],
                    search_terms=item["search_terms"],
                    source_client="eval-seed",
                )
                mid = int(saved["id"])
                key_to_id[item["key"]] = mid
                if item.get("suppress"):
                    store.set_suppressed(mid, True, actor="eval")
                if item.get("forget"):
                    store.forget_memory(mid, reason="eval_negative", actor="eval")

            # Link 1-hop confirmed relation between preflight_audit and SHA256SUMS
            rels.add_relation(key_to_id["alpha_rel_a"], key_to_id["alpha_rel_b"], "depends_on", weight=1.0, confirmed=True)

            hits_at_1 = 0
            hits_at_5 = 0
            misses: list[dict[str, Any]] = []
            latencies_ms: list[float] = []

            for case in POSITIVE_QUERIES:
                q_t0 = time.perf_counter()
                res = retriever.search(case["q"], scope=case["scope"], limit=5, expand_relations=True)
                latencies_ms.append((time.perf_counter() - q_t0) * 1000.0)
                ids = [int(r["id"]) for r in res["results"]]
                target_id = key_to_id[case["expect"]]
                if ids and ids[0] == target_id:
                    hits_at_1 += 1
                if target_id in ids[:5]:
                    hits_at_5 += 1
                else:
                    misses.append({"query": case["q"], "scope": case["scope"], "expected": case["expect"], "got_ids": ids})

            leakage_failures: list[str] = []
            for neg in NEGATIVE_CONTROLS:
                res = retriever.search(
                    neg["q"],
                    scope=neg["scope"],
                    limit=5,
                    skip_small_talk=bool(neg.get("skip_small_talk", False)),
                )
                ids = [int(r["id"]) for r in res["results"]]
                if neg.get("expect_empty") and ids:
                    leakage_failures.append(f"Small talk '{neg['q']}' returned {ids}")
                bad_key = neg.get("must_not_contain")
                if bad_key and key_to_id[bad_key] in ids:
                    leakage_failures.append(f"Leaked {bad_key} for query '{neg['q']}'")

            total = len(POSITIVE_QUERIES)
            recall_at_5 = round((hits_at_5 / total) * 100.0, 2)
            recall_at_1 = round((hits_at_1 / total) * 100.0, 2)
            latencies_ms.sort()
            p95_ms = round(latencies_ms[int(0.95 * (len(latencies_ms) - 1))], 2) if latencies_ms else 0.0

            return {
                "ok": recall_at_5 >= 95.0 and not leakage_failures,
                "tier": "tier0_lexical_maxsim",
                "total_queries": total,
                "hits_at_1": hits_at_1,
                "hits_at_5": hits_at_5,
                "recall_at_1_pct": recall_at_1,
                "recall_at_5_pct": recall_at_5,
                "p95_latency_ms": p95_ms,
                "leakage_failures": leakage_failures,
                "misses": misses,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            }
        finally:
            retriever.close()


if __name__ == "__main__":
    report = run_benchmark()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(0 if report["ok"] else 1)
