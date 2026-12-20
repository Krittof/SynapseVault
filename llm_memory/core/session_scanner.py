"""Layer 1: Strictly read-only, cross-platform local Agent session discovery & selective importer.

Pure Python 3.11+ stdlib, zero hardcoded private paths.
Adapts to diverse user installations via:
1. Standard OS paths (Windows %APPDATA%/%LOCALAPPDATA%, macOS ~/Library, Linux ~/.config/$XDG_CONFIG_HOME)
2. Environment variable overrides (ANTIGRAVITY_HOME, GEMINI_HOME, CODEX_HOME, DSH_HOME,
   CURSOR_HOME, CURSOR_DATA_DIR, CLAUDE_CONFIG_DIR, WORKBUDDY_HOME)
3. Persistent user-configured extra scan roots (`extra_scan_roots`: [{agent, path}])
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import sys
from typing import Any

from .governance import active_blocked_terms
from .inbox import InboxService
from .policy import ContentBlockedError, assert_content_safe
from .session_extractors import (
    extract_antigravity,
    extract_codex,
    extract_cursor_jsonl,
    extract_dsh,
    read_cursor_vscdb_sessions,
)
from .session_extractors_generic import collect_custom_agent_files, extract_generic_file
from .session_extractors_qoder import (
    canonicalize_qoder_client,
    collect_qoder_files,
    extract_qoder,
    extract_qoder_turns,
    is_link_or_junction,
)
from .session_extractors_workbuddy import extract_workbuddy
from .store import MemoryStore, slugify_workspace


@dataclass(frozen=True)
class SessionCandidate:
    agent: str
    path: Path
    kind: str = "file"  # "file" | "cursor_vscdb"
    virtual_id: str = ""
    mtime: float = 0.0
    pre_title: str = ""
    pre_workspace: str = ""
    pre_msgs: tuple[str, ...] = ()


def _fmt_mtime(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M")


def _session_key(agent: str, path: Path, virtual_id: str = "") -> str:
    basis = f"{agent}|{path.resolve()}|{virtual_id}" if virtual_id else f"{agent}|{path.resolve()}"
    h = hashlib.sha256(basis.encode("utf-8")).hexdigest()[:16]
    return f"{agent}:{h}"


def _os_config_roots() -> list[Path]:
    home = Path.home()
    roots: list[Path] = []
    if sys.platform == "win32":
        for env in ("APPDATA", "LOCALAPPDATA"):
            val = os.environ.get(env, "").strip()
            if val:
                roots.append(Path(val))
    elif sys.platform == "darwin":
        roots.append(home / "Library" / "Application Support")
    else:
        xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
        roots.append(Path(xdg).expanduser() if xdg else (home / ".config"))
        roots.append(home / ".local" / "share")
    return [r for r in roots if r.is_dir()]


def _dedup_paths(paths: list[Path]) -> list[Path]:
    seen: set[str] = set()
    out: list[Path] = []
    for p in paths:
        try:
            exp = p.expanduser()
            if is_link_or_junction(exp):
                continue
            rp = exp.resolve()
            exists = rp.exists()
        except OSError:
            continue
        key = str(rp).casefold()
        if key not in seen and exists:
            seen.add(key)
            out.append(rp)
    return out


def _resolve_agent_roots(extra_roots: list[dict[str, str]] | None = None) -> dict[str, list[Path]]:
    """Resolve all candidate directories per agent across OS conventions, env vars, and user config."""
    home = Path.home()
    os_roots = _os_config_roots()

    agy: list[Path] = []
    for env in ("ANTIGRAVITY_HOME", "GEMINI_HOME"):
        v = os.environ.get(env, "").strip()
        if v:
            p = Path(v).expanduser()
            agy.extend([p / "brain", p / "antigravity" / "brain"])
    if not agy:
        agy.append(home / ".gemini" / "antigravity" / "brain")

    codex: list[Path] = []
    if os.environ.get("CODEX_HOME", "").strip():
        codex.append(Path(os.environ["CODEX_HOME"].strip()).expanduser())
    else:
        codex.append(home / ".codex")

    dsh: list[Path] = []
    if os.environ.get("DSH_HOME", "").strip():
        dsh.append(Path(os.environ["DSH_HOME"].strip()).expanduser())
    else:
        dsh.append(home / ".dsh")

    cursor: list[Path] = []
    for env in ("CURSOR_HOME", "CURSOR_DATA_DIR"):
        v = os.environ.get(env, "").strip()
        if v:
            cursor.append(Path(v).expanduser())
    if not cursor:
        cursor.append(home / ".cursor")
        for cfg in os_roots:
            cursor.append(cfg / "Cursor" / "User")

    claude: list[Path] = []
    if os.environ.get("CLAUDE_CONFIG_DIR", "").strip():
        claude.append(Path(os.environ["CLAUDE_CONFIG_DIR"].strip()).expanduser())
    else:
        claude.extend([home / ".claude", home / ".config" / "claude"])

    wb: list[Path] = []
    if os.environ.get("WORKBUDDY_HOME", "").strip():
        wb.append(Path(os.environ["WORKBUDDY_HOME"].strip()).expanduser())
    else:
        wb.append(home / ".workbuddy")

    qoder: list[Path] = [home / ".qoder-cn", home / ".qoder"]
    for env in ("QODER_CONFIG_DIR", "QODER_HOME", "QODER_CN_HOME"):
        v = os.environ.get(env, "").strip()
        if v:
            qoder.append(Path(v).expanduser())

    mapping: dict[str, list[Path]] = {
        "qoder": qoder,
        "workbuddy": wb,
        "antigravity": agy,
        "codex": codex,
        "dsh": dsh,
        "cursor": cursor,
        "claude": claude,
    }
    for item in extra_roots or []:
        if not isinstance(item, dict):
            continue
        ag = canonicalize_qoder_client(str(item.get("agent") or "custom").strip().lower() or "custom")
        raw_p = str(item.get("path") or "").strip()
        if raw_p:
            mapping.setdefault(ag, []).append(Path(raw_p).expanduser())

    return {k: _dedup_paths(v) for k, v in mapping.items()}


def _collect_candidates(
    *,
    custom_dir: str | None = None,
    extra_roots: list[dict[str, str]] | None = None,
    limit_per_agent: int = 25,
) -> tuple[list[SessionCandidate], dict[str, list[str]], dict[str, list[dict[str, str]]]]:
    roots_by_agent = _resolve_agent_roots(extra_roots)
    if custom_dir and custom_dir.strip():
        from .automation_config import _is_unsafe_scan_root

        unsafe = _is_unsafe_scan_root(custom_dir.strip())
        if unsafe:
            raise ValueError(f"Unsafe custom_dir '{custom_dir.strip()}': {unsafe}")
        roots_by_agent.setdefault("custom", [])
        roots_by_agent["custom"] = _dedup_paths(roots_by_agent["custom"] + [Path(custom_dir.strip()).expanduser()])

    detected_roots: dict[str, list[str]] = {k: [str(p) for p in v] for k, v in roots_by_agent.items() if v}
    found: list[SessionCandidate] = []

    # 1. Antigravity
    agy_files: list[Path] = []
    for root in roots_by_agent.get("antigravity", []):
        agy_files.extend(root.glob("*/.system_generated/logs/transcript.jsonl"))
        if root.name != "brain":
            agy_files.extend(root.rglob("transcript.jsonl"))
    agy_files = _dedup_paths(agy_files)
    agy_files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for p in agy_files[:limit_per_agent]:
        found.append(SessionCandidate("antigravity", p, mtime=p.stat().st_mtime))

    # 2. Codex
    codex_files: list[Path] = []
    for root in roots_by_agent.get("codex", []):
        matched_sub = False
        for sub in ("sessions", "archived_sessions"):
            sp = root / sub
            if sp.is_dir():
                codex_files.extend(sp.rglob("*.jsonl"))
                matched_sub = True
        if not matched_sub and root.is_dir():
            codex_files.extend(root.rglob("*.jsonl"))
    codex_files = _dedup_paths(codex_files)
    codex_files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for p in codex_files[:limit_per_agent]:
        found.append(SessionCandidate("codex", p, mtime=p.stat().st_mtime))

    # 3. DeepSeek Harness (dsh)
    dsh_by_sid: dict[str, tuple[float, Path]] = {}
    for root in roots_by_agent.get("dsh", []):
        dsh_sessions = root / "sessions"
        if dsh_sessions.is_dir():
            for p in dsh_sessions.rglob("session*.jsonl*"):
                if not p.is_file():
                    continue
                sid = p.parent.name
                if not sid.startswith("session-"):
                    continue
                mt = p.stat().st_mtime
                prev = dsh_by_sid.get(sid)
                if prev is None or mt > prev[0]:
                    dsh_by_sid[sid] = (mt, p)
        dsh_pc = root / "storages" / "session_projcache" / "sessions"
        if dsh_pc.is_dir():
            for p in dsh_pc.glob("session-*.json"):
                if p.stem not in dsh_by_sid and p.is_file():
                    dsh_by_sid[p.stem] = (p.stat().st_mtime, p)
    for mt, p in sorted(dsh_by_sid.values(), key=lambda x: x[0], reverse=True)[: limit_per_agent * 3]:
        found.append(SessionCandidate("dsh", p, mtime=mt))

    # 4. Cursor (agent-transcripts/*.jsonl + optional read-only globalStorage/state.vscdb fallback)
    cur_jsonl: list[Path] = []
    cur_vscdbs: list[Path] = []
    for root in roots_by_agent.get("cursor", []):
        proj = root / "projects" if (root / "projects").is_dir() else root
        if proj.is_dir():
            for p in proj.rglob("*.jsonl"):
                if "subagents" not in p.parts and ("agent-transcripts" in p.parts or proj == root):
                    cur_jsonl.append(p)
        gs_db = root / "globalStorage" / "state.vscdb"
        if gs_db.is_file():
            cur_vscdbs.append(gs_db)
        elif root.is_file() and root.name == "state.vscdb":
            cur_vscdbs.append(root)
    cur_jsonl = _dedup_paths(cur_jsonl)
    cur_jsonl.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for p in cur_jsonl[:limit_per_agent]:
        found.append(SessionCandidate("cursor", p, mtime=p.stat().st_mtime))
    # Fallback to Cursor SQLite state.vscdb if fewer than limit_per_agent JSONL transcripts were found
    if len(cur_jsonl) < 5:
        for dbp in _dedup_paths(cur_vscdbs):
            for rec in read_cursor_vscdb_sessions(dbp, limit=limit_per_agent):
                found.append(
                    SessionCandidate(
                        agent="cursor",
                        path=dbp,
                        kind="cursor_vscdb",
                        virtual_id=rec["composer_id"],
                        mtime=float(rec["mtime"]),
                        pre_title=rec["title"],
                        pre_workspace=rec["workspace"],
                        pre_msgs=tuple(rec["msgs"]),
                    )
                )

    # 4.5 WorkBuddy (projects/<project-dir>/<uuid>.jsonl, depth=1 only)
    wb_files: list[Path] = []
    for root in roots_by_agent.get("workbuddy", []):
        pr = root / "projects" if (root / "projects").is_dir() else root
        if not pr.is_dir():
            continue
        for p in pr.glob("*/*.jsonl"):
            if not p.is_file():
                continue
            rel_parts = {part.casefold() for part in p.relative_to(pr).parts}
            if "subagents" not in rel_parts and "tool-results" not in rel_parts:
                wb_files.append(p)
    wb_dated: list[tuple[float, Path]] = []
    for p in _dedup_paths(wb_files):
        try:
            wb_dated.append((p.stat().st_mtime, p))
        except OSError:
            continue
    wb_dated.sort(key=lambda item: item[0], reverse=True)
    for mtime, p in wb_dated[:limit_per_agent]:
        found.append(SessionCandidate("workbuddy", p, mtime=mtime))

    # 5. Claude Code / Desktop
    claude_files: list[Path] = []
    for root in roots_by_agent.get("claude", []):
        pr = root / "projects" if (root / "projects").is_dir() else root
        if pr.is_dir():
            claude_files.extend(pr.rglob("*.jsonl"))
    claude_files = _dedup_paths(claude_files)
    claude_files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for p in claude_files[:limit_per_agent]:
        found.append(SessionCandidate("claude", p, mtime=p.stat().st_mtime))

    for p in collect_qoder_files(roots_by_agent.get("qoder", []), limit=limit_per_agent):
        try:
            found.append(SessionCandidate("qoder", p, mtime=p.stat().st_mtime))
        except OSError:
            continue

    # 6. Any custom / additional agents configured in extra_roots or custom_dir (bounded & noise-filtered)
    builtin = {"antigravity", "codex", "dsh", "cursor", "claude", "workbuddy", "qoder"}
    scan_hints: dict[str, list[dict[str, str]]] = {}
    for ag, roots in roots_by_agent.items():
        if ag in builtin:
            continue
        picked, hints = collect_custom_agent_files(roots, limit=limit_per_agent)
        if hints:
            scan_hints[ag] = hints
        for mtime, p in picked:
            found.append(SessionCandidate(ag, p, mtime=mtime))

    return found, detected_roots, scan_hints


def _extract_candidate(cand: SessionCandidate, *, max_msgs: int = 200) -> tuple[str, str, list[str]]:
    if cand.kind == "cursor_vscdb":
        return cand.pre_title, cand.pre_workspace, list(cand.pre_msgs[:max_msgs])
    if cand.agent == "antigravity":
        return extract_antigravity(cand.path, max_msgs=max_msgs)
    if cand.agent == "codex":
        return extract_codex(cand.path, max_msgs=max_msgs)
    if cand.agent == "dsh":
        return extract_dsh(cand.path, max_msgs=max_msgs)
    if cand.agent == "cursor":
        return extract_cursor_jsonl(cand.path, max_msgs=max_msgs)
    if cand.agent == "workbuddy":
        return extract_workbuddy(cand.path, max_msgs=max_msgs)
    if cand.agent == "qoder":
        return extract_qoder(cand.path, max_msgs=max_msgs)
    return extract_generic_file(cand.path, max_msgs=max_msgs)


def discover_local_sessions(
    *,
    agent_filter: str | None = None,
    custom_dir: str | None = None,
    extra_roots: list[dict[str, str]] | None = None,
    limit: int = 60,
    include_roots: bool = False,
    include_hints: bool = False,
) -> Any:
    """Return human-readable metadata for local Agent sessions (strictly read-only)."""
    per_agent_cap = min(max(10, limit), 40)
    cands, detected_roots, scan_hints = _collect_candidates(
        custom_dir=custom_dir,
        extra_roots=extra_roots,
        limit_per_agent=per_agent_cap,
    )
    items: list[dict[str, Any]] = []
    counts_by_agent: dict[str, int] = {}
    eff_filter = canonicalize_qoder_client(agent_filter) if (agent_filter and agent_filter != "all") else agent_filter
    for cand in cands:
        if eff_filter and eff_filter != "all" and cand.agent != eff_filter:
            continue
        if counts_by_agent.get(cand.agent, 0) >= per_agent_cap:
            continue
        title, workspace, msgs = _extract_candidate(cand, max_msgs=60)
        if not msgs:
            continue
        scope = slugify_workspace(workspace) if workspace else "personal"
        items.append({
            "key": _session_key(cand.agent, cand.path, cand.virtual_id),
            "source_session_id": (cand.path.stem if cand.path.suffix.lower() == ".json" else cand.path.parent.name) if cand.agent == "dsh" else "",
            "agent": cand.agent,
            "title": title,
            "workspace": workspace or "",
            "mapped_scope": scope,
            "user_turns": len(msgs),
            "updated_at": _fmt_mtime(cand.mtime or cand.path.stat().st_mtime),
            "mtime": cand.mtime or cand.path.stat().st_mtime,
            "preview": msgs[0][:140],
        })
        counts_by_agent[cand.agent] = counts_by_agent.get(cand.agent, 0) + 1
    items.sort(key=lambda x: x["mtime"], reverse=True)
    for it in items:
        it.pop("mtime", None)
    trimmed = items[: max(1, min(int(limit), 160))]
    if include_hints:
        return trimmed, detected_roots, scan_hints
    if include_roots:
        return trimmed, detected_roots
    return trimmed


def import_selected_sessions(
    store: MemoryStore,
    inbox: InboxService,
    selected_keys: list[str],
    *,
    mode: str = "inbox",
    custom_dir: str | None = None,
    extra_roots: list[dict[str, str]] | None = None,
    max_turns_per_session: int = 60,
    incremental: bool = False,
) -> dict[str, Any]:
    """Import ONLY user-selected local sessions (strictly read-only + safety policy filtered)."""
    if mode not in ("inbox", "direct"):
        raise ValueError("mode must be 'inbox' or 'direct'")
    wanted = {str(k).strip() for k in selected_keys if str(k).strip()}
    if not wanted:
        raise ValueError("No sessions selected")

    cands, _roots, _hints = _collect_candidates(custom_dir=custom_dir, extra_roots=extra_roots, limit_per_agent=60)
    by_key = {_session_key(c.agent, c.path, c.virtual_id): c for c in cands}
    blocked_terms = active_blocked_terms(store)

    existing_seq: dict[str, int] = {}
    if incremental:
        for ss in store.list_source_sessions(limit=500):
            existing_seq[str(ss["session_id"])] = int(ss.get("last_seq") or 0)

    imported_sessions = 0
    enqueued = 0
    created_memories = 0
    duplicates = 0
    blocked_count = 0

    for key in wanted:
        cand = by_key.get(key)
        if cand is None:
            continue
        eff_max = 10_000 if incremental else max_turns_per_session
        title, workspace, msgs = _extract_candidate(cand, max_msgs=eff_max)
        if not msgs:
            continue
        start_idx = existing_seq.get(key, 0) if incremental else 0
        if incremental and start_idx >= len(msgs):
            continue

        scope = slugify_workspace(workspace) if workspace else "personal"
        last_good_seq = start_idx
        sess_had_progress = False

        for idx in range(start_idx, len(msgs)):
            clipped = msgs[idx][:1800]
            try:
                assert_content_safe(clipped, blocked_terms=blocked_terms)
            except ContentBlockedError:
                blocked_count += 1
                last_good_seq = idx + 1
                sess_had_progress = True
                continue
            try:
                if mode == "direct":
                    saved = store.add_memory(
                        clipped,
                        kind="episode",
                        scope=scope,
                        topic=workspace.lower() if workspace else "imported-session",
                        source_client=cand.agent,
                        machine="local",
                        session_ref=key,
                        actor="session-import",
                    )
                    if saved.get("deduplicated"):
                        duplicates += 1
                    else:
                        created_memories += 1
                else:
                    res = inbox.enqueue(
                        clipped,
                        scope=scope,
                        source_client=cand.agent,
                        machine="local",
                        session_ref=key,
                        event_key=f"{key}:{idx}",
                        metadata={"session_title": title, "workspace": workspace},
                    )
                    if res.get("deduplicated"):
                        duplicates += 1
                    else:
                        enqueued += 1
                last_good_seq = idx + 1
                sess_had_progress = True
            except Exception:
                # Stop advancing contiguous cursor at first transient write failure so later runs retry cleanly.
                break

        if sess_had_progress or not incremental:
            store.upsert_source_session(
                key,
                source_client=cand.agent,
                machine="local",
                title=title,
                workspace=workspace,
                mapped_scope=scope,
                last_seq=last_good_seq,
            )
            imported_sessions += 1

    return {
        "mode": mode,
        "sessions_imported": imported_sessions,
        "enqueued": enqueued,
        "created_memories": created_memories,
        "duplicates": duplicates,
        "blocked": blocked_count,
    }
