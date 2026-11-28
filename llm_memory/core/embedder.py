"""Pure-stdlib 3-tier embedding provider & on-demand llama-server runner.

- Tier 1A: Any OpenAI-compatible HTTPS `/v1/embeddings` API (cloud or loopback).
  Default logical fingerprint uses model_sha256="api", pooling="api", norm="l2".
- Tier 1B: On-demand `ManagedLlamaEmbedServer` (Win Vulkan/CUDA, macOS Metal, Linux CUDA/Vulkan/CPU).
  Spawns temporary loopback `llama-server --embeddings`, computes vectors, and ALWAYS terminates
  in `close()` / `__exit__` so idle VRAM stays 0 MB.
- Frozen v2 cross-platform logical fingerprint:
  sha256(f"v2|model={model}|sha={sha}|dim={dim}|pool={pool}|norm={norm}")[:32]
"""

from __future__ import annotations

from array import array
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .store import encode_vector, logical_embedding_fingerprint


def compute_file_sha256(path: str | Path, *, chunk_bytes: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        while True:
            chunk = fh.read(chunk_bytes)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _find_free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def validate_endpoint_url(url: str) -> str:
    clean = (url or "").strip().rstrip("/")
    parsed = urllib.parse.urlsplit(clean)
    if parsed.scheme == "http":
        if parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("Plain HTTP embedding endpoint must be loopback; use HTTPS for remote APIs")
    elif parsed.scheme != "https":
        raise ValueError("Embedding endpoint must use http://127.0.0.1 or https://")
    if not clean.endswith("/embeddings"):
        if clean.endswith("/v1"):
            clean += "/embeddings"
        else:
            clean += "/v1/embeddings"
    return clean


class OpenAICompatibleEmbeddingProvider:
    """Pure-stdlib EmbeddingProvider for AdaptiveRetriever & vector_sync."""

    def __init__(
        self,
        base_url: str,
        *,
        model: str,
        dim: int = 0,
        model_sha256: str = "api",
        pooling: str = "api",
        norm: str = "l2",
        api_key: str = "",
        timeout_s: float = 10.0,
        query_prefix: str = "",
        doc_prefix: str = "",
        use_system_proxy: bool = False,
    ) -> None:
        self.endpoint_url = validate_endpoint_url(base_url)
        self.model = str(model or "").strip()
        if not self.model:
            raise ValueError("model name is required")
        self.api_key = str(api_key or "").strip()
        self.timeout_s = max(0.05, float(timeout_s))
        self.query_prefix = query_prefix or ""
        self.doc_prefix = doc_prefix or ""
        self.model_sha256 = (model_sha256 or "api").strip() or "api"
        self.pooling = (pooling or "api").strip() or "api"
        self.norm = (norm or "l2").strip() or "l2"
        self._dim = int(dim) if dim and int(dim) > 0 else 0
        self._fingerprint = (
            logical_embedding_fingerprint(
                model_name=self.model,
                model_sha256=self.model_sha256,
                dim=self._dim,
                pooling=self.pooling,
                norm=self.norm,
            )
            if self._dim > 0
            else ""
        )
        handlers: list[Any] = []
        if not use_system_proxy:
            handlers.append(urllib.request.ProxyHandler({}))
        self._opener = urllib.request.build_opener(*handlers)

    @property
    def dim(self) -> int:
        if self._dim <= 0:
            self.probe_dimension()
        return self._dim

    @property
    def fingerprint(self) -> str:
        if not self._fingerprint:
            self.probe_dimension()
        return self._fingerprint

    def probe_dimension(self) -> int:
        vec = self.embed_batch(["probe"])[0]
        self._dim = len(vec)
        self._fingerprint = logical_embedding_fingerprint(
            model_name=self.model,
            model_sha256=self.model_sha256,
            dim=self._dim,
            pooling=self.pooling,
            norm=self.norm,
        )
        return self._dim

    def embed_batch(self, texts: list[str], *, is_query: bool = False) -> list[array]:
        if not texts:
            return []
        prefix = self.query_prefix if is_query else self.doc_prefix
        prepared = [f"{prefix}{t}" if prefix else str(t) for t in texts]
        payload = json.dumps(
            {"model": self.model, "input": prepared},
            ensure_ascii=False,
        ).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = urllib.request.Request(self.endpoint_url, data=payload, headers=headers, method="POST")
        with self._opener.open(req, timeout=self.timeout_s) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        data = body.get("data")
        if not isinstance(data, list) or len(data) != len(prepared):
            raise RuntimeError("Invalid /v1/embeddings response shape")
        data_sorted = sorted(data, key=lambda item: int(item.get("index", 0)))
        vectors: list[array] = []
        for entry in data_sorted:
            raw_vec = entry.get("embedding")
            dim, _, arr = encode_vector(raw_vec)
            if self._dim <= 0:
                self._dim = dim
                self._fingerprint = logical_embedding_fingerprint(
                    model_name=self.model,
                    model_sha256=self.model_sha256,
                    dim=self._dim,
                    pooling=self.pooling,
                    norm=self.norm,
                )
            elif dim != self._dim:
                raise RuntimeError(f"Embedding dimension mismatch: expected {self._dim}, got {dim}")
            vectors.append(arr)
        return vectors

    def embed_query(self, text: str) -> array:
        return self.embed_batch([text], is_query=True)[0]


class ManagedLlamaEmbedServer:
    """On-demand loopback `llama-server --embeddings` launcher (0 MB VRAM when idle)."""

    def __init__(
        self,
        server_bin: str | Path,
        model_path: str | Path,
        *,
        model_name: str = "",
        gpu_layers: int = 99,
        ctx_size: int = 2048,
        batch_size: int = 512,
        pooling: str = "last",
        startup_timeout_s: float = 45.0,
        request_timeout_s: float = 30.0,
        query_prefix: str = "",
    ) -> None:
        self.server_bin = Path(server_bin).expanduser().resolve()
        self.model_path = Path(model_path).expanduser().resolve()
        if not self.server_bin.is_file():
            raise FileNotFoundError(f"llama-server binary not found: {self.server_bin}")
        if not self.model_path.is_file():
            raise FileNotFoundError(f"GGUF model file not found: {self.model_path}")
        self.model_name = model_name.strip() or self.model_path.name
        self.gpu_layers = int(gpu_layers)
        self.ctx_size = int(ctx_size)
        self.batch_size = int(batch_size)
        self.pooling = str(pooling or "last").strip().lower()
        self.startup_timeout_s = max(5.0, float(startup_timeout_s))
        self.request_timeout_s = max(2.0, float(request_timeout_s))
        self.query_prefix = query_prefix
        self._proc: subprocess.Popen[bytes] | None = None
        self.port: int = 0
        self.model_sha256: str = ""
        self.provider: OpenAICompatibleEmbeddingProvider | None = None

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc is not None and self._proc.poll() is None else None

    def __enter__(self) -> OpenAICompatibleEmbeddingProvider:
        self.model_sha256 = compute_file_sha256(self.model_path)
        self.port = _find_free_loopback_port()
        cmd = [
            str(self.server_bin),
            "--model", str(self.model_path),
            "--host", "127.0.0.1",
            "--port", str(self.port),
            "--embeddings",
            "--pooling", self.pooling,
            "--ctx-size", str(self.ctx_size),
            "--batch-size", str(self.batch_size),
            "--ubatch-size", str(self.batch_size),
            "-ngl", str(self.gpu_layers),
        ]
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            creationflags=creationflags,
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        health_url = f"http://127.0.0.1:{self.port}/health"
        deadline = time.monotonic() + self.startup_timeout_s
        ready = False
        try:
            while time.monotonic() < deadline:
                if self._proc.poll() is not None:
                    err_tail = (self._proc.stderr.read() if self._proc.stderr else b"")[-500:].decode(
                        "utf-8", errors="replace"
                    )
                    raise RuntimeError(f"llama-server exited early ({self._proc.returncode}): {err_tail}")
                try:
                    with opener.open(health_url, timeout=1.0) as resp:
                        if resp.status == 200:
                            ready = True
                            break
                except Exception:
                    time.sleep(0.2)
            if not ready:
                raise TimeoutError(f"llama-server failed to become healthy within {self.startup_timeout_s}s")

            self.provider = OpenAICompatibleEmbeddingProvider(
                f"http://127.0.0.1:{self.port}/v1/embeddings",
                model=self.model_name,
                model_sha256=self.model_sha256,
                pooling=self.pooling,
                norm="l2",
                timeout_s=self.request_timeout_s,
                query_prefix=self.query_prefix,
            )
            self.provider.probe_dimension()
            return self.provider
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=3.0)
        finally:
            if proc.stderr:
                try:
                    proc.stderr.close()
                except Exception:
                    pass

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()


def provider_from_env() -> OpenAICompatibleEmbeddingProvider | None:
    """Optional embedding provider from LLM_MEMORY_EMBED_* env vars (None = Tier 0 default)."""
    url = os.environ.get("LLM_MEMORY_EMBED_URL", "").strip()
    if not url:
        return None
    model = (os.environ.get("LLM_MEMORY_EMBED_MODEL") or "default").strip()
    sha = (os.environ.get("LLM_MEMORY_EMBED_MODEL_SHA256") or "api").strip()
    pooling = (os.environ.get("LLM_MEMORY_EMBED_POOLING") or ("api" if sha == "api" else "last")).strip()
    api_key = os.environ.get("LLM_MEMORY_EMBED_API_KEY", "").strip()
    try:
        dim = int(os.environ.get("LLM_MEMORY_EMBED_DIM") or "0")
    except ValueError:
        dim = 0
    try:
        timeout_s = max(0.1, min(float(os.environ.get("LLM_MEMORY_EMBED_TIMEOUT_S") or "0.65"), 10.0))
    except ValueError:
        timeout_s = 0.65
    return OpenAICompatibleEmbeddingProvider(
        url,
        model=model,
        dim=dim,
        model_sha256=sha,
        pooling=pooling,
        norm="l2",
        api_key=api_key,
        timeout_s=timeout_s,
    )


def create_embedding_provider(cfg: dict[str, Any] | None) -> OpenAICompatibleEmbeddingProvider | None:
    """Provider factory for Tier 0 (None), Tier 1A (OpenAI API), or resident Tier 1B."""
    if not isinstance(cfg, dict):
        return None
    mode = str(cfg.get("tier_mode") or "tier0").strip().lower()
    if mode == "tier0" or not cfg.get("enabled"):
        return None
    if mode == "tier1b" and not cfg.get("resident_local"):
        # On-demand Tier 1B runs only during explicit backfill, never on live queries.
        return None
    url = str(cfg.get("url") or "").strip()
    if not url:
        return None
    return OpenAICompatibleEmbeddingProvider(
        url,
        model=str(cfg.get("model") or "default").strip() or "default",
        dim=int(cfg.get("dim") or 0),
        model_sha256=str(cfg.get("model_sha256") or "api").strip() or "api",
        pooling=str(cfg.get("pooling") or ("api" if mode == "tier1a" else "last")).strip() or "api",
        norm="l2",
        api_key=str(cfg.get("api_key") or ""),
        timeout_s=float(cfg.get("timeout_s") or 0.65),
    )
