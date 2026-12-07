"""Layer 2: Release update routes (/v1/update/*). Admin only.

GET  /v1/update/status   cached update state (no network)
POST /v1/update/check    query GitHub Releases now
PUT  /v1/update/config   {auto_check?, interval_h?, skipped_version?}
POST /v1/update/apply    {dry_run: true} -> pre-check plan; {dry_run: false} -> backup, upgrade, restart
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .daemon import RequestContext, RouteResult


def respawn_daemon_process(
    *,
    data_dir: Path,
    db_path: Path,
    host: str,
    port: int,
    token_path: Path,
) -> None:
    """Re-launch the local daemon with the upgraded code after lock & socket are released."""
    repo_root = Path(__file__).resolve().parent.parent.parent
    env = dict(os.environ)
    existing_pp = env.get("PYTHONPATH", "")
    root_str = str(repo_root)
    if root_str not in existing_pp.split(os.pathsep):
        env["PYTHONPATH"] = f"{root_str}{os.pathsep}{existing_pp}" if existing_pp else root_str
    cmd = [
        sys.executable, "-m", "llm_memory.clients.cli",
        "--data-dir", str(data_dir), "--db", str(db_path),
        "daemon", "--host", str(host), "--port", str(int(port)),
        "--token-file", str(token_path),
    ]
    if os.name == "nt":
        flags = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
        subprocess.Popen(
            cmd,
            cwd=root_str,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=flags,
        )
    else:
        os.chdir(root_str)
        os.environ["PYTHONPATH"] = env["PYTHONPATH"]
        os.execv(sys.executable, cmd)


def handle_update_route(ctx: RequestContext) -> RouteResult:
    if ctx.path == "/v1/daemon/restart" and ctx.method == "POST":
        s = ctx.server
        s.tokens.authorize(ctx.token, "update_manage")
        restarting = s.request_restart()
        return 200, {"ok": True, "data": {"restarting": restarting, "pid": os.getpid()}}
    if ctx.path == "/v1/daemon/shutdown" and ctx.method == "POST":
        s = ctx.server
        s.tokens.authorize(ctx.token, "update_manage")
        stopping = s.request_shutdown()
        return 200, {"ok": True, "data": {"stopping": stopping, "pid": os.getpid()}}
    if not ctx.path.startswith("/v1/update/"):
        return None
    s = ctx.server
    s.tokens.authorize(ctx.token, "update_manage")
    method, path = ctx.method, ctx.path
    upd = s.updater

    if path == "/v1/update/status" and method == "GET":
        return 200, {"ok": True, "data": upd.public_status()}

    if path == "/v1/update/check" and method == "POST":
        return 200, {"ok": True, "data": upd.check_now()}

    if path == "/v1/update/config" and method in ("PUT", "POST"):
        return 200, {"ok": True, "data": upd.update_config(ctx.read_json())}

    if path == "/v1/update/apply" and method == "POST":
        body = ctx.read_json()
        dry_run = body.get("dry_run", True)
        if type(dry_run) is not bool:
            raise ValueError("dry_run must be a boolean")
        try:
            res = upd.apply(db_path=s.store.db_path, dry_run=dry_run)
        except RuntimeError as exc:
            return 500, {"ok": False, "error": "update_failed", "message": str(exc)}
        if not dry_run and res.get("applied"):
            res["restarting"] = s.request_restart()
        return 200, {"ok": True, "data": res}

    return None
