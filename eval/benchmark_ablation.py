"""Structured ablation benchmark for SynapseVault v1.1.

Directly evaluates SynapseVault v1.1 against structured retrieval baselines (not just raw history):
  - Baseline A: Top-10 unfiltered lexical retrieval (high token overhead)
  - Baseline B: Top-3 nearest-neighbor lexical (no MMR, no guaranteed guardrail slot)
  - SynapseVault v1.1: Top-3 + MMR diversity reranking + guaranteed pinned guardrail + recall_traces

Measures:
  1. Multi-fact coverage on compound queries with near-duplicate clusters (parallel facts retained)
  2. Critical project guardrail adherence (pinned rule retention under tight Top-3 budget)
  3. Bi-temporal `as_of` accuracy (point-in-time validity without stale-fact bleed)
  4. Avg injected tokens per turn (approx len/4 + CJK char weighting) & P95 latency
  5. Audit trace completeness (100% trace_id + versioned provenance)
"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import time
from typing import Any

from llm_memory.core.db import DatabaseManager
from llm_memory.core.recall_trace import RecallTraceService
from llm_memory.core.relations import RelationsService
from llm_memory.core.retrieval import AdaptiveRetriever
from llm_memory.core.store import MemoryStore


def _est_tokens(text: str) -> int:
    if not text:
        return 0
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - cjk
    return max(1, int(cjk * 1.1 + other / 4.0))


def _seed_ablation_corpus(store: MemoryStore) -> dict[str, Any]:
    # Critical project guardrail (pinned=True)
    guard = store.add_memory(
        "CRITICAL GUARDRAIL: Production checkout DB migrations must run via Alembic dry-run first; never run DROP TABLE.",
        scope="project:shop",
        kind="episode",
        topic="guardrail",
        search_terms=["guardrail", "Alembic", "checkout DB", "migration"],
        pinned=True,
        importance=2.0,
        source_client="cursor",
    )

    clusters: list[dict[str, Any]] = []
    # 6 compound-query scenarios, each having 3 near-duplicate paraphrases of Fact A + 1 distinct Fact B
    scenarios = [
        (
            "cache_and_pool",
            "cache",
            [
                "Checkout stack caching layer uses Redis 7 cluster on port 6379 with TLS enabled for carts.",
                "Checkout stack cache cluster runs Redis 7 on port 6379 with TLS enabled for shopping carts.",
                "Checkout stack cache service uses Redis 7 cluster port 6379 with TLS for cart sessions.",
            ],
            "database",
            "Checkout stack PostgreSQL pool uses PgBouncer transaction pooling capped at 25 connections.",
            ["checkout stack", "Redis 7", "port 6379", "cache"],
            ["checkout stack", "PostgreSQL", "PgBouncer", "pool"],
            "checkout stack Redis cache port 6379 and PostgreSQL pool",
        ),
        (
            "auth_and_rate",
            "auth",
            [
                "Gateway security validates JWT RS256 access tokens with 15 minute expiry via JWKS endpoint.",
                "Gateway security verifies JWT RS256 bearer tokens with 15 min TTL against JWKS keys.",
                "Gateway security checks RS256 JWT access tokens with 15 minute expiration using JWKS.",
            ],
            "ratelimit",
            "Gateway security enforces token-bucket rate limit at 120 req/min per IP with HTTP 429 Retry-After.",
            ["gateway security", "JWT RS256", "JWKS", "tokens"],
            ["gateway security", "rate limit", "120 req/min", "429"],
            "gateway security JWT RS256 JWKS and rate limit 429",
        ),
        (
            "ci_and_release",
            "ci",
            [
                "Release pipeline runs pytest unit matrix across Python 3.11 and 3.12 on Linux and Windows.",
                "Release pipeline executes pytest test matrix for Python 3.11 and 3.12 on Windows and Linux.",
                "Release pipeline runs pytest CI matrix across Python 3.11/3.12 on Linux/Windows runners.",
            ],
            "signing",
            "Release pipeline attaches Cosign keyless signatures and SHA256SUMS.txt to every GitHub release.",
            ["release pipeline", "pytest", "Python 3.11", "matrix"],
            ["release pipeline", "Cosign", "SHA256SUMS.txt", "signature"],
            "release pipeline pytest Python 3.11 matrix and Cosign SHA256SUMS",
        ),
        (
            "obs_and_alert",
            "tracing",
            [
                "Observability stack exports OpenTelemetry traces over OTLP gRPC to collector port 4317.",
                "Observability stack sends OpenTelemetry spans via OTLP gRPC to local collector port 4317.",
                "Observability stack ships OpenTelemetry tracing over OTLP gRPC on collector port 4317.",
            ],
            "alerting",
            "Observability stack pages PagerDuty when checkout 5xx error ratio exceeds 0.5% for 5 minutes.",
            ["observability stack", "OpenTelemetry", "OTLP", "4317"],
            ["observability stack", "PagerDuty", "5xx", "alert"],
            "observability stack OpenTelemetry OTLP 4317 and PagerDuty 5xx",
        ),
        (
            "queue_and_dlq",
            "queue",
            [
                "Order worker consumes RabbitMQ quorum queues with prefetch_count=16 and manual ack.",
                "Order worker reads RabbitMQ quorum queue messages using prefetch_count=16 and manual ack.",
                "Order worker subscribes to RabbitMQ quorum queues at prefetch_count=16 with manual ack.",
            ],
            "dlq",
            "Order worker routes poison messages after 5 retries into dead-letter queue orders.dlq with Slack alert.",
            ["order worker", "RabbitMQ", "quorum", "prefetch_count"],
            ["order worker", "dead-letter", "orders.dlq", "retries"],
            "order worker RabbitMQ quorum prefetch_count and dead-letter orders.dlq",
        ),
        (
            "zh_deploy_and_backup",
            "deploy",
            [
                "商城部署规范要求前端构建产物统一输出到 dist 目录并开启 Brotli 静态压缩。",
                "商城部署规范规定前端打包产物输出至 dist 目录并启用 Brotli 压缩。",
                "商城部署规范要求前端构建目录为 dist 并开启 Brotli 静态资源压缩。",
            ],
            "backup",
            "商城部署规范要求每日凌晨 03:00 执行加密热备份并同步校验码到异地只读桶。",
            ["商城部署规范", "dist", "Brotli", "前端构建"],
            ["商城部署规范", "03:00", "加密热备份", "校验码"],
            "商城部署规范 dist Brotli 前端构建 和 03:00 加密热备份",
        ),
    ]

    for name, topic_a, dupes_a, topic_b, fact_b, terms_a, terms_b, query in scenarios:
        a_ids = [
            int(
                store.add_memory(
                    txt, scope="project:shop", kind="episode", topic=topic_a, search_terms=terms_a, source_client="codex"
                )["id"]
            )
            for txt in dupes_a
        ]
        b_id = int(
            store.add_memory(
                fact_b, scope="project:shop", kind="episode", topic=topic_b, search_terms=terms_b, source_client="claude-code"
            )["id"]
        )
        clusters.append({"name": name, "query": query, "a_ids": set(a_ids), "b_id": b_id})

    # Bi-temporal supersession scenarios
    t0, t1, t2 = 1_700_000_000.0, 1_710_000_000.0, 1_720_000_000.0
    bt_cases = []
    for idx, (old_txt, new_txt, q_txt, terms) in enumerate(
        [
            (
                "Shop search backend ran Elasticsearch 7.17 cluster before Q2 migration.",
                "Shop search backend migrated to Meilisearch 1.11 in Q2 for lower RAM.",
                "shop search backend engine",
                ["shop search backend", "Elasticsearch", "Meilisearch"],
            ),
            (
                "Shop billing currency rounding used legacy banker half-even mode v1.",
                "Shop billing currency rounding switched to statutory half-up Decimal mode v2.",
                "shop billing currency rounding mode",
                ["shop billing currency rounding", "Decimal", "rounding"],
            ),
        ]
    ):
        old_m = store.add_memory(
            old_txt, scope="project:shop", topic=f"bt_{idx}", search_terms=terms,
            valid_from=t0, valid_until=t1, event_time=t0,
        )
        new_m = store.add_memory(
            new_txt, scope="project:shop", topic=f"bt_{idx}", search_terms=terms,
            valid_from=t1, valid_until=None, event_time=t1,
        )
        bt_cases.append({"query": q_txt, "old_id": int(old_m["id"]), "new_id": int(new_m["id"]), "t_past": (t0 + t1) / 2.0, "t_now": t2})

    return {"guard_id": int(guard["id"]), "clusters": clusters, "bitemporal": bt_cases}


def run_ablation() -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="llmmem-ablation-") as tmp:
        db = DatabaseManager(Path(tmp) / "ablation.sqlite3")
        store = MemoryStore(db)
        rels = RelationsService(store)
        traces = RecallTraceService(db)
        ret = AdaptiveRetriever(store, relations=rels, trace_store=traces)
        try:
            seeded = _seed_ablation_corpus(store)
            guard_id = seeded["guard_id"]
            clusters = seeded["clusters"]

            def _eval_mode(mode: str) -> dict[str, Any]:
                both_facts = 0
                guard_hits = 0
                tokens: list[int] = []
                latencies: list[float] = []
                traced = 0
                for sc in clusters:
                    t0 = time.perf_counter()
                    if mode == "top10_lexical":
                        res = ret.search(sc["query"], scope="project:shop", limit=10, mmr=False, record_trace=False)
                        items = res["results"]
                        has_trace = False
                    elif mode == "top3_no_mmr":
                        res = ret.search(sc["query"], scope="project:shop", limit=3, mmr=False, record_trace=False)
                        items = res["results"]
                        has_trace = False
                    else:
                        # SynapseVault v1.1: 1 guaranteed guardrail + 3 MMR dynamic slots (limit=4, or top-3 MMR in pure search)
                        pkt = ret.build_recall_packet(
                            sc["query"], scope="project:shop", limit=4, max_guaranteed=1,
                            mmr=True, mmr_lambda=0.65, record_trace=True,
                            trace_client="ablation", trace_channel="hook_inject",
                        )
                        items = pkt["items"]
                        has_trace = bool(pkt.get("trace_id"))
                    latencies.append((time.perf_counter() - t0) * 1000.0)
                    ids = {int(it["id"]) for it in items}
                    if (ids & sc["a_ids"]) and (sc["b_id"] in ids):
                        both_facts += 1
                    if guard_id in ids:
                        guard_hits += 1
                    if has_trace:
                        traced += 1
                    text_blob = "\n".join(str(it.get("content") or "") for it in items)
                    tokens.append(_est_tokens(text_blob))

                latencies.sort()
                p95 = latencies[int(0.95 * (len(latencies) - 1))] if latencies else 0.0
                n = len(clusters)
                return {
                    "multi_fact_coverage_pct": round(100.0 * both_facts / n, 1),
                    "guardrail_adherence_pct": round(100.0 * guard_hits / n, 1),
                    "avg_injected_tokens": round(sum(tokens) / n, 1),
                    "p95_latency_ms": round(p95, 2),
                    "trace_audit_pct": round(100.0 * traced / n, 1),
                }

            top10 = _eval_mode("top10_lexical")
            top3_nommr = _eval_mode("top3_no_mmr")
            v11 = _eval_mode("synapsevault_v1_1")

            # Also measure pure Top-3 MMR vs Top-3 No-MMR on the exact same 3-slot budget (without guardrail)
            pure_mmr_both = 0
            for sc in clusters:
                res = ret.search(sc["query"], scope="project:shop", limit=3, mmr=True, mmr_lambda=0.65)
                ids = {int(it["id"]) for it in res["results"]}
                if (ids & sc["a_ids"]) and (sc["b_id"] in ids):
                    pure_mmr_both += 1
            pure_top3_mmr_pct = round(100.0 * pure_mmr_both / len(clusters), 1)

            # Bi-temporal accuracy
            bt_pass, bt_total = 0, 0
            for bt in seeded["bitemporal"]:
                bt_total += 2
                r_past = ret.search(bt["query"], scope="project:shop", limit=3, as_of=bt["t_past"])
                r_now = ret.search(bt["query"], scope="project:shop", limit=3, as_of=bt["t_now"])
                if r_past["results"] and int(r_past["results"][0]["id"]) == bt["old_id"]:
                    bt_pass += 1
                if r_now["results"] and int(r_now["results"][0]["id"]) == bt["new_id"]:
                    bt_pass += 1
            bt_acc = round(100.0 * bt_pass / bt_total, 1)

            ok = (
                v11["multi_fact_coverage_pct"] == 100.0
                and pure_top3_mmr_pct == 100.0
                and top3_nommr["multi_fact_coverage_pct"] < pure_top3_mmr_pct
                and v11["guardrail_adherence_pct"] == 100.0
                and v11["trace_audit_pct"] == 100.0
                and bt_acc == 100.0
            )
            return {
                "ok": ok,
                "scenarios": len(clusters),
                "baselines": {
                    "top10_unfiltered_lexical": top10,
                    "top3_no_mmr_no_guardrail": top3_nommr,
                    "top3_pure_mmr_multi_fact_pct": pure_top3_mmr_pct,
                    "synapsevault_v1_1_mmr_guardrail_trace": v11,
                },
                "bitemporal_accuracy_pct": bt_acc,
                "token_savings_vs_top10_pct": round(
                    100.0 * (1.0 - v11["avg_injected_tokens"] / max(1.0, top10["avg_injected_tokens"])), 1
                ),
            }
        finally:
            ret.close()


if __name__ == "__main__":
    report = run_ablation()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(0 if report["ok"] else 1)
