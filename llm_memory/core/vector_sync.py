"""Missing-vector batch backfill & local sync worker (pure stdlib, loopback only).

Supports:
- DirectStoreTransport(store)
- DaemonHttpTransport(origin, token) -> POST /v1/vectors/missing & POST /v1/vectors/upsert
- On-demand Tier 1B backfill via ManagedLlamaEmbedServer (guaranteed exit -> 0 MB idle VRAM).
"""

from __future__ import annotations

import json
from pathlib import Path
import time
import urllib.parse
import urllib.request
from typing import Any, Protocol

from ..contracts import SyncTransport
from .embedder import ManagedLlamaEmbedServer, OpenAICompatibleEmbeddingProvider
from .store import MemoryStore

VectorSyncTransport = SyncTransport


class DirectStoreTransport:
    def __init__(self, db_or_store: MemoryStore | str | Path) -> None:
        self.store = db_or_store if isinstance(db_or_store, MemoryStore) else MemoryStore(db_or_store)

    def list_missing(self, fingerprint: str, *, scope: str | None = None, limit: int = 256) -> list[dict[str, Any]]:
        return self.store.list_missing_vectors(fingerprint, scope=scope, limit=limit)

    def upsert_batch(self, items: list[dict[str, Any]]) -> dict[str, Any]:
        return self.store.save_vectors_batch(items)


class DaemonHttpTransport:
    """Loopback-only HTTP transport targeting local llm-memory daemon."""

    def __init__(self, origin: str, token: str, *, timeout_s: float = 30.0) -> None:
        parsed = urllib.parse.urlsplit(origin)
        if parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("DaemonHttpTransport requires loopback http://127.0.0.1:<port>")
        self.origin = origin.rstrip("/")
        self.token = token.strip()
        self.timeout_s = max(1.0, float(timeout_s))
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _req(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        headers = {"Authorization": f"Bearer {self.token}"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.origin + path, data=data, headers=headers, method=method)
        with self._opener.open(req, timeout=self.timeout_s) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        if not payload.get("ok"):
            raise RuntimeError(str(payload.get("message") or payload.get("error") or "daemon error"))
        return payload["data"]

    def list_missing(self, fingerprint: str, *, scope: str | None = None, limit: int = 256) -> list[dict[str, Any]]:
        body: dict[str, Any] = {"fingerprint": fingerprint, "limit": int(limit)}
        if scope is not None:
            body["scope"] = scope
        return self._req("POST", "/v1/vectors/missing", body)["items"]

    def upsert_batch(self, items: list[dict[str, Any]]) -> dict[str, Any]:
        return self._req("POST", "/v1/vectors/upsert", {"items": items})


def format_memory_for_embedding(item: dict[str, Any]) -> str:
    """Canonical text combining content + topic + bilingual search_terms aliases."""
    parts = [str(item.get("content") or "").strip()]
    topic = str(item.get("topic") or "").strip()
    terms = item.get("search_terms") or []
    meta_bits: list[str] = []
    if topic:
        meta_bits.append(f"topic: {topic}")
    if isinstance(terms, list) and terms:
        clean_terms = [str(t).strip() for t in terms if str(t).strip()]
        if clean_terms:
            meta_bits.append("aliases: " + ", ".join(clean_terms))
    if meta_bits:
        parts.append("[" + " | ".join(meta_bits) + "]")
    return "\n".join(parts)


def sync_missing_vectors(
    transport: VectorSyncTransport,
    provider: OpenAICompatibleEmbeddingProvider,
    *,
    scope: str | None = None,
    batch_size: int = 32,
    max_items: int = 512,
) -> dict[str, Any]:
    """Pull missing memories, compute normalized vectors in bounded batches, and upsert back."""
    t0 = time.perf_counter()
    fp = provider.fingerprint
    dim = provider.dim
    missing = transport.list_missing(fp, scope=scope, limit=max_items)
    total_fetched = len(missing)
    total_embedded = 0
    total_accepted = 0
    total_skipped = 0
    bsz = max(1, min(int(batch_size), 128))

    for start in range(0, total_fetched, bsz):
        chunk = missing[start : start + bsz]
        texts = [format_memory_for_embedding(it) for it in chunk]
        vectors = provider.embed_batch(texts, is_query=False)
        total_embedded += len(vectors)
        upload = [
            {
                "memory_id": int(it["memory_id"]),
                "content_version": int(it["content_version"]),
                "fingerprint": fp,
                "vector": [round(float(x), 6) for x in vec],
            }
            for it, vec in zip(chunk, vectors, strict=True)
        ]
        res = transport.upsert_batch(upload)
        total_accepted += int(res.get("accepted", 0))
        total_skipped += int(res.get("skipped_stale", 0))

    return {
        "fingerprint": fp,
        "model": provider.model,
        "dim": dim,
        "fetched": total_fetched,
        "embedded": total_embedded,
        "accepted": total_accepted,
        "skipped_stale": total_skipped,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
    }


def backfill_with_llama_server(
    transport: VectorSyncTransport,
    *,
    llama_server: str | Path,
    model_path: str | Path,
    scope: str | None = None,
    batch_size: int = 32,
    max_items: int = 512,
    gpu_layers: int = 99,
    pooling: str = "last",
) -> dict[str, Any]:
    """On-demand Tier 1B backfill: starts llama-server, syncs missing vectors, then exits immediately."""
    with ManagedLlamaEmbedServer(
        llama_server,
        model_path,
        gpu_layers=gpu_layers,
        pooling=pooling,
    ) as provider:
        report = sync_missing_vectors(
            transport,
            provider,
            scope=scope,
            batch_size=batch_size,
            max_items=max_items,
        )
    report["llama_server_stopped"] = True
    return report
