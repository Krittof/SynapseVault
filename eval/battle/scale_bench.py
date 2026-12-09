"""Scale, latency, disk footprint, and memory RSS benchmark for SynapseVault Tier 0.

Measures write throughput (writes/s), Recall P50/P95 (ms), SQLite file size (KB),
and process RSS (MB) at N = 100, 500, 2000, 5000 memories.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import random
import tempfile
import time
from typing import Any

from llm_memory import __version__
from llm_memory.core.db import DatabaseManager
from llm_memory.core.relations import RelationsService
from llm_memory.core.retrieval import AdaptiveRetriever
from llm_memory.core.store import MemoryStore
from llm_memory.server.lifecycle import rss_mb

_TOPICS = ("database", "network", "security", "ci", "frontend", "ops", "workflow", "caching")
_SCOPES = ("personal", "project:alpha", "project:beta", "project:gamma")


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(round((pct / 100.0) * (len(s) - 1)))))
    return round(s[idx], 3)


def benchmark_scale_point(n_items: int, *, queries: int = 40, seed: int = 42) -> dict[str, Any]:
    rng = random.Random(20261209 + seed * 101 + n_items)
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / f"scale_{n_items}.sqlite3"
        store = MemoryStore(DatabaseManager(db_path))
        rels = RelationsService(store)
        retriever = AdaptiveRetriever(store, relations=rels)
        try:
            t_w0 = time.perf_counter()
            probe_terms: list[tuple[str, str]] = []
            for i in range(n_items):
                sc = _SCOPES[i % len(_SCOPES)]
                tp = _TOPICS[i % len(_TOPICS)]
                code = f"SVC_{tp.upper()}_{i:04d}"
                port = 8000 + (i % 900)
                content = f"Service {code} in {sc} handles {tp} traffic on port {port} with WAL and retry policy #{i}."
                store.add_memory(
                    content,
                    scope=sc,
                    kind="episode" if sc != "personal" else "user_profile",
                    topic=tp,
                    search_terms=[code, tp, f"port {port}"],
                    pinned=(i < 2),
                    source_client="scale_bench",
                )
                if i % max(1, n_items // queries) == 0 and len(probe_terms) < queries:
                    probe_terms.append((f"{code} {tp} port {port}", sc))
            write_s = max(1e-6, time.perf_counter() - t_w0)

            lat_ms: list[float] = []
            hits = 0
            for q_text, sc in probe_terms:
                code = q_text.split()[0]
                t0 = time.perf_counter()
                res = retriever.search(q_text, scope=sc, include_personal=True, limit=5, mmr=True, record_trace=False)
                lat_ms.append((time.perf_counter() - t0) * 1000.0)
                if any(code in str(it.get("content") or "") for it in res.get("results", [])):
                    hits += 1

            db_kb = round(db_path.stat().st_size / 1024.0, 1) if db_path.is_file() else 0.0
            return {
                "n_memories": n_items,
                "write_total_s": round(write_s, 3),
                "writes_per_sec": round(n_items / write_s, 1),
                "queries": len(probe_terms),
                "recall_at_5": round(hits / max(1, len(probe_terms)), 4),
                "recall_p50_ms": _percentile(lat_ms, 50),
                "recall_p95_ms": _percentile(lat_ms, 95),
                "db_size_kb": db_kb,
                "process_rss_mb": rss_mb(),
            }
        finally:
            retriever.close()


def run_scale_suite(sizes: list[int] = (100, 500, 2000, 5000)) -> dict[str, Any]:  # type: ignore[assignment]
    points = [benchmark_scale_point(int(n)) for n in sizes]
    return {
        "meta": {
            "synapsevault_version": __version__,
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "sizes": [int(n) for n in sizes],
        },
        "points": points,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run SynapseVault Tier 0 scale & latency benchmark")
    ap.add_argument("--sizes", default="100,500,2000,5000", help="Comma-separated memory counts")
    ap.add_argument("--out", default="", help="Optional output JSON file path")
    args = ap.parse_args(argv)
    sizes = [int(x.strip()) for x in args.sizes.split(",") if x.strip()]
    res = run_scale_suite(sizes)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(res, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
