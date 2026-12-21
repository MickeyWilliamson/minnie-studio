# Project Minnie — Local Saved-Chat & Model Router Prototype

A minimal, zero-dependency, loopback-only Python prototype for Project Minnie. It connects two local AI endpoints:

- **`pi`** — Raspberry Pi Ollama (`qwen2.5:1.5b`) reached via SSH tunnel at `http://127.0.0.1:11435`
- **`pc`** — Windows PC LM Studio (`Qwen3 4B`, auto-resolved from `/v1/models`) at `http://127.0.0.1:1234/v1`

Conversations are saved locally as readable JSON files under `data/conversations/`. Both a CLI and an optional loopback-only JSON HTTP backend (`127.0.0.1:8787`) are included so future front-end or agent integrations can talk to the same router.

## Constraints & Safety

- **No third-party packages required** — uses Python 3.11 standard library only.
- **Loopback-only** — `config.py` rejects any non-loopback endpoint URL or server bind address (`127.0.0.1`, `localhost`, `::1` only).
- **No credentials or security changes** — does not modify Pi files, system settings, or expose services to the network.

## Prerequisites

1. **Python 3.11+** installed locally (`python --version`).
2. **LM Studio** local server running on Windows at `http://127.0.0.1:1234/v1` with a model loaded (e.g. `qwen/qwen3-4b`).
3. **SSH tunnel** to the Raspberry Pi open in PowerShell forwarding Pi Ollama to `http://127.0.0.1:11435`.

## Project Layout

- `config.json` — Default Windows dev configuration (`pi` on `127.0.0.1:11435`, optional `pc` on `127.0.0.1:1234/v1`).
- `config.pi.example.json` — Pi-first template (`default_target: "pi"`, local Ollama at `127.0.0.1:11434`, optional `pc` via reverse SSH tunnel at `127.0.0.1:1234/v1`).
- `minnie.py` — CLI entry point.
- `minnie_router/config.py` — Config loader and loopback-only validator.
- `minnie_router/clients.py` — Ollama (`/api/tags`, `/api/chat`) and OpenAI-compatible (`/v1/models`, `/v1/chat/completions`) clients with timeout, `no_model`, and error handling.
- `minnie_router/store.py` — Atomic local JSON conversation persistence (`data/conversations/<id>.json`).
- `minnie_router/router.py` — Routing engine for health checks, optional-endpoint degraded/recovery tracking, single-model sends, relays, and round-trips (never silently reroutes unavailable PC requests).
- `minnie_router/cli.py` — Subcommands (`health`, `send`, `relay`, `chat`, `conversations`, `show`, `serve`).
- `minnie_router/server.py` — Optional minimal loopback-only JSON HTTP backend.
- `tests/test_router.py` — Automated unit tests using in-process mock Ollama and LM Studio servers.

## Quick Start (PowerShell)

### 1. Verify Both Endpoints

```powershell
python minnie.py health
```

- Returns exit code `0` when all **required** endpoints are reachable (`Overall: ok` if all are up, or `Overall: degraded` if an `optional: true` endpoint like `pc` is offline while `pi` is ready).
- Pass `--strict` to exit non-zero if any optional endpoint is offline.
- Pass `--target pi` or `--target pc` to check one endpoint directly (exits non-zero if that target is offline).
- Add `--json` for machine-readable output.

### 2. Send a Message to Either Model

```powershell
python minnie.py send --to pi "Give me a one-sentence status check."
python minnie.py send --to pc "Give me a one-sentence status check."
```

Continue an existing conversation by passing `--conv <conversation_id>`:

```powershell
python minnie.py send --to pc --conv my-session "Follow up on that."
```

### 3. Pass a Message Between Models (Relay & Round-Trip)

One-way relay (`pi -> pc`):

```powershell
python minnie.py relay --from pi --to pc --instruction "Summarize or refine this." "Draft a short task-queue idea for Minnie."
```

Full round-trip (`pi -> pc -> pi`):

```powershell
python minnie.py relay --from pi --to pc --round-trip "Propose one small next step for Project Minnie."
```

You can also relay in the opposite direction (`--from pc --to pi`). Every hop is saved in the same conversation file with `relay_from` metadata.

### 4. Interactive Saved Chat

```powershell
python minnie.py chat --to pc
```

Inside interactive chat:
- `/to pi` or `/to pc` — switch active model
- `/relay pi pc <message>` — ask `pi`, forward reply to `pc`
- `/roundtrip pi pc <message>` — `pi -> pc -> pi`
- `/health` — check both endpoints
- `/history` — print current conversation
- `/new` — start a fresh conversation
- `/quit` — exit (conversation is already saved)

### 5. Inspect Saved Conversations

```powershell
python minnie.py conversations
python minnie.py show <conversation_id>
```

### 6. Minnie Local Studio (Visual Web App & Loopback HTTP Backend)

Start Minnie's local server (bound strictly to `127.0.0.1:8787`):

```powershell
python minnie.py serve
```

Then open **`http://127.0.0.1:8787/`** in your browser to use **Minnie Local Studio**:
- **Chat** — Switch between `Pi`, `PC`, `Relay Pi → PC`, and `Round-trip Pi ↔ PC`, browse saved conversations, see live Pi/PC status pills, and propose memories from any message.
- **Memory** — Add approved or proposed memories, approve/reject proposals, search, and delete.
- **Tasks** — Enqueue `auto`, `pi`, or `pc` (`waiting_for_pc`) tasks, optionally save results to `Minnie/<note>.md`, and click **Run Next Task**.
- **Obsidian** — Search and read notes across your vault (read-only), and write/append Markdown notes safely inside `Minnie/`.

To enable Obsidian integration, set `"vault_path"` under `"obsidian"` in `config.json` (for example, your local vault path on Pi or network drive path on Windows) and restart `minnie.py serve`.

JSON API routes (loopback-only):
- `GET /` — Minnie Local Studio web UI
- `GET /health` (returns `200` with `status: "ok"` or `"degraded"` when required endpoints are ready; pass `?strict=1` or `?target=pc` to return `503` when optional `pc` is offline)
- `GET /conversations`, `POST /conversations`, `GET /conversations/<id>`
- `POST /send`, `POST /relay`
- `GET /memories`, `POST /memories`, `POST /memories/<id>/approve`, `POST /memories/<id>/reject`, `DELETE /memories/<id>`
- `GET /tasks`, `POST /tasks`, `POST /tasks/run-next`, `POST /tasks/<id>/cancel`
- `GET /obsidian/status`, `GET /obsidian/notes`, `GET /obsidian/search?q=...`, `GET /obsidian/read?path=...`, `POST /obsidian/notes`

Example PowerShell call:

```powershell
Invoke-RestMethod -Uri http://127.0.0.1:8787/health
```

## Running Tests

Run the automated test suite (uses local mock servers; works even if the SSH tunnel or LM Studio is closed):

```powershell
python -m unittest discover -s tests -v
```

## Optional PC Connectivity & Recovery Behavior

- **Pi-only usability**: Endpoints marked `"optional": true` (such as `pc`) can go offline without marking the router unavailable. `health` reports `status: "degraded"` and `ready: true` as long as required endpoints (`pi`) are reachable.
- **No silent rerouting**: Requests explicitly targeting `pc` (`send --to pc`, `relay ... --to pc`, or `/to pc` in chat) fail clearly with `rerouted: false` and a recovery hint when `pc` is offline. They are never silently sent to `pi`.
- **Saved-chat preservation**: Failed `pc` attempts are recorded as `role: "error"` entries without disturbing prior messages, and error entries are automatically skipped when building prompt context for subsequent turns.
- **Automatic recovery on return**: Offline state is never cached permanently. As soon as LM Studio and the loopback SSH tunnel return (with a model loaded), the next `health`, `send`, or `relay` call reconnects immediately and reports `recovered: true`.

## Manual Startup & Reconnect Approach (No Installed Services)

Until a future deployment phase adds managed services, keep startup and PC linking manual and loopback-only:

1. **Pi-only manual startup (on the Pi)**:
   - Confirm local Ollama is running on `127.0.0.1:11434`.
   - Use a Pi-first config based on `config.pi.example.json` (`default_target: "pi"`, `pi.base_url: "http://127.0.0.1:11434"`, `pc.optional: true`).
   - Verify local readiness: `python3 minnie.py health` (expected: `Overall: degraded` if PC is off, exit code `0`, Pi chat usable).
   - Start chatting (`python3 minnie.py chat`) or run the local loopback API (`python3 minnie.py serve`).
2. **Optional PC link (from Windows, when stronger model is wanted)**:
   - Start LM Studio on Windows serving `http://127.0.0.1:1234/v1` and ensure a model (e.g. `qwen/qwen3-4b`) is loaded.
   - Open a PowerShell tab and start the temporary reverse SSH loopback forward to the Pi:
     ```powershell
     ssh -o ExitOnForwardFailure=yes -N -R 127.0.0.1:1234:127.0.0.1:1234 harrytortus@<pi-tailscale-ip>
     ```
   - On the Pi, verify recovery without restarting Minnie: `python3 minnie.py health --target pc` (or `/health` inside an active `chat` session).
3. **Manual reconnect after a PC drop**:
   - If the PC sleeps, LM Studio closes, or the SSH tab drops, `pc` requests will report unavailable while `pi` chat continues normally.
   - To reconnect: ensure LM Studio is running with a model loaded, re-run the `ssh -R ...` command above, and run `/health` or retry your `pc` request.

## Remaining Real Restart & Disconnect Tests

Automated tests in `tests/test_router.py` simulate PC loss/return and router reloads with local mock servers, but the following **real-environment checks** still need to be run manually before treating Minnie as always-on:

1. **Physical PC disconnect / sleep test**: Start a Pi-side chat with both endpoints online, close the reverse SSH tunnel or put the Windows PC to sleep, confirm `pc` fails cleanly without rerouting while `pi` chat continues in the same conversation.
2. **Live PC reconnect & recovery test**: Reopen LM Studio and the reverse SSH tunnel after the drop, confirm `health` and a `pc` message recover cleanly in the same saved conversation without restarting the Pi CLI/server.
3. **LM Studio unloaded-model recovery test**: Start LM Studio with no model loaded, confirm `health` reports `no_model` (`degraded`), then load `qwen/qwen3-4b` and confirm `health` recovers to `ok`.
4. **Real Raspberry Pi reboot test**: Save a conversation on the Pi, reboot the Pi, verify local Ollama starts on `127.0.0.1:11434`, manually start `minnie.py`, and verify `conversations`, `show <id>`, and continuing the saved conversation all succeed.
5. **History separation check**: Note that Windows and Pi `data/conversations/` directories remain local and separate (not synced).

## Configuration Notes

Edit `config.json` (or copy `config.pi.example.json` for Pi use) to adjust:
- `endpoints.<name>.optional` — set `true` for optional helper endpoints (`pc`) and `false` for required local endpoints (`pi`).
- `endpoints.pi.model` — defaults to `qwen2.5:1.5b` (you can also set `"auto"`).
- `endpoints.pc.model` — defaults to `"auto"` with `"preferred_model_hint": "qwen3"`, which automatically selects `qwen/qwen3-4b` from LM Studio's `/v1/models`.
- `timeout_seconds` / `health_timeout_seconds` — per-endpoint timeouts (`120` seconds recommended for Pi CPU in `config.pi.example.json`).
- `history_limit` — number of recent saved messages included as context (default `12`).
