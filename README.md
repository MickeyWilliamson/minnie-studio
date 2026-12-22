# Project Minnie Studio — 24/7 Local + Multi-Agent Creative AI Hub

**Minnie Studio** is a private, zero-dependency Python 3.11 web studio and router running 24/7 on a Raspberry Pi 5 (behind Tailscale Serve HTTPS), uniting local models, lightweight cloud chat, and subscription coding agents in one interface.

## Studio Architecture

- **Zero third-party Python dependencies** — pure Python 3.11 standard library (`http.server`, `sqlite3`, `urllib.request`, `subprocess`).
- **Loopback-only server** — strictly bound to `127.0.0.1:8787`; Tailscale Serve handles private HTTPS (`https://harrytortus-pi.tail6fd92f.ts.net/`).
- **Five Pluggable Agents (Engine + Studio Role Roster)**:
  - **`pi` (`ollama`)** — Always-on local Raspberry Pi model (`qwen2.5:1.5b`, required, free & offline-capable).
  - **`pc` (`openai_compat`)** — Optional Windows PC LM Studio (`qwen3-4b`) over Tailscale HTTPS (`allow_tailscale_https: true`). Direct PC requests never silently reroute.
  - **`gemini` (`gemini_api`)** — Optional lightweight pure chat via Google AI Studio free API key (`GEMINI_API_KEY` env var only, whitelisted strictly to `https://generativelanguage.googleapis.com` — zero Antigravity quota burn).
  - **`agy` (`agy_cli`)** — Optional Antigravity CLI (`agy`) on your Google AI Pro plan, with quota-frugal **Think Mode** (`Gemini Hydrogen`), opt-in **Build Mode** (`Gemini Neon`), and live `agy usage --json` quota telemetry.
  - **`codex` (`codex_cli`)** — Optional OpenAI Codex CLI (`codex`) on your \$20 ChatGPT Plus plan, with **Think Mode** (`--sandbox read-only`) and opt-in **Build Mode** (`--sandbox workspace-write`).
- **Two UI Worlds in One App**:
  - **Primal Memphis Studio**: Bold 80s Memphis UI with interactive **Visual Patchbay Node Map** (saved layouts, live pulses, reusable wired **Flows**), **Multi-Agent Studio Chat** (Agent Chips + `@mentions`, Think/Build toggle, Obsidian note & Project pickers, conversation search/rename/delete), **Hybrid Memory**, **Task Queue**, and **Obsidian Vault** browser.
  - **Living Glass Terrarium**: Warm earthy botanical glass habitat juxtaposed against Primal Memphis — animated creatures reacting to live agent status and quota, glowing memory mushrooms, swaying task seed pods, lighting & mist controls, and a calm earthy side drawer.

## Safety & Guardrails

- **Think Mode (Default)**: Strictly read-only and quota-frugal; agents never edit project files.
- **Build Mode (Opt-In)**: Restricted strictly to git repositories inside `projects.root_dir` (path-traversal blocked). Automatically creates/switches to a safe `minnie/<slug>` branch, displays a changed-file & diff summary, and requires your one-tap **Push Branch to GitHub** (hard-blocks pushing directly to `main`/`master`).
- **Obsidian Vault**: Read-only across the entire vault (`/opt/obsidian-vault`), write/append allowed **only** inside `Minnie/`.
- **Secrets & Data**: `data/` and secret env files are never committed to git. Older Pi backups (`/home/harrytortus/MinnieBot`) are never overwritten.

## Project Layout

- `minnie.py` — CLI entry point (`health`, `send`, `relay`, `chat`, `conversations`, `show`, `serve`).
- `config.json` — Local Windows dev config (`pi` + optional `pc`, `gemini`, `agy`, `codex`).
- `config.pi.example.json` — Raspberry Pi 5 always-on template (local Ollama, Tailscale PC LM Studio, Obsidian vault, sandboxed `projects`, optional `gemini` / `agy` / `codex`).
- `minnie_router/config.py` — Config loader, loopback/Tailscale/Gemini URL validators, and project sandbox config.
- `minnie_router/clients.py` — Local HTTP clients for Ollama and OpenAI-compatible (LM Studio) endpoints.
- `minnie_router/agents.py` — Zero-dependency adapters for `gemini_api`, `agy_cli`, and `codex_cli`.
- `minnie_router/projects.py` — Sandboxed git repo manager (`minnie/*` auto-branching, diff summary, safe push).
- `minnie_router/flows.py` — SQLite-backed multi-step Patchbay Flow store and runner.
- `minnie_router/db.py` — SQLite WAL database (`conversations`, `messages`, `memories`, `tasks`, `flows`, `agent_profiles`).
- `minnie_router/memory.py` — Hybrid memory store (`approved` / `proposed` / `archived`).
- `minnie_router/tasks.py` — Durable task queue with per-agent routing and `waiting_for_pc` deferral.
- `minnie_router/obsidian.py` — Read-only whole-vault / write-only `Minnie/` Obsidian connector.
- `minnie_router/router.py` — Multi-agent routing, Studio Roster, live activity tracking, and non-rerouting guarantees.
- `minnie_router/server.py` — Loopback-only JSON API & static web asset server (`127.0.0.1:8787`).
- `minnie_router/web/` — Zero-dependency UI (`index.html`, `styles.css`, `app.js`, `terrarium.css`, `terrarium.js`).
- `tests/` — Automated unittest suite (`test_router.py`, `test_phase1.py`, `test_phase2.py`, `test_phase3_agents.py`, `test_phase3_projects_flows.py`).

## Quick Start & Local Development

Start the loopback studio locally:
```powershell
python minnie.py serve
```
Open `http://127.0.0.1:8787/`.

Run the full automated test suite (uses in-process mocks; requires no live Ollama, PC, or CLI logins):
```powershell
python -m unittest discover -s tests -v
```

## Updating the Always-On Raspberry Pi Deployment

After merging a Pull Request to `main` on GitHub, safely pull the latest code on the Pi **without overwriting the Pi's `config.json` or `data/minnie.db`**:

```bash
cd ~/minnie-studio && \
git fetch origin main && \
git reset --mixed origin/main && \
git checkout -- minnie_router tests config.pi.example.json minnie.py .gitignore README.md && \
systemctl --user restart minnie-studio.service
```

## Loopback HTTP API Reference (`127.0.0.1:8787`)

- **Web UI**: `GET /`, `GET /static/<asset>`
- **Health, Roster & Live Activity**:
  - `GET /health` (`?strict=1`, `?target=<endpoint>`)
  - `GET /activity` (active thinking/building runs, recent pulse events, cached quotas)
  - `GET /roster`, `POST /roster/<endpoint>` (customize Studio Role, Terrarium creature, accent, bio)
- **Conversations & Chat**:
  - `GET /conversations`, `POST /conversations`, `GET /conversations/<id>`, `PATCH /conversations/<id>` (rename), `DELETE /conversations/<id>`
  - `POST /send` (`to`, `message`, optional `conversation_id`, `mode` [`think`|`build`], `project`, `obsidian_note`)
  - `POST /relay` (`from`, `to`, `message`, optional `instruction`, `round_trip`)
- **Patchbay Flows**:
  - `GET /flows`, `POST /flows`, `DELETE /flows/<id>`, `POST /flows/<id>/run`
- **Sandboxed Projects & Private Live Preview (Builder Mode)**:
  - `GET /projects`, `GET /projects/<name>/diff`, `POST /projects/<name>/push`
  - `GET /preview/<name>/<rel_path>` (sandboxed static HTML/CSS/JS/media preview for private repos; blocks `.env`, `.git`, `.py`, and path traversal)
- **Agent Onboarding**: See `AGENTS.md` for architecture, zero-dependency guardrails, and PR workflow instructions for Codex, Antigravity, and other coding agents.
- **Hybrid Memory**:
  - `GET /memories`, `POST /memories`, `POST /memories/<id>/approve`, `POST /memories/<id>/reject`, `DELETE /memories/<id>`
- **Task Queue**:
  - `GET /tasks`, `POST /tasks`, `POST /tasks/run-next`, `POST /tasks/<id>/cancel`
- **Obsidian Vault**:
  - `GET /obsidian/status`, `GET /obsidian/notes`, `GET /obsidian/search?q=...`, `GET /obsidian/read?path=...`, `POST /obsidian/notes`
