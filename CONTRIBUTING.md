# Contributing to SynapseVault

Thank you for your interest in contributing to **SynapseVault** (`llm-memory-local`)!

## Architectural Guardrails (Enforced by CI / Unit Tests)

Every pull request must pass `tests/v2/test_architecture_guard.py`:

1. **Pure Python 3.11+ Stdlib Core**: Zero third-party imports anywhere under `llm_memory/`. Optional third-party helpers belong under `optional/` and must be lazily loaded only when explicitly enabled.
2. **Unidirectional 4-Layer DAG**:
   - Layer 0: `llm_memory/contracts.py` (stdlib only)
   - Layer 1: `llm_memory/core/` (may only import stdlib, `contracts`, and `core.*`)
   - Layer 2: `llm_memory/server/` (may not import `clients/*`; never top-level import `optional/*`)
   - Layer 3: `llm_memory/clients/`
3. **Modularity Ceiling**: Every `.py` module under `llm_memory/` and every `.js` module under `ui/web-console/` must stay `<= 550` lines.
4. **Zero-CDN WebUI**: `ui/web-console/` must have zero external CDN `<script>` or `<link>` tags.
5. **Zero Hardcoded Private Paths**: Never hardcode machine-specific user paths; always resolve via `Path.home()`, OS config conventions, and standard environment variables.

## Running Tests Locally

```bash
# Full test suite (architecture guards + M1–M4 functional & automation tests)
python -m unittest discover -s tests/v2 -v

# Bilingual Tier 0 recall benchmark
python -m eval.benchmark_v2
```
