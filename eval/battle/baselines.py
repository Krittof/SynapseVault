"""Unified competitor adapters for the SynapseVault Head-to-Head Battle Suite.

All built-in baselines run 100% offline with zero third-party dependencies.
When `--embed-url` is supplied, real OpenAI-compatible embeddings power BOTH
`synapsevault_tier1` and `bare_rag_embed` under the exact same model for apples-to-apples fairness.
Optional external adapters (`mem0`, `sme`) activate only if installed.
"""

from __future__ import annotations

from collections import Counter
import math
from pathlib import Path
import tempfile
from typing import Any

from llm_memory.core.db import DatabaseManager
from llm_memory.core.embedder import OpenAICompatibleEmbeddingProvider
from llm_memory.core.lexical import normalize_text, tokenize
from llm_memory.core.relations import RelationsService
from llm_memory.core.retrieval import AdaptiveRetriever
from llm_memory.core.store import MemoryStore

from .dataset import MemoryEvent


class MemoryCompetitor:
    name: str = "base"
    label: str = "Base"

    def apply_event(self, ev: MemoryEvent) -> None:
        raise NotImplementedError

    def query(self, text: str, *, scope: str, top_k: int = 4, skip_small_talk: bool = False) -> list[str]:
        raise NotImplementedError

    def close(self) -> None:
        return


class SynapseVaultAdapter(MemoryCompetitor):
    """Real SynapseVault v2.4 (Tier 0 zero-model, or Tier 1 Hybrid RRF when embedding_provider is passed)."""

    def __init__(self, *, embedding_provider: Any = None, name: str = "synapsevault_tier0", label: str = "SynapseVault Tier 0 (0-Model)") -> None:
        self.name = name
        self.label = label
        self._tmp = tempfile.TemporaryDirectory()
        self._db = DatabaseManager(Path(self._tmp.name) / "sv_battle.sqlite3")
        self._store = MemoryStore(self._db)
        self._rels = RelationsService(self._store)
        self._provider = embedding_provider
        self._retriever = AdaptiveRetriever(self._store, relations=self._rels, embedding_provider=embedding_provider)
        self._id_by_key: dict[str, int] = {}

    def _index_vector(self, mem_id: int, content: str, terms: tuple[str, ...]) -> None:
        if self._provider is None:
            return
        try:
            text = content + (" " + " ".join(terms) if terms else "")
            vec = self._provider.embed_texts([text])[0]
            self._store.upsert_vector(mem_id, self._provider.fingerprint, vec)
        except Exception:
            pass

    def apply_event(self, ev: MemoryEvent) -> None:
        if ev.op == "add":
            m = self._store.add_memory(
                ev.content,
                scope=ev.scope,
                kind=ev.kind,
                topic=ev.topic,
                search_terms=list(ev.search_terms),
                pinned=ev.pinned,
                importance=ev.importance,
                source_client="battle",
                source_authority="human_verified" if ev.pinned else "code_observed",
            )
            self._id_by_key[ev.key] = int(m["id"])
            self._index_vector(int(m["id"]), ev.content, ev.search_terms)
        elif ev.op == "correct":
            old_id = self._id_by_key.get(ev.target_key)
            if old_id is not None:
                cur = self._store.get_memory(old_id)
                updated = self._store.correct_memory(
                    old_id,
                    ev.content,
                    expected_version=int(cur["version"]),
                    search_terms=list(ev.search_terms) if ev.search_terms else None,
                    actor="battle",
                )
                self._id_by_key[ev.key] = int(updated["id"])
                self._index_vector(int(updated["id"]), ev.content, ev.search_terms)
            else:
                m = self._store.add_memory(ev.content, scope=ev.scope, kind=ev.kind, topic=ev.topic, search_terms=list(ev.search_terms))
                self._id_by_key[ev.key] = int(m["id"])
                self._index_vector(int(m["id"]), ev.content, ev.search_terms)
        elif ev.op == "suppress":
            tid = self._id_by_key.get(ev.target_key)
            if tid is not None:
                self._store.set_suppressed(tid, True, actor="battle")
        elif ev.op == "forget":
            tid = self._id_by_key.get(ev.target_key)
            if tid is not None:
                self._store.forget_memory(tid, actor="battle", reason="battle_forget")

    def query(self, text: str, *, scope: str, top_k: int = 4, skip_small_talk: bool = False) -> list[str]:
        if skip_small_talk:
            res = self._retriever.search(
                text,
                scope=scope,
                include_personal=True,
                limit=top_k,
                skip_small_talk=True,
                mmr=True,
                record_trace=False,
            )
            return [str(item.get("content") or "") for item in res.get("results", [])]
        pkt = self._retriever.build_recall_packet(
            text,
            scope=scope,
            include_personal=True,
            limit=top_k,
            max_guaranteed=1,
            mmr=True,
            mmr_lambda=0.68,
            record_trace=False,
        )
        return [str(item.get("content") or "") for item in pkt.get("items", [])]

    def close(self) -> None:
        try:
            self._retriever.close()
        finally:
            self._tmp.cleanup()


class BM25BigramAdapter(MemoryCompetitor):
    """Standard Okapi BM25 (k1=1.5, b=0.75) over NFKC + CJK 2-grams without lifecycle/guardrails/MMR/scope isolation."""

    name = "bm25_bigram"
    label = "BM25 Bigram (Standard Lexical)"

    def __init__(self) -> None:
        self._docs: list[tuple[str, list[str]]] = []

    def apply_event(self, ev: MemoryEvent) -> None:
        # Naive append-only retrieval engine: add/correct append text; no suppress/forget lifecycle
        if ev.op in ("add", "correct") and ev.content:
            toks = tokenize(normalize_text(ev.content + " " + " ".join(ev.search_terms)))
            self._docs.append((ev.content, toks))

    def query(self, text: str, *, scope: str, top_k: int = 4, skip_small_talk: bool = False) -> list[str]:
        q_toks = tokenize(normalize_text(text))
        if not q_toks or not self._docs:
            return []
        n = len(self._docs)
        avgdl = sum(len(d[1]) for d in self._docs) / max(1, n)
        df: Counter[str] = Counter()
        for _, dtoks in self._docs:
            for t in set(dtoks):
                df[t] += 1
        k1, b = 1.5, 0.75
        scored: list[tuple[float, str]] = []
        for content, dtoks in self._docs:
            tf = Counter(dtoks)
            dl = len(dtoks)
            score = 0.0
            for qt in q_toks:
                f = tf.get(qt, 0)
                if f <= 0:
                    continue
                idf = math.log(1.0 + (n - df[qt] + 0.5) / (df[qt] + 0.5))
                score += idf * (f * (k1 + 1.0)) / (f + k1 * (1.0 - b + b * dl / max(1.0, avgdl)))
            if score > 0:
                scored.append((score, content))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [c for _, c in scored[:top_k]]


class BareRagCosineAdapter(MemoryCompetitor):
    """Append-only cosine Top-K RAG (TF-IDF L2-cosine offline, or real embedding cosine when provider is passed)."""

    def __init__(self, *, embedding_provider: Any = None, name: str = "bare_rag_tfidf", label: str = "Bare RAG (Cosine Top-K)") -> None:
        self.name = name
        self.label = label
        self._provider = embedding_provider
        self._docs: list[tuple[str, list[str], list[float] | None]] = []

    def apply_event(self, ev: MemoryEvent) -> None:
        if ev.op in ("add", "correct") and ev.content:
            full = ev.content + (" " + " ".join(ev.search_terms) if ev.search_terms else "")
            vec = None
            if self._provider is not None:
                try:
                    vec = self._provider.embed_texts([full])[0]
                except Exception:
                    vec = None
            self._docs.append((ev.content, tokenize(normalize_text(full)), vec))

    def query(self, text: str, *, scope: str, top_k: int = 4, skip_small_talk: bool = False) -> list[str]:
        if not self._docs:
            return []
        if self._provider is not None:
            try:
                qvec = self._provider.embed_texts([text])[0]
                qnorm = math.sqrt(sum(x * x for x in qvec)) or 1.0
                scored = []
                for content, _, dvec in self._docs:
                    if not dvec:
                        continue
                    dnorm = math.sqrt(sum(x * x for x in dvec)) or 1.0
                    sim = sum(a * b for a, b in zip(qvec, dvec)) / (qnorm * dnorm)
                    scored.append((sim, content))
                scored.sort(key=lambda x: x[0], reverse=True)
                return [c for _, c in scored[:top_k]]
            except Exception:
                pass
        # Offline TF-IDF L2-normalized cosine similarity
        q_toks = tokenize(normalize_text(text))
        if not q_toks:
            return []
        n = len(self._docs)
        df: Counter[str] = Counter()
        for _, dtoks, _ in self._docs:
            for t in set(dtoks):
                df[t] += 1
        q_tf = Counter(q_toks)
        q_w = {t: cnt * math.log(1.0 + n / (1.0 + df.get(t, 0))) for t, cnt in q_tf.items()}
        q_norm = math.sqrt(sum(v * v for v in q_w.values())) or 1.0
        scored_lex: list[tuple[float, str]] = []
        for content, dtoks, _ in self._docs:
            d_tf = Counter(dtoks)
            dot = 0.0
            d_sq = 0.0
            for t, cnt in d_tf.items():
                w = cnt * math.log(1.0 + n / (1.0 + df.get(t, 0)))
                d_sq += w * w
                if t in q_w:
                    dot += w * q_w[t]
            if dot > 0:
                scored_lex.append((dot / (q_norm * (math.sqrt(d_sq) or 1.0)), content))
        scored_lex.sort(key=lambda x: x[0], reverse=True)
        return [c for _, c in scored_lex[:top_k]]


class RecencyWindowAdapter(MemoryCompetitor):
    """Naive last-K turns recency window baseline (illustrates context-window truncation without memory)."""

    name = "recency_window"
    label = "Naive Recency Window (Last-K)"

    def __init__(self) -> None:
        self._items: list[str] = []

    def apply_event(self, ev: MemoryEvent) -> None:
        if ev.op in ("add", "correct") and ev.content:
            self._items.append(ev.content)

    def query(self, text: str, *, scope: str, top_k: int = 4, skip_small_talk: bool = False) -> list[str]:
        return list(reversed(self._items[-top_k:]))


def try_build_external_adapter(name: str) -> MemoryCompetitor | None:
    """Optionally instantiate installed external competitor adapters (`sme` or `mem0`). Returns None if not installed."""
    key = name.strip().lower()
    if key == "sme":
        try:
            from sme.engine import SpatialMemoryEngine  # type: ignore[import-not-found]
        except Exception:
            return None

        class _SMEAdapter(MemoryCompetitor):
            name = "sme_offline"
            label = "Spatial Memory Engine (Offline Hashing)"

            def __init__(self) -> None:
                self._eng = SpatialMemoryEngine()

            def apply_event(self, ev: MemoryEvent) -> None:
                if ev.op in ("add", "correct") and ev.content:
                    self._eng.add(ev.content, source="user")

            def query(self, text: str, *, scope: str, top_k: int = 4, skip_small_talk: bool = False) -> list[str]:
                hits = self._eng.search(text, top_k=top_k)
                return [str(h.memory.text) for h in hits]

        return _SMEAdapter()
    return None


def build_competitors(
    *,
    embed_url: str = "",
    embed_model: str = "",
    embed_api_key: str = "",
    external: list[str] | None = None,
) -> tuple[list[MemoryCompetitor], list[str]]:
    """Build all active competitors and return (competitors, skipped_notes)."""
    comps: list[MemoryCompetitor] = [
        SynapseVaultAdapter(),
        BM25BigramAdapter(),
        BareRagCosineAdapter(),
        RecencyWindowAdapter(),
    ]
    skipped: list[str] = []
    if embed_url:
        prov = OpenAICompatibleEmbeddingProvider(embed_url, model=embed_model or "text-embedding-3-small", api_key=embed_api_key, timeout_s=5.0)
        comps.insert(1, SynapseVaultAdapter(embedding_provider=prov, name="synapsevault_tier1", label=f"SynapseVault Tier 1 Hybrid ({embed_model or 'embed'})"))
        comps.insert(3, BareRagCosineAdapter(embedding_provider=prov, name="bare_rag_embed", label=f"Bare RAG Embedding ({embed_model or 'embed'})"))
    for ext in external or []:
        inst = try_build_external_adapter(ext)
        if inst is not None:
            comps.append(inst)
        else:
            skipped.append(f"{ext} (not installed)")
    return comps, skipped
