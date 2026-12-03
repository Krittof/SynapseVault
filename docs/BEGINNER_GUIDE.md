# SynapseVault Beginner Quick-Start Guide (v1.1.1)

[简体中文版](BEGINNER_GUIDE.zh-CN.md) | [Full User Manual](USER_MANUAL.md) | [Back to README](../README.md)

Welcome to **SynapseVault**! This guide walks you from zero to a working local multi-Agent memory hub in under **5 minutes**, with **no paid APIs, no Docker, and no GPU required**.

> **Built-in Bilingual Guidance**: The Web Console supports one-click **English / 中文** switching at the top right. Clicking **`? Quick Guide`** opens an interactive 4-step walkthrough, and every key control displays a **`?`** tooltip button for instant in-place explanation.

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
Keep this terminal running (or install it as a silent background service later — see Step 7).

---

## Step 2: Open the Management UI (Web Console) & Sign In

### Where Is the Management UI & How to Open It?
- **Built-in Web Console (Default — Zero Build, No Node.js Required)**:
  - Source files live in **`ui/web-console/`** and are **served automatically by the Python daemon** started in Step 1. No separate frontend dev server is needed.
  - **How to open**: While the daemon is running, open **`http://127.0.0.1:8775/`** in any browser (or `http://127.0.0.1:<port>/` if you chose a custom `--port`).
- **Optional 3D Semantic Star Map Desktop Viewer**:
  - Source files live in **`ui/desktop-3d/`** (a decoupled Electron viewer — closing the window never stops the daemon or MCP sessions).
  - **How to open**: Run `npm install && npm start` inside `ui/desktop-3d/` and point it to `http://127.0.0.1:8775`.

### Retrieve Your Admin Token & Sign In
Open a **second** terminal in the repository folder and run:

```bash
python -m llm_memory.clients.cli token bootstrap
```

Copy the `lm2_...` token from the output, switch to **`http://127.0.0.1:8775/`**, paste it, and click **Connect**.

---

## Step 3: Connect Your First AI Agent

Go to the **⚡ Agent Mounts** tab. Choose the card for your coding tool (`Cursor`, `Claude Code / Desktop`, `Codex`, `DeepSeek Harness (dsh)`, `Antigravity`, or add a custom Agent at the bottom).

### Which Connection Mode Should I Pick?

Click **Options** to choose one of three modes:

| Mode | How It Works | Best For |
| --- | --- | --- |
| **Mode A: Auto-Inject** | Automatically queries your vault before every prompt (native `dsh` bridge or fail-closed `hook-inject` CLI with `trace_id`, `[PINNED #id vN]` guardrails, and provenance). | Hands-free recall without reminding the AI to check memory. |
| **Mode B: Standard MCP (16 Tools)** | Exposes CRUD, search, curation, **3-layer progressive disclosure** (`memory_index` / `memory_timeline` / `memory_get`), and `memory_traces` audit tools. | Agents without prompt hooks, or when you want zero auto-injected context. |
| **Mode A + B (Recommended)** | Combines automatic per-turn recall with all 16 MCP tools. | Best overall experience in Cursor, Claude Code, and `dsh`. |

Click **Connect**, then copy the generated config snippet and optional Auto-Recall Rule into your Agent's config file (paths are noted at the top of each snippet).

---

## Step 4: Tune Recall Injection Budget & Pin Guardrails (New in v1.1.1)

SynapseVault is **not locked to 3 items**. Open **⚙ 3-Tier & Settings → Custom Recall Injection Budget** to adjust injection depth live (takes effect immediately across hooks without restarting clients):

- **3 One-Click Presets**: **Lean (`3` items / `900` chars)** · **Balanced (`4` / `1400`)** · **Deep (`8` / `3200`)**, or customize **`1–15` items**, `0–5` pinned slots, `240–8000` chars, and per-client overrides (e.g. `lean` for `cursor`, `deep` for `claude-code`).
- **Pin Critical Guardrails**: Run `python -m llm_memory.clients.cli pin <memory_id>` so project-critical rules always occupy a guaranteed `[PINNED #id vN]` slot.
- **Audit & Markdown Mirror**: Inspect past injections via `python -m llm_memory.clients.cli traces --limit 10`, or export a Git-diffable read-only Markdown mirror via `python -m llm_memory.clients.cli export-md --out ./mirror`.

---

## Step 5: Import Existing Local Chat History (Optional & Read-Only)

Under each Agent card, SynapseVault automatically groups your local historical sessions (collapsed by default so the page stays tidy):

- Check **All History (N)** to select everything without expanding, or click **Pick Sessions ▾** to choose specific chats by human-readable title and workspace.
- Click **Import** — imported notes go to **Inbox & Curation** first (secrets and API keys are automatically blocked).
- If your tool is installed in a non-standard folder, click **Custom Paths** in the toolbar to add its log directory once.
- **Safety guarantee**: SynapseVault opens external logs strictly read-only and never edits or deletes original files.

---

## Step 6: Go Full-Auto (Optional)

By default, SynapseVault stays completely quiet in the background (~17–25 MB RAM, 0 background threads).

If you want **hands-free automatic capture and distillation**:
1. Open **⚙ 3-Tier & Settings** -> **Automation: Incremental Watcher & LLM Auto-Curator**.
2. Check **Enable Read-Only Incremental Session Watcher** (automatically picks up only new turns from mounted Agents every 60s).
3. Enter any OpenAI-compatible `/v1/chat/completions` endpoint (e.g., DeepSeek, OpenAI, or local Ollama), model name, and API key (stored encrypted, never echoed back), click **Test LLM**, and check **Enable Cloud / Local LLM Auto-Curator**.
4. Click **Save Automation**.

---

## Step 7: Run Silently on Login (Optional)

- **Windows 10 / 11**:
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\deploy\install.ps1 -Port 8775 -RegisterTask
  ```
- **Linux (`systemd --user`) / macOS (`launchd`)**:
  ```bash
  chmod +x ./deploy/install.sh
  ./deploy/install.sh --port 8775 --register-service
  ```

---

## Troubleshooting

- **WebUI asks for Token again**: Tokens are kept in browser `sessionStorage` for security. Run `python -m llm_memory.clients.cli token bootstrap` to retrieve the same local admin token.
- **Browser cannot open `http://127.0.0.1:8775/`**: Verify the daemon is running (`http://127.0.0.1:8775/v1/health` returns `"status": "ok"`), and ensure `127.0.0.1` / `localhost` bypasses any system HTTP proxy.
- **"Content blocked by safety policy"**: SynapseVault detected an API key, Bearer token, private key, or blocked term. Remove sensitive credentials before saving.
- **Agent temporarily blocked (`403 client_unmounted`)**: You toggled that Agent off in **Agent Mounts**. Flip its green switch back ON to resume immediately without re-pasting any config.

> For the complete CLI reference, all 16 MCP tools, 7-tab Web Console guide, encrypted backups, and post-mortem audit workflows, see the **[Full User Manual (USER_MANUAL.md)](USER_MANUAL.md)**.
