"""Layer 1: Optional Tier 2 local Cross-Encoder Reranker (pure Python 3.11+ stdlib).

Talks exclusively to loopback `llama-server --reranking --pooling rank` (`/v1/rerank`),
with continuous stderr draining (prevents Windows 4 KB pipe deadlocks), calibrated
sigmoid probability normalization, and fail-open fallback to Tier 1/Tier 0 on timeout.
"""

from __future__ import annotations

import http.client
import json
import math
import os
from pathlib import Path
import socket
import subprocess
import threading
import time
from typing import Any
import urllib.request


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _calibrate_prob(raw_score: float) -> float:
    """Map raw Cross-Encoder logit (or probability) into calibrated [0.0, 1.0]."""
    val = float(raw_score)
    if math.isnan(val) or math.isinf(val):
        return 0.0
    # bge-reranker-v2-m3 in llama.cpp outputs raw logits (typically -10..+10)
    if val < -60.0:
        return 0.0
    if val > 60.0:
        return 1.0
    return 1.0 / (1.0 + math.exp(-val))


class LoopbackRerankClient:
    """Fast loopback HTTP client for llama-server `/v1/rerank` (pure stdlib)."""

    def __init__(self, port: int, *, model_name: str = "reranker", timeout_s: float = 1.5) -> None:
        self.port = int(port)
        self.model_name = model_name
        self.timeout_s = max(0.2, float(timeout_s))
        self._lock = threading.Lock()
        self._conn: http.client.HTTPConnection | None = None

    def _get_conn(self) -> http.client.HTTPConnection:
        if self._conn is None:
            self._conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=self.timeout_s)
        return self._conn

    def _reset_conn(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None

    def rerank(self, query: str, documents: list[str], *, timeout_s: float | None = None) -> list[float] | None:
        """Return calibrated [0, 1] relevance probabilities aligned with `documents`, or None on error."""
        if not query or not documents:
            return None
        payload = json.dumps(
            {
                "model": self.model_name,
                "query": query,
                "documents": documents,
                "top_n": len(documents),
            },
            ensure_ascii=False,
        ).encode("utf-8")
        headers = {"Content-Type": "application/json", "Connection": "keep-alive"}
        eff_to = max(0.15, float(timeout_s)) if timeout_s is not None else self.timeout_s
        with self._lock:
            for attempt in range(2):
                try:
                    conn = self._get_conn()
                    conn.timeout = eff_to
                    conn.request("POST", "/v1/rerank", body=payload, headers=headers)
                    resp = conn.getresponse()
                    raw = resp.read()
                    if resp.status != 200:
                        self._reset_conn()
                        return None
                    data = json.loads(raw.decode("utf-8"))
                    rows = data.get("results") or data.get("data") or []
                    scores = [0.0] * len(documents)
                    for r in rows:
                        idx = int(r.get("index", -1))
                        if 0 <= idx < len(documents):
                            sc = r.get("relevance_score", r.get("score", 0.0))
                            scores[idx] = _calibrate_prob(float(sc))
                    return scores
                except Exception:
                    self._reset_conn()
                    if attempt == 1:
                        return None
        return None

    def close(self) -> None:
        with self._lock:
            self._reset_conn()


class ManagedLlamaRerankServer:
    """Lifecycle manager for loopback `llama-server --reranking --pooling rank`."""

    def __init__(
        self,
        server_bin: str | Path,
        model_path: str | Path,
        *,
        gpu_layers: int = 99,
        ctx_size: int = 2048,
        batch_size: int = 512,
        threads: int = 2,
        startup_timeout_s: float = 45.0,
        request_timeout_s: float = 1.5,
    ) -> None:
        self.server_bin = Path(server_bin)
        self.model_path = Path(model_path)
        self.gpu_layers = int(gpu_layers)
        self.ctx_size = int(ctx_size)
        self.batch_size = int(batch_size)
        self.threads = max(1, int(threads))
        self.startup_timeout_s = float(startup_timeout_s)
        self.request_timeout_s = float(request_timeout_s)
        self.port: int = 0
        self._proc: subprocess.Popen[bytes] | None = None
        self.client: LoopbackRerankClient | None = None

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc is not None and self._proc.poll() is None else None

    def build_command(self, port: int) -> list[str]:
        return [
            str(self.server_bin),
            "--model", str(self.model_path),
            "--host", "127.0.0.1",
            "--port", str(int(port)),
            "--reranking",
            "--pooling", "rank",
            "--ctx-size", str(self.ctx_size),
            "--batch-size", str(self.batch_size),
            "--ubatch-size", str(self.batch_size),
            "--threads", str(self.threads),
            "-ngl", str(self.gpu_layers),
        ]

    def start(self) -> LoopbackRerankClient:
        if not self.server_bin.is_file():
            raise FileNotFoundError(f"llama-server not found: {self.server_bin}")
        if not self.model_path.is_file():
            raise FileNotFoundError(f"reranker GGUF not found: {self.model_path}")
        self.port = _find_free_port()
        cmd = self.build_command(self.port)
        popen_kwargs: dict[str, Any] = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.PIPE,
            "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0),
        }
        self._proc = subprocess.Popen(cmd, **popen_kwargs)
        err_chunks: list[bytes] = []

        def _drain(stream: Any) -> None:
            try:
                while True:
                    chunk = stream.read(4096)
                    if not chunk:
                        break
                    if len(err_chunks) < 8:
                        err_chunks.append(chunk)
                    else:
                        err_chunks[-1] = chunk
            except Exception:
                pass

        if self._proc.stderr is not None:
            threading.Thread(target=_drain, args=(self._proc.stderr,), name="llama-rerank-stderr", daemon=True).start()

        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        health_url = f"http://127.0.0.1:{self.port}/health"
        deadline = time.monotonic() + self.startup_timeout_s
        ready = False
        try:
            while time.monotonic() < deadline:
                if self._proc.poll() is not None:
                    tail = b"".join(err_chunks)[-500:].decode("utf-8", errors="replace")
                    raise RuntimeError(f"llama-rerank exited early ({self._proc.returncode}): {tail}")
                try:
                    with opener.open(health_url, timeout=1.0) as resp:
                        if resp.status == 200:
                            ready = True
                            break
                except Exception:
                    time.sleep(0.2)
            if not ready:
                raise TimeoutError(f"llama-rerank failed to become healthy within {self.startup_timeout_s}s")

            self.client = LoopbackRerankClient(
                self.port, model_name=self.model_path.name, timeout_s=self.request_timeout_s
            )
            # Warm up once on GPU so first live query is fast
            if self.client.rerank("warmup", ["warmup document"], timeout_s=10.0) is None:
                raise RuntimeError("llama-rerank warmup probe failed")
            return self.client
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        if self.client is not None:
            self.client.close()
            self.client = None
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2.0)
        except Exception:
            pass


def apply_rerank_fusion(
    query: str,
    candidates: list[dict[str, Any]],
    reranker: Any,
    *,
    top_k: int = 15,
    timeout_s: float = 0.85,
) -> tuple[list[dict[str, Any]], bool]:
    """Rerank top-K candidates via local Cross-Encoder; fail-open to original candidates on error."""
    if reranker is None or not candidates:
        return candidates, False
    head = candidates[: max(1, min(int(top_k), len(candidates)))]
    docs = [str(it.get("content") or "")[:900] for it in head]
    probs = reranker.rerank(query, docs, timeout_s=timeout_s)
    if not probs or len(probs) != len(head):
        return candidates, False

    reranked: list[dict[str, Any]] = []
    for it, prob in zip(head, probs):
        orig = float(it.get("score") or 0.0)
        # Preserve calibrated Cross-Encoder probability as primary signal + mild hybrid prior
        fused = (0.82 * prob) + (0.18 * min(1.0, max(0.0, orig)))
        item = dict(it)
        item["rerank_score"] = round(prob, 4)
        item["score"] = round(fused, 6)
        item["match_channel"] = "hybrid_rerank"
        # Cross-Encoder sees full subject/predicate cross-attention: clear lexical-only mismatch if prob >= 0.72
        if item.get("_entity_mismatch") and prob >= 0.72:
            item.pop("_entity_mismatch", None)
        reranked.append(item)

    reranked.sort(key=lambda x: (float(x.get("rerank_score") or 0.0), float(x.get("score") or 0.0)), reverse=True)
    return reranked, True
