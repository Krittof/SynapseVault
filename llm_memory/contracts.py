"""Layer 0: Abstract Protocol contracts for DSHMemory v2 (llm-memory-local).

Strict unidirectional dependency root:
  contracts.py (Layer 0) <- core/ (Layer 1) <- server/ & clients/ (Layers 2 & 3)

Defines 5 swappable Protocol slots so future upgrades (e.g. Track 2 Remote Hub,
OAuth 2.1, alternative vector backends, or custom curations) never modify core domain logic.
"""

from __future__ import annotations

from array import array
from typing import Any, Iterable, Protocol, runtime_checkable


@runtime_checkable
class MemoryRepository(Protocol):
    """Abstract storage contract for official memories, revisions, tombstones, and metadata."""

    def meta(self) -> dict[str, Any]: ...
    def global_revision(self) -> int: ...
    def is_paused(self) -> bool: ...
    def set_global_pause(self, paused: bool) -> dict[str, Any]: ...
    def get_meta_value(self, key: str, default: str = "") -> str: ...
    def set_meta_value(self, key: str, value: str, *, bump_revision: bool = False) -> str: ...
    def add_memory(self, content: str, **kwargs: Any) -> dict[str, Any]: ...
    def get_memory(self, memory_id: int) -> dict[str, Any] | None: ...
    def list_memories(self, **kwargs: Any) -> list[dict[str, Any]]: ...
    def correct_memory(self, memory_id: int, content: str, expected_version: int, **kwargs: Any) -> dict[str, Any]: ...
    def set_suppressed(self, memory_id: int, suppressed: bool, **kwargs: Any) -> dict[str, Any]: ...
    def forget_memory(self, memory_id: int, **kwargs: Any) -> dict[str, Any]: ...
    def list_revisions(self, memory_id: int, *, limit: int = 50) -> list[dict[str, Any]]: ...
    def save_vectors_batch(self, items: list[dict[str, Any]]) -> dict[str, Any]: ...
    def list_missing_vectors(self, fingerprint: str, **kwargs: Any) -> list[dict[str, Any]]: ...
    def get_vectors_batch(self, pairs: list[tuple[int, int]], fingerprint: str) -> dict[int, array]: ...


@runtime_checkable
class EmbeddingProvider(Protocol):
    """Abstract pluggable embedding backend (Tier 1A cloud API or Tier 1B local llama-server)."""

    @property
    def fingerprint(self) -> str: ...

    @property
    def dim(self) -> int: ...

    def embed_batch(self, texts: list[str], *, is_query: bool = False) -> list[array]: ...
    def embed_query(self, text: str) -> array: ...


@runtime_checkable
class AuthProvider(Protocol):
    """Abstract authentication & authorization provider (Track 1 Scoped Token / Track 2 OAuth 2.1)."""

    def authenticate(self, credential: str | None) -> Any: ...
    def authorize(
        self,
        principal: Any,
        operation: str,
        *,
        scope: str | None = None,
        machine: str | None = None,
    ) -> None: ...


@runtime_checkable
class CurationStrategy(Protocol):
    """Abstract consolidation / curation strategy over Staging Inbox packets."""

    def pull(
        self,
        *,
        scope: str | None = "personal",
        allowed_scopes: Iterable[str] | None = None,
        inbox_limit: int = 30,
        claim: bool = True,
    ) -> dict[str, Any]: ...

    def commit(
        self,
        payload: dict[str, Any],
        *,
        default_scope: str = "personal",
        actor: str = "curator",
        allowed_scopes: Iterable[str] | None = None,
    ) -> dict[str, Any]: ...


@runtime_checkable
class SyncTransport(Protocol):
    """Abstract vector & incremental sync transport (local DB, loopback daemon, or future Track 2 Hub)."""

    def list_missing(self, fingerprint: str, *, scope: str | None = None, limit: int = 256) -> list[dict[str, Any]]: ...
    def upsert_batch(self, items: list[dict[str, Any]]) -> dict[str, Any]: ...


@runtime_checkable
class DiversityReranker(Protocol):
    """Swappable diversity reranker (default: pure-stdlib MMR; future: cross-encoder / cluster MMR)."""

    def rerank(
        self,
        candidates: list[dict[str, Any]],
        limit: int,
        *,
        lambda_mult: float = 0.72,
        token_sets: dict[int, set[str]] | None = None,
        vectors: dict[int, array] | None = None,
    ) -> list[dict[str, Any]]: ...


@runtime_checkable
class RecallTraceStore(Protocol):
    """Swappable recall audit log sink (default: local SQLite `recall_traces`; future: OTel / remote hub)."""

    def record(
        self,
        *,
        query: str,
        scope: str,
        channel: str,
        source_client: str,
        machine: str,
        tier: str,
        degraded: bool,
        reason: str,
        mmr_applied: bool,
        guaranteed_count: int,
        returned_items: list[dict[str, Any]],
        global_revision: int,
        elapsed_ms: float,
    ) -> str: ...

    def list_traces(
        self,
        *,
        limit: int = 50,
        source_client: str | None = None,
        scope: str | None = None,
        channel: str | None = None,
        memory_id: int | None = None,
    ) -> list[dict[str, Any]]: ...

    def get_trace(self, trace_id: str) -> dict[str, Any] | None: ...
    def prune(self, *, keep_last: int = 5000) -> int: ...


@runtime_checkable
class MemoryExporter(Protocol):
    """Swappable read-only memory exporter (default: Git-diffable Markdown mirror; future: Obsidian / JSONL)."""

    def export(
        self,
        store: MemoryRepository,
        output_dir: str,
        *,
        scopes: Iterable[str] | None = None,
        include_suppressed: bool = False,
    ) -> dict[str, Any]: ...
