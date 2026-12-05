#!/usr/bin/env python3
"""Download the recommended local embedding model for SynapseVault Tier 1B (stdlib only).

Model : Qwen3-Embedding-0.6B (Q8_0 GGUF, ~610 MiB), Apache-2.0, https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF
Usage : python deploy/fetch_local_model.py [--dest DIR] [--mirror URL_PREFIX]

Features: resumable (HTTP Range), SHA-256 + size verification, atomic rename, honors HTTPS_PROXY,
and prints the exact values to paste into Web Console -> Settings -> Tier 1B.
The model is a vector (embedding) model for Tier 1 retrieval; it is NOT a chat model for LLM auto-curation.
"""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import sys
import urllib.error
import urllib.request

REPO = "Qwen/Qwen3-Embedding-0.6B-GGUF"
FILENAME = "Qwen3-Embedding-0.6B-Q8_0.gguf"
SHA256 = "06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439"
SIZE = 639150592
DEFAULT_HOSTS = ("https://huggingface.co", "https://hf-mirror.com")


def default_dest() -> Path:
    base = os.environ.get("LLM_MEMORY_DATA_DIR", "").strip()
    if base:
        return Path(base).expanduser() / "models"
    if os.name == "nt":
        root = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        return root / "llm-memory" / "models"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "llm-memory" / "models"
    return Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share")) / "llm-memory" / "models"


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def download(url: str, part: Path) -> None:
    start = part.stat().st_size if part.exists() else 0
    headers = {"User-Agent": "SynapseVault-fetch-model"}
    if start:
        headers["Range"] = f"bytes={start}-"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310 - fixed https hosts
        if start and resp.status != 206:
            start = 0  # server ignored Range -> restart
        mode = "ab" if start else "wb"
        done = start
        with part.open(mode) as out:
            while True:
                chunk = resp.read(1024 * 256)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                sys.stdout.write(f"\r  {done / 1048576:7.1f} / {SIZE / 1048576:.1f} MiB ({100.0 * done / SIZE:5.1f}%)")
                sys.stdout.flush()
    sys.stdout.write("\n")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dest", default=None, help="Target directory (default: <data-dir>/models)")
    ap.add_argument("--mirror", default=None, help="Extra host prefix tried first, e.g. https://hf-mirror.com")
    args = ap.parse_args()

    dest_dir = Path(args.dest).expanduser() if args.dest else default_dest()
    dest_dir.mkdir(parents=True, exist_ok=True)
    final = dest_dir / FILENAME
    part = dest_dir / (FILENAME + ".part")

    if final.is_file() and final.stat().st_size == SIZE and sha256_of(final) == SHA256:
        print(f"[OK] Model already present and verified: {final}")
    else:
        hosts = ([args.mirror.rstrip("/")] if args.mirror else []) + list(DEFAULT_HOSTS)
        ok = False
        for host in hosts:
            url = f"{host}/{REPO}/resolve/main/{FILENAME}"
            print(f"[INFO] Downloading from {host} ...")
            try:
                download(url, part)
            except (urllib.error.URLError, OSError) as exc:
                print(f"[WARN] {host} failed: {exc}")
                continue
            if part.stat().st_size == SIZE and sha256_of(part) == SHA256:
                os.replace(part, final)
                ok = True
                break
            print("[WARN] Verification failed (size/SHA-256 mismatch); discarding partial file.")
            part.unlink(missing_ok=True)
        if not ok:
            print("[ERROR] Could not download a verified model. Set HTTPS_PROXY or pass --mirror and retry.", file=sys.stderr)
            return 1
        print(f"[OK] Downloaded and verified (SHA-256 match): {final}")

    print("\nNext steps (Web Console -> Settings -> Tier 1B):")
    print(f"  GGUF model path        : {final}")
    print("  llama-server binary    : install llama.cpp (e.g. `winget install llama.cpp`, `brew install llama.cpp`, or a release from")
    print("                           https://github.com/ggml-org/llama.cpp/releases) and paste the path of `llama-server`")
    print("  Pooling                : last")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
