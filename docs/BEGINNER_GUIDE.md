# SynapseVault Beginner Quick-Start Guide

[简体中文版](BEGINNER_GUIDE.zh-CN.md) | [Back to README](../README.md)

Welcome to **SynapseVault**! This guide walks you from zero to a working local multi-Agent memory library in under **5 minutes**, with **no paid APIs and no GPU required**.

> **Built-in Bilingual Guidance**: The WebUI supports one-click **English / 中文** switching at the top right. Clicking **`? Quick Guide`** opens an interactive 4-step walkthrough that automatically follows your chosen language, and every key control displays a **`?`** tooltip button for instant in-place explanation.

---

## Prerequisites

- **Python 3.11 or newer** (`python --version` on Windows, `python3 --version` on Linux/macOS).
- Zero third-party Python packages are required.

---

## Step 1: Start the Local Memory Daemon

Open a terminal inside the repository folder and run:

- **Windows (PowerShell)**:
  ```powershell
  python -m llm_memory.clients.cli daemon --port 8775
  ```
- **macOS / Linux**:
  ```bash
  python3 -m llm_memory.clients.cli daemon --port 8775
  ```

You should see a JSON line containing `"ok": true, "origin": "http://127.0.0.1:8775"`.
Keep this terminal running (or install it as a silent background service later — see Step 6).

---

## Step 2: Open the Web Console & Sign In

Open a **second** terminal in the same folder and fetch your local admin token:

```bash
python -m llm_memory.clients.cli token bootstrap
```

Copy the `lm2_...` string from the output, open **`http://127.0.0.1:8775/`** in your browser, paste the token, and click **Connect**.

> Tip: You can click **`? Quick Guide`** in the top-right corner of the WebUI anytime for an interactive walkthrough, or switch between **English / 中文** with one click.

---

## Step 3: Connect Your First AI Agent

Go to the **Agent Mounts** tab. Choose the card for your coding tool (`Cursor`, `Claude Code / Desktop`, `Codex`, `DeepSeek Harness (dsh)`, `Antigravity`, or add a custom Agent at the bottom).

### Which Connection Mode Should I Pick?

Click **Options** to choose one of three modes:

| Mode | How It Works | Best For |
| --- | --- | --- |
| **Mode A: Auto-Inject** | Automatically queries your vault before every prompt (via native `dsh` bridge or lightweight `hook-inject` CLI for Cursor/Claude). | Hands-free recall without reminding the AI to check memory. |
| **Mode B: Standard MCP** | Gives the Agent `memory_search`, `memory_capture`, and curation tools on demand. | Agents without prompt hooks, or when you want zero auto-injected context. |
| **Mode A + B (Recommended)** | Combines automatic per-turn recall with full MCP read/write/curation tools. | Best overall experience in Cursor, Claude Code, and `dsh`. |

Click **Connect**, then copy the generated config snippet and optional Auto-Recall Rule into your Agent's config file (paths are noted at the top of each snippet).

---

## Step 4: Import Existing Local Chat History (Optional & Read-Only)

Under each Agent card, SynapseVault automatically groups your local historical sessions (collapsed by default so the page stays tidy):

- Check **All History (N)** to select everything without expanding, or click **Pick Sessions ▾** to choose specific chats by human-readable title and workspace.
- Click **Import** — imported notes go to **Inbox & Curation** first (secrets and API keys are automatically blocked).
- If your tool is installed in a non-standard folder, click **Custom Paths** in the toolbar to add its log directory once.
- **Safety guarantee**: SynapseVault opens external logs strictly read-only and never edits or deletes original files.

---

## Step 5: Go Full-Auto (Optional)

By default, SynapseVault stays completely quiet in the background (~17–25 MB RAM, 0 background threads).

If you want **hands-free automatic capture and distillation**:
1. Open **3-Tier Retrieval & Settings** -> **Automation: Incremental Watcher & LLM Auto-Curator**.
2. Check **Enable Read-Only Incremental Session Watcher** (automatically picks up only new turns from mounted Agents every 60s).
3. Enter any OpenAI-compatible `/v1/chat/completions` endpoint (e.g., DeepSeek, OpenAI, or local Ollama), model name, and API key (stored encrypted, never echoed back), click **Test LLM**, and check **Enable Cloud / Local LLM Auto-Curator**.
4. Click **Save Automation**.

---

## Step 6: Run Silently on Login (Optional)

- **Windows 10 / 11**:
  ```powershell
  .\deploy\install.ps1 -Port 8775 -RegisterTask
  ```
- **Linux (`systemd --user`) / macOS (`launchd`)**:
  ```bash
  chmod +x ./deploy/install.sh
  ./deploy/install.sh --port 8775 --register-service
  ```

---

## Troubleshooting

- **WebUI asks for Token again**: Tokens are kept in browser `sessionStorage` for security. Run `python -m llm_memory.clients.cli token bootstrap` to retrieve the same local admin token.
- **"Content blocked by safety policy"**: SynapseVault detected an API key, Bearer token, private key, or blocked term. Remove sensitive credentials before saving.
- **Agent temporarily blocked (`403 client_unmounted`)**: You toggled that Agent off in **Agent Mounts**. Flip its green switch back ON to resume immediately without re-pasting any config.
