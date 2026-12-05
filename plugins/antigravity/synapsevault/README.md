# SynapseVault Antigravity Plugin

All-in-one Antigravity plugin bundle for **SynapseVault** (`llm-memory-local`):
- **Automatic First-Turn & Per-Turn Recall (`hooks.json`)**: Uses Antigravity's `PreInvocation` hook (`hook-inject --format antigravity-json`) to inject relevant memories and `PINNED` guardrails before the model answers, with per-turn deduplication so autonomous multi-step tool loops do not re-inject duplicates.
- **21-Tool MCP Server (`mcp_config.json`)**: Connects Antigravity to your local SynapseVault loopback daemon (`http://127.0.0.1:8775`) over `stdio`.
- **Always-On Rule (`rules/AGENTS.md`) + Skill (`skills/synapsevault-memory/SKILL.md`)**: Teaches the agent authority levels, `[CONFLICT]` handling, mid-run `memory_search`, and safe `memory_capture`.

## Prerequisites
1. Install SynapseVault in editable mode so `python -m llm_memory.clients.*` works from any directory:
   ```bash
   pip install --no-deps -e /path/to/SynapseVault
   ```
2. Start the local SynapseVault daemon (`http://127.0.0.1:8775`).
   `mcp_stdio` and `hook-inject` automatically read the protected local bootstrap token from the OS data directory (or you can set `LLM_MEMORY_TOKEN` / `LLM_MEMORY_ORIGIN` in `mcp_config.json`).

## Install into Antigravity
Copy (or symlink) this directory into your global Antigravity plugins folder:
```text
~/.gemini/config/plugins/synapsevault/
```
Then open **Customizations -> Plugins** in Antigravity and toggle **SynapseVault** on. Disabling the plugin turns off the MCP server, `PreInvocation` hook, rules, and skill together in one click.
