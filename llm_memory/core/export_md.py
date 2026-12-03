"""Layer 1: Read-only, Git-diff-friendly Markdown mirror exporter.

Implements `llm_memory.contracts.MemoryExporter`.
SQLite remains the single source of truth; this module deterministically renders active
memories into human-readable Markdown files with YAML frontmatter and an `INDEX.md` so
users can inspect, grep, Obsidian-browse, or `git diff` memory evolution at any time.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any, Iterable

from ..contracts import MemoryRepository
from .relations import RelationsService

_SAFE_SEGMENT_RE = re.compile(r"[^a-zA-Z0-9._-]+")


def _safe_dir_name(raw: str) -> str:
    cleaned = _SAFE_SEGMENT_RE.sub("_", str(raw or "personal").strip()).strip("._")
    return cleaned or "personal"


def _yaml_scalar(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return json.dumps(str(value), ensure_ascii=False)


def render_memory_markdown(mem: dict[str, Any], relations: list[dict[str, Any]] | None = None) -> str:
    """Deterministically format a single memory record with YAML frontmatter."""
    fm_lines = [
        "---",
        f"id: {int(mem['id'])}",
        f"version: {int(mem['version'])}",
        f"scope: {_yaml_scalar(mem.get('scope', 'personal'))}",
        f"kind: {_yaml_scalar(mem.get('kind', 'episode'))}",
        f"topic: {_yaml_scalar(mem.get('topic', ''))}",
        f"pinned: {_yaml_scalar(bool(mem.get('pinned', False)))}",
        f"importance: {_yaml_scalar(float(mem.get('importance') if mem.get('importance') is not None else 1.0))}",
        f"source_authority: {_yaml_scalar(mem.get('source_authority', 'agent_inferred'))}",
        f"source_client: {_yaml_scalar(mem.get('source_client', 'manual'))}",
        f"machine: {_yaml_scalar(mem.get('machine', 'local'))}",
        f"search_terms: {json.dumps(mem.get('search_terms') or [], ensure_ascii=False)}",
        f"valid_from: {_yaml_scalar(mem.get('valid_from'))}",
        f"valid_until: {_yaml_scalar(mem.get('valid_until'))}",
        f"event_time: {_yaml_scalar(mem.get('event_time'))}",
        f"created_at: {_yaml_scalar(mem.get('created_at', ''))}",
        f"updated_at: {_yaml_scalar(mem.get('updated_at', ''))}",
        "---",
        "",
        f"# Memory #{int(mem['id'])} (v{int(mem['version'])})",
        "",
        str(mem.get("content") or "").strip(),
        "",
    ]
    rels = relations or []
    if rels:
        fm_lines.append("## Relations")
        fm_lines.append("")
        for rel in sorted(rels, key=lambda r: (int(r["source_id"]), int(r["target_id"]), str(r["relation_type"]))):
            fm_lines.append(
                f"- `#{rel['source_id']}` --[{rel['relation_type']} (w={rel['weight']})]--> `#{rel['target_id']}`"
            )
        fm_lines.append("")
    return "\n".join(fm_lines)


class MarkdownMirrorExporter:
    """Deterministic one-way SQLite -> Markdown mirror exporter."""

    def __init__(self, relations: RelationsService | None = None) -> None:
        self.relations = relations

    def export(
        self,
        store: MemoryRepository,
        output_dir: str,
        *,
        scopes: Iterable[str] | None = None,
        include_suppressed: bool = False,
    ) -> dict[str, Any]:
        out_root = Path(output_dir).expanduser().resolve()
        out_root.mkdir(parents=True, exist_ok=True)
        rels_svc = self.relations
        if rels_svc is None and hasattr(store, "db"):
            rels_svc = RelationsService(store)  # type: ignore[arg-type]

        memories = store.list_memories(
            scope=None,
            scopes=list(scopes) if scopes is not None else None,
            include_suppressed=include_suppressed,
            include_forgotten=False,
            limit=10_000,
        )
        memories.sort(key=lambda m: (str(m["scope"]), str(m["kind"]), int(m["id"])))

        written_files: list[str] = []
        index_lines = [
            "# SynapseVault Read-Only Markdown Mirror",
            "",
            "> Generated deterministically from local SQLite (single source of truth).",
            f"> Global revision: `{store.global_revision()}` · Memories exported: `{len(memories)}`",
            "",
            "| ID | Ver | Scope | Kind | Pinned | Topic | Preview |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]

        for mem in memories:
            mid = int(mem["id"])
            scope_dir = _safe_dir_name(str(mem["scope"]))
            kind_dir = _safe_dir_name(str(mem["kind"]))
            rel_path = Path(scope_dir) / kind_dir / f"mem-{mid:05d}.md"
            abs_path = out_root / rel_path
            abs_path.parent.mkdir(parents=True, exist_ok=True)

            mem_rels = rels_svc.list_relations(memory_id=mid, limit=50) if rels_svc is not None else []
            md_text = render_memory_markdown(mem, mem_rels)
            abs_path.write_text(md_text, encoding="utf-8", newline="\n")
            written_files.append(rel_path.as_posix())

            preview = " ".join(str(mem["content"]).split())[:64].replace("|", "\\|")
            pin_flag = "yes" if mem.get("pinned") else ""
            link = f"[#{mid}]({rel_path.as_posix()})"
            index_lines.append(
                f"| {link} | v{int(mem['version'])} | `{mem['scope']}` | `{mem['kind']}` | {pin_flag} | {mem.get('topic') or '-'} | {preview} |"
            )

        index_lines.append("")
        (out_root / "INDEX.md").write_text("\n".join(index_lines), encoding="utf-8", newline="\n")
        return {
            "output_dir": str(out_root),
            "exported_count": len(memories),
            "files": written_files,
            "index_file": str(out_root / "INDEX.md"),
            "global_revision": store.global_revision(),
        }
