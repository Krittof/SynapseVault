"""Lazy plugin registry for optional DSHMemory v2 modules.

Invariant: Importing this module NEVER imports any optional plugin implementation.
A plugin is imported and instantiated ONLY when explicitly enabled and requested via
`load_optional_plugin(name, store)`.
"""

from __future__ import annotations

import importlib
from typing import Any

OPTIONAL_PLUGINS: dict[str, dict[str, str]] = {
    "persona_observer": {
        "module": "optional.persona_observer.observer",
        "factory": "PersonaObserverPlugin",
        "meta_key": "persona_observer_enabled",
        "description": "5-dimension regex style observer and diff review sidecar (default OFF).",
    },
    "dsh_zst_collector": {
        "module": "optional.dsh_zst_collector.collector",
        "factory": "DshZstCollector",
        "meta_key": "dsh_zst_collector_enabled",
        "description": "Incremental .zst session log collector into Staging Inbox (optional zstandard).",
    },
}


def list_optional_plugins() -> list[dict[str, str]]:
    return [{"name": k, **v} for k, v in OPTIONAL_PLUGINS.items()]


def load_optional_plugin(name: str, store: Any) -> Any:
    """Dynamically import and instantiate an optional plugin ONLY when requested."""
    spec = OPTIONAL_PLUGINS.get(name)
    if spec is None:
        raise KeyError(f"Unknown optional plugin: {name}")
    mod = importlib.import_module(spec["module"])
    cls = getattr(mod, spec["factory"])
    return cls(store)
