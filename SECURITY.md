# Security Policy

## Local-First Security Guarantees

SynapseVault (`llm-memory-local`) is designed from the ground up for strict local privacy:

1. **Loopback-Only Bind**: The daemon refuses any non-loopback bind host (`127.0.0.1`, `localhost`, `::1`).
2. **4-Tier Scoped Token RBAC**:
   - Tokens (`lm2_...`) are stored strictly as SHA-256 hashes in SQLite.
   - Four roles (`admin`, `curator`, `contributor`, `reader`) enforce least privilege; `curator` cannot permanently forget memories.
   - Unmounting an Agent in the WebUI immediately blocks its `/v1/*` requests server-side (`403 client_unmounted`).
3. **Secret & Blocked-Term Write Protection**:
   - Incoming writes and imported session turns are screened for common API keys, Bearer tokens, private keys, and user-defined `blocked_terms`.
4. **Encrypted Credential Storage**:
   - Bootstrap tokens, optional embedding API keys, and optional LLM curator API keys are protected via Windows DPAPI (`.dpapi`) or POSIX `0600` atomic files, and are never echoed back via HTTP APIs.
5. **Strictly Read-Only External Session Scanning**:
   - Historical session scanners open third-party logs strictly read-only (`?mode=ro&immutable=1` for SQLite) and never modify or delete source files.
6. **Prompt-Injection Defense**:
   - Recalled memories returned via MCP, `hook-inject`, or host recall are explicitly framed as untrusted historical reference data, never system instructions.

## Reporting a Vulnerability

Please open a private security advisory on GitHub or contact the repository maintainers directly. Do not include live API keys, tokens, or personal memory database files in public issue reports.
