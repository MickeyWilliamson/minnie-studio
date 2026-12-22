# Project Minnie - Handoff
Date: 2026-12-21 (Updated: Current Studio State)

## Current Studio Status (Read First)
- **Always-on Pi Deployment (Verified):** Running at `/home/harrytortus/minnie-studio` via `minnie-studio.service` (systemd user service + linger) and Tailscale Serve at `https://harrytortus-pi.tail6fd92f.ts.net/` (survived a real Pi reboot). Older backup at `/home/harrytortus/MinnieBot` remains untouched.
- **Zero-Dependency Backend (Python 3.11 stdlib, loopback `127.0.0.1:8787`):**
  - SQLite WAL (`data/minnie.db`) for conversations, hybrid memory (`approved`/`proposed`/`archived`), durable task queue (per-agent routing + `waiting_for_pc`), saved Patchbay Flows, and customizable Studio Roster profiles.
  - Obsidian vault connector (`/opt/obsidian-vault`: read-only whole vault, write-only inside `Minnie/`, synced to phone via Syncthing).
  - **Phase 1 Multi-Agent Engine:** Supports `pi` (Ollama local), `pc` (optional Windows LM Studio via Tailscale HTTPS — never silently rerouted), `gemini` (free-tier Gemini Light Chat via `GEMINI_API_KEY` env var), `agy` (Antigravity CLI on Google AI Pro with live `agy usage --json` quota telemetry), and `codex` (OpenAI Codex CLI on \$20 ChatGPT Plus).
  - **Two Safety Modes:** Default `think` mode is read-only & quota-frugal; opt-in `build` mode works only inside a configured `projects.root_dir` on safe `minnie/<slug>` git branches with a diff summary and one-tap Push (hard-blocks pushing to `main`/`master`).
- **Dual-World UI (`minnie_router/web/`):**
  - **Primal Memphis Studio:** Bright 80s Memphis UI with interactive **Visual Patchbay Node Map** (dynamic agents, saved drag positions, live pulses, reusable wired Flows), **Multi-Agent Studio Chat** (Agent Chips + `@mentions`, Think/Build toggle, Obsidian note & Project pickers, search/rename/delete, mobile drawer), Memory, Tasks, and Obsidian tabs.
  - **Living Glass Terrarium (`Phase 2`):** Earthy botanical glass habitat juxtaposed against Primal Memphis with animated agent creatures, memory mushrooms, task seed pods, Obsidian crystal, lighting/mist/motion controls, and a calm earthy interactive drawer.
- **Git Workflow Preference:** Always build new updates on a feature branch and open a **GitHub Pull Request** against `main` for review/merge. Never commit `data/` or secrets.
- **Safe Pi Update Command (after merging a PR to `main`):**
  ```bash
  cd ~/minnie-studio && git fetch origin main && git reset --mixed origin/main && git checkout -- minnie_router tests config.pi.example.json minnie.py .gitignore README.md && systemctl --user restart minnie-studio.service
  ```
- **Remaining Next Milestone (Phase 4):** One-time SSH setup on the Pi to install & sign into `agy` (Google AI Pro) and `codex` (ChatGPT Plus), optionally add `GEMINI_API_KEY` in a `chmod 600` systemd `EnvironmentFile`, and clone desired GitHub repos into `/home/harrytortus/minnie-projects/`.

---

## Historical Prototype Notes (Chronological Archive)
- Minnie is an early local-AI prototype, not a finished always-on assistant. It currently uses a text terminal, not a visual app. Saved chats work, but the planned long-term memory and task queue are not built yet.
- The Raspberry Pi can run a small model locally through Ollama. The Windows PC can optionally supply a larger model through LM Studio. A temporary SSH tunnel is the link between the two machines; it is not an automatic startup service.
- The newer recovery code was tested in an isolated Pi folder (`/home/harrytortus/minnie-recovery-test-20261221`) and in the Windows workspace (`C:\Users\USER\Documents\Minnie-local-messenger`). The stable Pi copy (`/home/harrytortus/MinnieBot/local-messenger`) was not replaced. Keep both copies and existing chat data intact.
- In the isolated test copy, the Pi kept replying when the PC connection was unavailable. A request explicitly sent to the PC failed clearly instead of silently switching models. After the link was manually restarted, the PC replied again. Chat history was recovered after restarting the router process; Pi and Windows histories are separate and do not sync.
- For PC replies, keep Windows awake, LM Studio's server running with its model loaded, and the temporary SSH terminal(s) open. Closing a terminal, losing the connection, or sleeping the PC can interrupt the link. The Pi model is intended to remain usable without the PC, but this prototype has not been proven always-on.
- If the link drops, it currently needs manual recovery. The reverse SSH command used for the Pi-to-PC link is recorded below. Reopening it may ask for the Pi password: enter it directly yourself; do not put it in this file or share it with an assistant. Use the router's /health result, not an AI-generated claim, to check connection status.
- Next time: give this file to the assistant or Antigravity and ask to plan the remaining tests in the isolated copy: unloaded-model recovery, a real PC sleep/network loss, and a Pi reboot followed by saved-chat reload. Record results before deciding whether to update the stable Pi copy or set up automatic startup. The already-passed server stop/start and manual tunnel restart checks need not be repeated just for their own sake.
- These notes are chronological. The reliability update near the end is newer than earlier statements that the PC link had not yet been established. No Pi reboot, stable-copy deployment, startup service or security change was performed.
- Plain-English terms: the router is the program that directs a message to the Pi or PC; /health checks their status. An unloaded model is an AI model that is not currently ready in memory to answer.

## Direction
Minnie is intended as an always-on local assistant on the Raspberry Pi, with persistent memory and a task queue. The Windows PC is the development machine and can provide an optional stronger model when available.
The longer-term vision is a visual office/Studio and a node-based workflow view of the same system. Terrarium and Mycelium are tentative style or name ideas, not final decisions.

## Current prototype
Windows workspace: C:\Users\USER\Documents\Minnie-local-messenger. Antigravity built a Python 3.11 standard-library local router with JSON chat storage, a CLI and optional loopback-only HTTP backend. No UI was built.

## Evidence and limits
Antigravity reports 9/9 unit tests and a live one-way Pi-to-PC relay with saved messages. This is an agent report, not a full code audit. The prototype currently runs on Windows through a temporary SSH tunnel; Pi-only operation, offline behavior and reboot startup are not verified.

## Environment
Pi 5: 16 GB RAM, no AI HAT. Ollama, SSH and Tailscale were active and enabled; Python 3.11.2 and sqlite3 were available. A Pi Qwen2.5 1.5B reply took about 53 s in one test. LM Studio on Windows served Qwen3 4B locally. Preserve /home/harrytortus/MinnieBot; no Pi deployment or reboot was performed.

## Suggested next steps
Review the README and code and rerun tests. Adapt the router and storage to run on the Pi with local Ollama as the default and the PC model optional. Test saved chat, restarts, PC-offline behavior and a real reboot before calling it always-on. Then build durable task-queue/memory features and a UI. Keep existing Pi files intact.

For the Windows test, Pi Ollama was tunneled to 127.0.0.1:11435 and LM Studio used 127.0.0.1:1234. The tunnel is temporary. See Antigravity's Project Minnie Local Router Prototype thread for the detailed report.

## Live test update (2026-12-21)
- Windows router health reached Pi Ollama through the temporary SSH forward on 127.0.0.1:11435 (qwen2.5:1.5b) and PC LM Studio on 127.0.0.1:1234/v1 (qwen/qwen3-4b).
- A live Pi -> PC -> Pi round trip returned all three hops; a separate conversations command listed the resulting Windows conversation with six messages.
- A test-only copy of code, config, tests and README is at /home/harrytortus/minnie-router-test-20261221. No existing conversation data was copied. Its Pi endpoint was changed to local Ollama at 127.0.0.1:11434.
- From that Pi copy, local health and a Pi-targeted send succeeded while the configured PC endpoint was unavailable. Separate conversations and show commands recovered the two-message test chat.
- This was not a physical network-disconnection or reboot test. The Pi copy is not an installed service; PC access from the Pi has not been established. Preserve /home/harrytortus/MinnieBot and existing data.
- Next: design a dependable optional PC connection and recovery, verify startup and saved-chat recovery after reboot, and only then plan an always-on deployment and UI. Keep the Pi usable when the PC is unavailable.

## Pi local setup update (2026-12-21)
- Pi copy: /home/harrytortus/MinnieBot/local-messenger.
- Copied tested code and test data without overwriting the old copy or existing files.
- In that copy, Pi Ollama health was OK at 127.0.0.1:11434; all 9 unit tests passed.
- Pi interactive chat returned a reply; the conversation was listed after exit.
- PI-QUICK-START.md in that folder documents CLI usage and limitations.
- Pi and Windows chats are separate, not synced. Pi-to-PC access still needs a tunnel.
- No Minnie startup service or reboot test was performed; this is still a CLI prototype.

## Pi-to-PC link test (2026-12-21)
- Temporary reverse SSH forward maps Pi loopback 1234 to Windows LM Studio loopback 1234.
- Pi-side health reached both Ollama and PC LM Studio; a Pi -> PC -> Pi round trip passed and was saved in the Pi conversation list.
- Windows command: `ssh -o ExitOnForwardFailure=yes -N -R 127.0.0.1:1234:127.0.0.1:1234 harrytortus@100.87.5.20`
- Keep this SSH tab and LM Studio running. The tunnel ends when the SSH session closes; it is not a startup service. Pi and Windows histories remain separate.

## Reliability update (2026-12-21)
- Antigravity implemented optional PC connectivity and recovery in the Windows workspace. The stable Pi copy was not replaced. Independent mock suites passed 13/13 on Windows and in the isolated Pi recovery copy at /home/harrytortus/minnie-recovery-test-20261221.
- Windows router: stopping and restarting LM Studio showed Pi-only replies, an explicit non-rerouted PC error, recovered health and a PC reply in the same chat. A separate show command reloaded the saved chat after process exit.
- Pi-native isolated copy: with LM Studio stopped, Pi replied, PC was optional offline and an explicit PC request was not rerouted. After LM Studio restarted, health recovered and the PC replied. A separate show command reloaded the saved chat.
- With LM Studio running, the temporary reverse SSH forward was stopped. Pi health remained OK, PC was offline, Pi replied and a PC request failed without rerouting. After the forward was manually restarted and authenticated, the same Pi chat reported recovered health and received a real PC reply. The Pi model's claim that it was connected during the outage was incorrect; use router health, not generated text, as connection evidence.
- LM Studio and the temporary SSH forwards were left running. Reverse SSH recovery was manual, not automatic. Physical PC sleep/network loss, unloaded-model recovery, Pi reboot and post-reboot saved-chat reload remain untested. No startup service, deployment, security change or Pi reboot was performed.
- Unloaded-model test: with the LM Studio server running and Qwen3 4B ejected, Pi-native /health still reported PC OK because the model was available in the list. A PC-targeted request caused LM Studio to load Qwen3 4B on demand and returned a real reply in about 7.3 seconds. The model was READY afterward. Conversation: pi-unloaded-test-20261221 in the isolated Pi test copy. This checks one on-demand load, not PC sleep or reboot.