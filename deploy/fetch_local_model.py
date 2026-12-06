#!/usr/bin/env python3
"""Download the recommended local embedding model for SynapseVault Tier 1B (stdlib only).

Model : Qwen3-Embedding-0.6B (Q8_0 GGUF, ~610 MiB), Apache-2.0
Usage : python deploy/fetch_local_model.py [--source auto|hf|hf-mirror|github] [--dest DIR]
        python deploy/fetch_local_model.py --list-sources

Download sources (auto = try in this order, falling back on failure):
  hf         https://huggingface.co               (official upstream)
  hf-mirror  https://hf-mirror.com                (mirror, usually reachable from mainland China)
  github     GitHub Release attachment of this project (same file, no HuggingFace access needed)

Features: resumable (HTTP Range), SHA-256 + size verification, atomic rename, honors HTTPS_PROXY.
It prints the exact values to paste into Web Console -> Settings -> Tier 1B.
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
GITHUB_REPO = "Krittof/SynapseVault"
GITHUB_MODEL_TAG = "models-qwen3-embedding-0.6b"

SOURCES: dict[str, tuple[str, str]] = {
    "hf": ("HuggingFace (official)", f"https://huggingface.co/{REPO}/resolve/main/{FILENAME}"),
    "hf-mirror": ("hf-mirror.com (mirror)", f"https://hf-mirror.com/{REPO}/resolve/main/{FILENAME}"),
    "github": ("GitHub Release attachment", f"https://github.com/{GITHUB_REPO}/releases/download/{GITHUB_MODEL_TAG}/{FILENAME}"),
}
AUTO_ORDER = ("hf", "hf-mirror", "github")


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
        done = start
        with part.open("ab" if start else "wb") as out:
            while True:
                chunk = resp.read(1024 * 256)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                sys.stdout.write(f"\r  {done / 1048576:7.1f} / {SIZE / 1048576:.1f} MiB ({100.0 * done / SIZE:5.1f}%)")
                sys.stdout.flush()
    sys.stdout.write("\n")


def print_sources() -> None:
    print("Available download sources (use --source <id>; default auto tries them in order):")
    for sid in AUTO_ORDER:
        label, url = SOURCES[sid]
        print(f"  {sid:<10} {label}\n             {url}")
    print("Tip: if HuggingFace is unreachable, use `--source hf-mirror` or `--source github`; behind a proxy set HTTPS_PROXY.")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dest", default=None, help="Target directory (default: <data-dir>/models)")
    ap.add_argument("--source", default="auto", choices=("auto", *AUTO_ORDER), help="Download source (default: auto)")
    ap.add_argument("--list-sources", action="store_true", help="Show available download sources and exit")
    args = ap.parse_args()

    if args.list_sources:
        print_sources()
        return 0

    dest_dir = Path(args.dest).expanduser() if args.dest else default_dest()
    dest_dir.mkdir(parents=True, exist_ok=True)
    final = dest_dir / FILENAME
    part = dest_dir / (FILENAME + ".part")

    if final.is_file() and final.stat().st_size == SIZE and sha256_of(final) == SHA256:
        print(f"[OK] Model already present and verified: {final}")
    else:
        order = AUTO_ORDER if args.source == "auto" else (args.source,)
        print("[INFO] Source order: " + " -> ".join(f"{sid} ({SOURCES[sid][0]})" for sid in order))
        ok = False
        for sid in order:
            label, url = SOURCES[sid]
            print(f"[INFO] Downloading from {label} ...")
            try:
                download(url, part)
            except (urllib.error.URLError, OSError) as exc:
                print(f"[WARN] {sid} failed: {exc}")
                continue
            if part.stat().st_size == SIZE and sha256_of(part) == SHA256:
                os.replace(part, final)
                ok = True
                break
            print("[WARN] Verification failed (size/SHA-256 mismatch); discarding partial file.")
            part.unlink(missing_ok=True)
        if not ok:
            print("[ERROR] Could not download a verified model from: " + ", ".join(order), file=sys.stderr)
            print("        Try another source (--list-sources), or set HTTPS_PROXY and retry.", file=sys.stderr)
            return 1
        print(f"[OK] Downloaded and verified (SHA-256 match): {final}")

    print("\nNext steps (Web Console -> Settings -> Tier 1B):")
    print(f"  GGUF model path        : {final}")
    print("  llama-server binary    : install llama.cpp (e.g. `winget install llama.cpp`, `brew install llama.cpp`, or a release from")
    print("                           https://github.com/ggml-org/llama.cpp/releases) and paste the path of `llama-server`")
    print("  Pooling                : last")
    print("  License                : Qwen3-Embedding is Apache-2.0 (https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
