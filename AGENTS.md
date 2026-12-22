# AGENTS.md — Instructions for AI Coding Agents (Codex, Antigravity, etc.)

Welcome to **Project Minnie Studio** (`https://github.com/MickeyWilliamson/minnie-studio.git`).
This file gives coding agents everything needed to work safely and effectively in this repository.

## 1. Non-Negotiable Rules

1. **Zero third-party Python dependencies**: Use **Python 3.11 standard library only** (`http.server`, `sqlite3`, `urllib.request`, `subprocess`, `pathlib`, etc.). Do NOT add `requirements.txt`, `pip` packages, or frontend bundlers (`npm`/`webpack`/`vite`) to the runtime.
2. **Loopback-only HTTP server**: `minnie_router/server.py` must stay strictly bound to loopback (`127.0.0.1:8787`). Tailscale Serve handles private remote HTTPS (`https://harrytortus-pi.tail6fd92f.ts.net/`).
3. **Never commit secrets or user data**: Never commit `data/`, `*.db`, `.env`, `secrets.env`, or API keys. Keep `GEMINI_API_KEY` strictly in environment variables (`~/.config/minnie-studio/secrets.env`, `chmod 600`).
4. **Never touch legacy Pi backups**: Never modify or overwrite `/home/harrytortus/MinnieBot`.
5. **Strict safety boundaries**:
   - **No silent rerouting**: Direct requests to an optional endpoint (`pc`, `gemini`, `agy`, `codex`) must fail clearly with `rerouted: false` when unavailable — never silently fall back to `pi`.
   - **Obsidian Vault**: Read-only across the whole vault (`/opt/obsidian-vault`), write/append allowed **only** inside `Minnie/`.
   - **Builder Mode & Projects Sandbox**: Strictly confined to git repos inside `projects.root_dir` (`/home/harrytortus/minnie-projects`). Auto-checkout safe `minnie/<slug>` branches; hard-block pushing directly to `main`/`master`.
   - **Static Preview (`/preview/<project>/<file>`)**: Strictly whitelist static web extensions (`.html`, `.css`, `.js`, images, audio, fonts) and block dotfiles (`.env`, `.git`), `.py` files, and path traversal.
   - **XSS Safety in UI**: Never use `innerHTML` for untrusted/model content; construct DOM and SVG nodes safely via `document.createElement` / `document.createElementNS` and `textContent`.
6. **Git Workflow**: Always work on a **feature branch** (never push directly to `main`) so the user can review and merge Pull Requests on GitHub.
7. **Locale / UTF-8 Safety**: The Raspberry Pi may have a non-UTF-8 system locale (`en_US` / `iso8859-1`). Keep `LANG=C.UTF-8`, `LC_ALL=C.UTF-8`, `PYTHONUTF8=1`, and POSIX UTF-8 `bytes` argv encoding in subprocess runners (`agents.py`, `projects.py`).

## 2. Architecture Map

- `minnie.py` — CLI entry point (`health`, `send`, `relay`, `chat`, `conversations`, `show`, `serve`).
- `config.json` — Windows dev config; `config.pi.example.json` — Raspberry Pi 5 always-on template.
- `minnie_router/config.py` — Config loader and URL validators (loopback, opted-in `*.ts.net` HTTPS, strict `generativelanguage.googleapis.com` whitelist for `gemini_api`, `projects` sandbox config).
- `minnie_router/clients.py` — Local HTTP clients (`ollama`, `openai_compat`).
- `minnie_router/agents.py` — Zero-dependency adapters:
  - `GeminiApiClient` (`gemini_api`, pure lightweight chat via `x-goog-api-key` header)
  - `AgyCliClient` (`agy_cli`, Google AI Pro Think/Build + cached `agy usage --json`)
  - `CodexCliClient` (`codex_cli`, ChatGPT Plus Think/Build with JSONL parsing)
- `minnie_router/projects.py` — Sandboxed git repo manager (`minnie/*` auto-branching, diff + new-file previews, safe push, GitHub PR compare URLs, and whitelisted `/preview` resolution).
- `minnie_router/flows.py` — SQLite-backed reusable Patchbay Flow store and sequential runner.
- `minnie_router/db.py` — SQLite WAL storage (`conversations`, `messages`, `memories`, `tasks`, `flows`, `agent_profiles`) + rolling `5h` and `7d` usage aggregation (`usage_stats_by_endpoint`).
- `minnie_router/router.py` — Multi-agent router, Studio Roster, live activity tracking, and unified `usage_summary` builder.
- `minnie_router/memory.py`, `tasks.py`, `obsidian.py` — Hybrid memory, per-agent task queue (`waiting_for_pc`), and Obsidian vault connector.
- `minnie_router/server.py` — Loopback-only JSON API, static studio assets (`Cache-Control: no-store`), and `/preview/<project>/<file>`.
- `minnie_router/web/` — Dual-world zero-dependency UI:
  - **Primal Memphis Studio**: `index.html`, `styles.css`, `app.js` (Visual Patchbay Node Map, Multi-Agent Studio Chat with Agent Chips + `@mentions` + Think/Build + Obsidian picker + Build Diff card, Memory, Tasks, Obsidian).
  - **Living Glass Terrarium**: `terrarium.css`, `terrarium.js` (scoped strictly under `#panel-terrarium`, earthy botanical SVG habitat with animated agent creatures, memory mushrooms, task seed pods, Obsidian crystal, lighting/mist/motion controls, and calm drawer).

## 3. Verification Commands

Run these before committing or opening any PR:

```bash
# Full Python unit test suite (29 tests, uses in-process mocks; no live network/CLIs needed)
python -m unittest discover -s tests -v

# JavaScript syntax validation (when editing minnie_router/web/*.js)
node --check minnie_router/web/app.js
node --check minnie_router/web/terrarium.js
```

## 4. Safe Raspberry Pi Deployment (After Merging a PR to `main`)

The Pi deployment lives at `/home/harrytortus/minnie-studio` and keeps its own local `config.json` and `data/minnie.db`. Always update code without overwriting `config.json` or `data/`:

```bash
cd ~/minnie-studio && \
git fetch origin main && \
git reset --mixed origin/main && \
git checkout -- minnie_router tests config.pi.example.json minnie.py .gitignore README.md AGENTS.md PROJECT-MINNIE-HANDOFF-2026-12-21.md && \
systemctl --user restart minnie-studio.service
```

## 5. Working Style With the User

The user is a **creative with an interest in tech** — keep explanations clear, warm, and jargon-free, offer plain-English context for Git/Pi/AI decisions, and respect their aesthetic vision (bold 80s Primal Memphis Studio juxtaposed against the warm, organic Earthy Living Glass Terrarium).
