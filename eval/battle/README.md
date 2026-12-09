# SynapseVault Head-to-Head Battle & Scale Benchmark Suite (`eval/battle/`)

A 100% deterministic, zero-dependency, multi-seed benchmark suite comparing **SynapseVault** against standard retrieval baselines (**BM25 Bigram**, **Bare Cosine RAG**, **Naive Recency Window**) — plus optional plug-in adapters for **Tier 1 live embeddings** (`--embed-url`) and external engines (`--external sme`).

> **Design rule**: Single-seed scores are never used for conclusions. All numbers below are aggregated across **3 independent deterministic seeds** (`60 questions × 3 seeds = 180 queries`) with **40 realistic distractors per seed** and **zero artificial cherry-picking** (including an explicit zero-lexical-overlap stress test where Tier 0 honestly scores `0.0%` to show why optional Tier 1 semantic fallback exists).

---

## 1. Multi-Seed Head-to-Head Results (3 Seeds · 180 Queries · Pure Offline)

Reproduce locally in ~2 seconds with zero `pip install` and zero API keys:

```bash
python -m eval.battle.run_battle --seeds 1,2,3 --out eval/battle/results/battle_summary.json
```

| Competitor | Overall (6-Cat) | Core (5-Cat) | Normal | Correction | Guardrail+MMR | Privacy (0-Leak) | Abstention | Zero-Overlap | Misled | Leaks | Recall P50 | Avg Tokens |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **SynapseVault Tier 0 (0-Model)** | **85.0%** | **94.4%** | 100.0% | **91.7%** | **90.0%** | **100.0%** | **87.5%** | 0.0% | **0** | **0** | 10.29 ms | **55** |
| **BM25 Bigram (Standard Lexical)** | **31.7%** | 35.2% | 100.0% | 0.0% | 50.0% | 0.0% | 0.0% | 0.0% | 36 | 30 | 0.34 ms | 78 |
| **Bare RAG (Cosine Top-K)** | **31.7%** | 35.2% | 100.0% | 0.0% | 50.0% | 0.0% | 0.0% | 0.0% | 36 | 30 | 0.53 ms | 78 |
| **Naive Recency Window (Last-K)** | **16.7%** | 18.5% | 0.0% | 0.0% | 0.0% | 100.0% | 0.0% | 0.0% | 0 | 0 | 0.00 ms | 105 |

Raw JSON: [`results/battle_summary.json`](results/battle_summary.json)

### Honest Reading of Every Column
1. **Normal Bilingual (`100.0%`)**: All lexical/cosine baselines can find simple factual lookups when keywords overlap — which is why toy benchmarks that only test simple lookups hide real-world failures.
2. **Correction / Supersede (`91.7%`, `0` Misled vs `36` Misled)**: When a user updates a port, database, or package manager, append-only BM25 and Bare RAG return BOTH the stale v1 and new v2 facts (**36/36 misled**). SynapseVault's versioned `correct_memory` + `supersedes` lifecycle drops stale values (`0` misled). The 1 remaining miss per seed (`91.7%`) is an honest pure-lexical English inflection mismatch (`caching` vs `cache` without stemming).
3. **Guardrail + MMR Compound (`90.0%` vs `50.0%`)**: Under a tight Top-4 budget surrounded by 3 near-duplicate paraphrases, SynapseVault preserves the `pinned` project redline and surfaces parallel facts via MMR.
4. **Scope & Privacy Isolation (`100.0%`, `0` Leaks vs `30` Leaks)**: Suppressed drafts, forgotten tombstones, and other projects' secrets (`project:beta` / `project:gamma`) never leak into `project:alpha`.
5. **Small-Talk Abstention (`87.5%` vs `0.0%`)**: When realistic logs contain filler words (`ok`, `thanks`, `好的`, `收到`), BM25 and Bare RAG inject 4 irrelevant memories on every greeting, wasting tokens (`78` vs `55` avg tokens/turn). SynapseVault abstains cleanly on 7/8 fillers (leaving `"got it"` as an honest edge case).
6. **Zero-Overlap Cross-Lingual Paraphrase (`0.0%` in Tier 0 — Honest Ceiling)**: These 6 queries store pure Chinese memories with **zero English `search_terms`** and query in English synonyms (e.g., `"每天早上习惯喝一杯不加糖的冰美式咖啡"` queried via `"What cold caffeinated beverage do I drink every morning?"`). Pure lexical Tier 0 cannot bridge zero lexical overlap — this is the exact blind spot designed for **optional Tier 1A/1B semantic fallback** (run with `--embed-url` below).

---

## 2. Scale, Latency & Memory Footprint (`100 → 5,000` Memories)

Reproduce locally:

```bash
python -m eval.battle.scale_bench --sizes 100,500,2000,5000 --out eval/battle/results/scale_summary.json
```

| Memories (`N`) | Recall@5 | Write Speed | Recall P50 | Recall P95 | SQLite Size | Process RSS | GPU VRAM |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `100` | **100.0%** | `161.1 writes/s` | `8.52 ms` | `9.74 ms` | `268 KB` | `12.6 MB` | **`0 MB`** |
| `500` | **100.0%** | `89.3 writes/s` | `12.49 ms` | `14.00 ms` | `616 KB` | `14.3 MB` | **`0 MB`** |
| `2,000` | **100.0%** | `96.2 writes/s` | `56.76 ms` | `61.21 ms` | `1.9 MB` | `18.3 MB` | **`0 MB`** |
| `5,000` | **100.0%** | `99.8 writes/s` | `211.75 ms` | `235.42 ms` | `4.6 MB` | `27.4 MB` | **`0 MB`** |

Raw JSON: [`results/scale_summary.json`](results/scale_summary.json)

---

## 3. Running Live Tier 1 Embedding & External Competitor Battles

To compare **SynapseVault Tier 1 Hybrid RRF** vs **Bare Embedding RAG** under the **exact same embedding model** (local `llama-server`, Ollama, or any OpenAI-compatible `/v1/embeddings` endpoint):

```bash
# Local llama-server / Ollama example (no API key needed)
python -m eval.battle.run_battle \
  --seeds 1,2,3 \
  --embed-url http://127.0.0.1:8080/v1/embeddings \
  --embed-model Qwen3-Embedding-0.6B-Q8_0

# Cloud OpenAI-compatible example (API key read strictly from env var)
SYNAPSEVAULT_BATTLE_EMBED_KEY=sk-... python -m eval.battle.run_battle \
  --seeds 1,2,3 \
  --embed-url https://api.siliconflow.cn/v1/embeddings \
  --embed-model BAAI/bge-m3

# Include optional external competitor if installed in your venv (e.g. spatial-memory-engine)
python -m eval.battle.run_battle --seeds 1,2,3 --external sme
```
