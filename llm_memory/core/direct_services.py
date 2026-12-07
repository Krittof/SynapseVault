"""Layer 1: Shared offline direct-SQLite service factory for CLI / MCP stdio / hooks.

Kept separate from `core/auth.py` to avoid circular imports while ensuring every
offline direct-DB entrypoint wires identical services (including `RecallTraceService`).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .db import DatabaseManager
from .inbox import InboxService
from .progressive import ProgressiveDisclosureService
from .recall_trace import RecallTraceService
from .relations import RelationsService
from .retrieval import AdaptiveRetriever
from .store import MemoryStore


@dataclass
class DirectServices:
    db: DatabaseManager
    store: MemoryStore
    relations: RelationsService
    traces: RecallTraceService
    retriever: AdaptiveRetriever
    inbox: InboxService
    progressive: ProgressiveDisclosureService

    def close(self) -> None:
        try:
            self.retriever.close()
        except Exception:
            pass


def create_direct_services(db_path: str | Path) -> DirectServices:
    """Create a complete Layer-1 service graph bound to a local SQLite database."""
    db = DatabaseManager(Path(db_path).expanduser().resolve())
    store = MemoryStore(db)
    relations = RelationsService(store)
    traces = RecallTraceService(db)
    retriever = AdaptiveRetriever(store, relations=relations, trace_store=traces)
    inbox = InboxService(store, relations)
    progressive = ProgressiveDisclosureService(store, retriever, relations)
    return DirectServices(
        db=db,
        store=store,
        relations=relations,
        traces=traces,
        retriever=retriever,
        inbox=inbox,
        progressive=progressive,
    )
