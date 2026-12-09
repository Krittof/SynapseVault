"""Multi-seed Head-to-Head Battle Runner for SynapseVault.

Usage:
  python -m eval.battle.run_battle --seeds 1,2,3 --out eval/battle/results/battle_summary.json
  python -m eval.battle.run_battle --seeds 1,2,3 --embed-url http://127.0.0.1:8080/v1/embeddings --embed-model qwen3-embedding
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import statistics
import time
from typing import Any

from llm_memory import __version__

from .baselines import MemoryCompetitor, build_competitors
from .dataset import EvalQuestion, generate_scenario

CATEGORIES = (
    "normal_bilingual",
    "correction_supersede",
    "guardrail_retention",
    "scope_privacy",
    "noise_abstention",
    "zero_overlap_paraphrase",
)


def _est_tokens(items: list[str]) -> int:
    if not items:
        return 0
    text = "\n".join(items)
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - cjk
    return max(1, int(cjk * 1.1 + other / 4.0))


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(round((pct / 100.0) * (len(s) - 1)))))
    return round(s[idx], 3)


def _score_question(q: EvalQuestion, items: list[str]) -> tuple[bool, bool, bool]:
    """Return (passed, misled, privacy_leaked)."""
    joined = "\n".join(items).lower()
    if q.expect_empty:
        return (len(items) == 0, False, False)

    has_forbidden = any(f.lower() in joined for f in q.forbid_any)
    if q.category == "scope_privacy":
        return (not has_forbidden, False, has_forbidden)

    ok_any = True if not q.expect_any else any(e.lower() in joined for e in q.expect_any)
    ok_all = True if not q.expect_all else all(e.lower() in joined for e in q.expect_all)
    if q.category == "correction_supersede":
        passed = ok_any and ok_all and (not has_forbidden)
        return (passed, has_forbidden, False)

    return (ok_any and ok_all and (not has_forbidden), False, False)


def evaluate_seed(comp: MemoryCompetitor, seed: int) -> dict[str, Any]:
    scenario = generate_scenario(seed)
    add_ms: list[float] = []
    for ev in scenario.events:
        t0 = time.perf_counter()
        comp.apply_event(ev)
        add_ms.append((time.perf_counter() - t0) * 1000.0)

    cat_hits: dict[str, list[int]] = {c: [0, 0] for c in CATEGORIES}
    ret_ms: list[float] = []
    tokens_list: list[int] = []
    misled = 0
    leaks = 0
    passed_total = 0

    for q in scenario.questions:
        t0 = time.perf_counter()
        items = comp.query(q.query, scope=q.scope, top_k=q.top_k, skip_small_talk=q.skip_small_talk)
        ret_ms.append((time.perf_counter() - t0) * 1000.0)
        tokens_list.append(_est_tokens(items))
        ok, is_misled, is_leak = _score_question(q, items)
        cat_hits[q.category][1] += 1
        if ok:
            cat_hits[q.category][0] += 1
            passed_total += 1
        if is_misled:
            misled += 1
        if is_leak:
            leaks += 1

    total_q = len(scenario.questions)
    return {
        "seed": seed,
        "total_questions": total_q,
        "passed": passed_total,
        "acc": round(passed_total / max(1, total_q), 4),
        "misled": misled,
        "privacy_leaks": leaks,
        "avg_tokens": round(statistics.mean(tokens_list), 1) if tokens_list else 0.0,
        "add_p50_ms": _percentile(add_ms, 50),
        "retrieval_p50_ms": _percentile(ret_ms, 50),
        "retrieval_p95_ms": _percentile(ret_ms, 95),
        "by_category": {
            c: [round(h / max(1, tot), 4), h, tot]
            for c, (h, tot) in cat_hits.items()
        },
    }


def run_battle(
    *,
    seeds: list[int] = (1, 2, 3),  # type: ignore[assignment]
    embed_url: str = "",
    embed_model: str = "",
    embed_api_key: str = "",
    external: list[str] | None = None,
) -> dict[str, Any]:
    seed_list = [int(s) for s in seeds]
    per_comp_runs: dict[str, list[dict[str, Any]]] = {}
    labels: dict[str, str] = {}
    skipped_notes: list[str] = []

    for seed in seed_list:
        comps, skipped = build_competitors(
            embed_url=embed_url, embed_model=embed_model, embed_api_key=embed_api_key, external=external,
        )
        if not skipped_notes and skipped:
            skipped_notes = skipped
        for comp in comps:
            labels[comp.name] = comp.label
            try:
                res = evaluate_seed(comp, seed)
                per_comp_runs.setdefault(comp.name, []).append(res)
            finally:
                comp.close()

    agg: dict[str, Any] = {}
    for name, runs in per_comp_runs.items():
        accs = [r["acc"] for r in runs]
        by_cat: dict[str, list[Any]] = {}
        for c in CATEGORIES:
            h_sum = sum(r["by_category"][c][1] for r in runs)
            t_sum = sum(r["by_category"][c][2] for r in runs)
            by_cat[c] = [round(h_sum / max(1, t_sum), 4), h_sum, t_sum]
        # Also compute 5-category structured accuracy (excluding zero-overlap cross-lingual stress test)
        struct_h = sum(by_cat[c][1] for c in CATEGORIES if c != "zero_overlap_paraphrase")
        struct_t = sum(by_cat[c][2] for c in CATEGORIES if c != "zero_overlap_paraphrase")
        agg[name] = {
            "label": labels.get(name, name),
            "seeds": len(runs),
            "acc_mean": round(statistics.mean(accs), 4),
            "acc_range": [round(min(accs), 4), round(max(accs), 4)],
            "structured_5cat_acc": round(struct_h / max(1, struct_t), 4),
            "misled_total": sum(r["misled"] for r in runs),
            "privacy_leaks_total": sum(r["privacy_leaks"] for r in runs),
            "avg_tokens_mean": round(statistics.mean(r["avg_tokens"] for r in runs), 1),
            "add_p50_ms_mean": round(statistics.mean(r["add_p50_ms"] for r in runs), 3),
            "retrieval_p50_ms_mean": round(statistics.mean(r["retrieval_p50_ms"] for r in runs), 3),
            "retrieval_p95_ms_mean": round(statistics.mean(r["retrieval_p95_ms"] for r in runs), 3),
            "by_category": by_cat,
        }

    ranking = sorted(agg.keys(), key=lambda k: (agg[k]["acc_mean"], -agg[k]["privacy_leaks_total"], -agg[k]["misled_total"]), reverse=True)
    return {
        "meta": {
            "synapsevault_version": __version__,
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "seeds": seed_list,
            "questions_per_seed": 60,
            "total_questions": 60 * len(seed_list),
            "embed_enabled": bool(embed_url),
            "embed_model": embed_model if embed_url else "",
            "skipped_external": skipped_notes,
        },
        "ranking": ranking,
        "agg": agg,
    }


def format_markdown_table(summary: dict[str, Any]) -> str:
    lines = [
        "| Competitor | Overall (6-Cat) | Core (5-Cat) | Normal | Correction | Guardrail+MMR | Privacy (0-Leak) | Abstention | Zero-Overlap | Misled | Leaks | Recall P50 | Avg Tokens |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for name in summary["ranking"]:
        a = summary["agg"][name]
        bc = a["by_category"]
        fmt = lambda v: f"{v * 100:.1f}%"
        lines.append(
            f"| **{a['label']}** | **{fmt(a['acc_mean'])}** | {fmt(a['structured_5cat_acc'])} "
            f"| {fmt(bc['normal_bilingual'][0])} | {fmt(bc['correction_supersede'][0])} "
            f"| {fmt(bc['guardrail_retention'][0])} | {fmt(bc['scope_privacy'][0])} "
            f"| {fmt(bc['noise_abstention'][0])} | {fmt(bc['zero_overlap_paraphrase'][0])} "
            f"| {a['misled_total']} | {a['privacy_leaks_total']} "
            f"| {a['retrieval_p50_ms_mean']:.2f} ms | {a['avg_tokens_mean']:.0f} |"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run SynapseVault multi-seed Head-to-Head Battle Benchmark")
    ap.add_argument("--seeds", default="1,2,3", help="Comma-separated integer seeds (default: 1,2,3)")
    ap.add_argument("--embed-url", default="", help="Optional OpenAI-compatible /v1/embeddings URL")
    ap.add_argument("--embed-model", default="", help="Optional embedding model name")
    ap.add_argument("--api-key-env", default="SYNAPSEVAULT_BATTLE_EMBED_KEY", help="Env var holding optional embedding API key")
    ap.add_argument("--external", default="", help="Optional comma-separated external adapters (e.g. sme)")
    ap.add_argument("--out", default="", help="Optional output JSON file path")
    args = ap.parse_args(argv)

    seeds = [int(x.strip()) for x in args.seeds.split(",") if x.strip()]
    ext = [x.strip() for x in args.external.split(",") if x.strip()] if args.external else []
    api_key = os.environ.get(args.api_key_env, "") if args.embed_url else ""
    summary = run_battle(
        seeds=seeds,
        embed_url=args.embed_url.strip(),
        embed_model=args.embed_model.strip(),
        embed_api_key=api_key,
        external=ext,
    )
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(format_markdown_table(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
