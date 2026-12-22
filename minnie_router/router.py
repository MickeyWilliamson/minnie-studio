"""Core message router connecting local models and CLI/cloud agents with saved chat history."""

from __future__ import annotations

import threading
from typing import Any, Dict, List, Optional

from .agents import build_client
from .clients import EndpointError, LocalModelClient
from .config import AppConfig, ConfigError, EndpointConfig
from .db import AgentProfileStore, MinnieDatabase, SQLiteConversationStore
from .flows import FlowStore
from .memory import MemoryStore
from .obsidian import ObsidianVault
from .projects import ProjectWorkspaceManager
from .store import utc_now_iso
from .tasks import TaskQueue


DEFAULT_ROSTER_META: Dict[str, Dict[str, str]] = {
    "pi": {
        "role_name": "Always-On Keeper",
        "creature": "moss-beetle",
        "accent_color": "#22E57A",
        "description": "24/7 local Raspberry Pi companion (free, offline-capable).",
    },
    "pc": {
        "role_name": "Private Drafter",
        "creature": "terracotta-owl",
        "accent_color": "#1A8CFF",
        "description": "Optional Windows PC GPU powerhouse via Tailscale.",
    },
    "gemini": {
        "role_name": "Quick Muse",
        "creature": "sun-firefly",
        "accent_color": "#FFD91A",
        "description": "Lightweight Gemini chat via free API key (zero Antigravity quota burn).",
    },
    "agy": {
        "role_name": "Creative Architect",
        "creature": "crystal-fern",
        "accent_color": "#C83DFF",
        "description": "Antigravity CLI on your Google AI Pro plan (Think & Build modes).",
    },
    "codex": {
        "role_name": "Code Crafter",
        "creature": "mycelium-weaver",
        "accent_color": "#FF8A00",
        "description": "OpenAI Codex CLI on your ChatGPT Plus plan (Think & Build modes).",
    },
}


class MinnieRouter:
    """Routes messages between local models, CLI agents, and cloud chat with durable SQLite storage."""

    def __init__(
        self,
        config: AppConfig,
        store: Optional[Any] = None,
        db: Optional[MinnieDatabase] = None,
    ) -> None:
        self.config = config
        self.db = db or MinnieDatabase(config.resolved_db_path())
        self.store = store or SQLiteConversationStore(self.db, legacy_json_dir=config.data_dir)
        self.memory = MemoryStore(self.db)
        self.tasks = TaskQueue(self.db)
        self.obsidian = ObsidianVault(config.obsidian)
        self.projects = ProjectWorkspaceManager(config.projects)
        self.flows = FlowStore(self.db)
        self.profiles = AgentProfileStore(self.db)
        self.clients: Dict[str, Any] = {
            name: build_client(ep) for name, ep in config.endpoints.items()
        }
        self._endpoint_locks: Dict[str, threading.Lock] = {
            name: threading.Lock() for name in config.endpoints
        }
        self._state_lock = threading.Lock()
        self._endpoint_states: Dict[str, Dict[str, Any]] = {
            name: {
                "state": "unknown",
                "last_checked_at": None,
                "last_ok_at": None,
                "recovered_at": None,
                "consecutive_failures": 0,
                "last_error": None,
            }
            for name in config.endpoints
        }
        self._activity_lock = threading.Lock()
        self._active_runs: Dict[str, Dict[str, Any]] = {}
        self._recent_events: List[Dict[str, Any]] = []

    def _get_client(self, target: str) -> Any:
        ep = self.config.get_endpoint(target)
        return self.clients[ep.name]

    def _client_quota(self, client: Any) -> Optional[Dict[str, Any]]:
        fn = getattr(client, "quota_info", None)
        if callable(fn):
            try:
                return fn()
            except Exception:
                return None
        return None

    def _local_usage_map(self) -> Dict[str, Dict[str, Dict[str, int]]]:
        fn = getattr(self.store, "usage_stats_by_endpoint", None)
        if callable(fn):
            try:
                return fn()
            except Exception:
                return {}
        return {}

    @staticmethod
    def _format_tokens_short(tokens: int) -> str:
        if tokens >= 1_000_000:
            return f"{tokens / 1_000_000:.1f}M tok"
        if tokens >= 1_000:
            return f"{tokens / 1_000:.1f}k tok"
        if tokens > 0:
            return f"{tokens} tok"
        return ""

    @staticmethod
    def _parse_provider_quota_buckets(
        quota: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Extract normalized 5-hour and weekly percentages + reset times from provider telemetry."""
        out: Dict[str, Any] = {
            "five_hour_pct": None,
            "five_hour_reset": None,
            "weekly_pct": None,
            "weekly_reset": None,
        }
        if not isinstance(quota, dict):
            return out

        # Live agy usage --json format: command.data.groups[].buckets[].remaining_fraction
        cmd = quota.get("command")
        data = cmd.get("data") if isinstance(cmd, dict) else None
        groups = data.get("groups") if isinstance(data, dict) else None
        if isinstance(groups, list) and groups:
            primary = next(
                (g for g in groups if isinstance(g, dict) and "gemini" in str(g.get("name", "")).lower()),
                groups[0] if isinstance(groups[0], dict) else None,
            )
            buckets = primary.get("buckets") if isinstance(primary, dict) else None
            if isinstance(buckets, list):
                for b in buckets:
                    if not isinstance(b, dict):
                        continue
                    frac = b.get("remaining_fraction")
                    if not isinstance(frac, (int, float)):
                        continue
                    pct = max(0, min(100, int(round(float(frac) * 100))))
                    win = str(b.get("window") or "").lower()
                    bid = str(b.get("id") or "").lower()
                    reset_t = b.get("reset_time")
                    if win == "5h" or "5h" in bid:
                        out["five_hour_pct"] = pct
                        out["five_hour_reset"] = reset_t
                    elif win == "weekly" or "weekly" in bid:
                        out["weekly_pct"] = pct
                        out["weekly_reset"] = reset_t

        # Legacy/mock fallback format: {"fiveHour": {"remainingPercent": 82}, "weekly": {"remainingPercent": 91}}
        if out["five_hour_pct"] is None:
            for k in ("fiveHour", "five_hour", "session"):
                b = quota.get(k)
                if isinstance(b, dict):
                    for pk in ("remainingPercent", "remaining_percent", "percentRemaining"):
                        val = b.get(pk)
                        if isinstance(val, (int, float)):
                            out["five_hour_pct"] = max(0, min(100, int(round(float(val)))))
                            out["five_hour_reset"] = b.get("resetTime") or b.get("reset_time")
                            break
        if out["weekly_pct"] is None:
            b = quota.get("weekly")
            if isinstance(b, dict):
                for pk in ("remainingPercent", "remaining_percent", "percentRemaining"):
                    val = b.get(pk)
                    if isinstance(val, (int, float)):
                        out["weekly_pct"] = max(0, min(100, int(round(float(val)))))
                        out["weekly_reset"] = b.get("resetTime") or b.get("reset_time")
                        break
        return out

    def _build_usage_summary(
        self,
        ep: EndpointConfig,
        quota: Optional[Dict[str, Any]],
        local_map: Dict[str, Dict[str, Dict[str, int]]],
    ) -> Dict[str, Any]:
        loc = local_map.get(
            ep.name,
            {
                "window_5h": {"turns": 0, "tokens": 0},
                "window_7d": {"turns": 0, "tokens": 0},
            },
        )
        t5 = int(loc["window_5h"]["turns"])
        k5 = int(loc["window_5h"]["tokens"])
        t7 = int(loc["window_7d"]["turns"])
        k7 = int(loc["window_7d"]["tokens"])

        def _fmt_local(turns: int, toks: int) -> str:
            tok_str = self._format_tokens_short(toks)
            base = f"{turns} turn" if turns == 1 else f"{turns} turns"
            return f"{base} ({tok_str})" if tok_str else base

        if ep.provider in {"ollama", "openai_compat"}:
            return {
                "tier": "local_free",
                "badge_short": "∞ Free Local",
                "chip_badge": "∞",
                "five_hour_pct": None,
                "weekly_pct": None,
                "five_hour_reset": None,
                "weekly_reset": None,
                "five_hour_label": f"∞ Unlimited · {_fmt_local(t5, k5)}",
                "weekly_label": f"∞ Unlimited · {_fmt_local(t7, k7)}",
                "local_5h": loc["window_5h"],
                "local_7d": loc["window_7d"],
                "note": "Runs locally on your own hardware — zero subscription quota.",
            }

        if ep.provider == "agy_cli":
            parsed = self._parse_provider_quota_buckets(quota)
            p5 = parsed["five_hour_pct"]
            pw = parsed["weekly_pct"]
            if p5 is not None and pw is not None:
                badge = f"5h {p5}% · Wk {pw}%"
                chip = f"5h {p5}%·Wk {pw}%"
            elif p5 is not None:
                badge = f"5h {p5}% left"
                chip = f"5h {p5}%"
            elif pw is not None:
                badge = f"Wk {pw}% left"
                chip = f"Wk {pw}%"
            else:
                badge = f"5h {t5}t · Wk {t7}t"
                chip = f"5h {t5}t"
            return {
                "tier": "subscription_quota",
                "badge_short": badge,
                "chip_badge": chip,
                "five_hour_pct": p5,
                "weekly_pct": pw,
                "five_hour_reset": parsed["five_hour_reset"],
                "weekly_reset": parsed["weekly_reset"],
                "five_hour_label": f"{p5}% left" if p5 is not None else _fmt_local(t5, k5),
                "weekly_label": f"{pw}% left" if pw is not None else _fmt_local(t7, k7),
                "local_5h": loc["window_5h"],
                "local_7d": loc["window_7d"],
                "note": "Live Google AI Pro subscription limits reported by agy CLI.",
            }

        if ep.provider == "codex_cli":
            return {
                "tier": "subscription_tracked",
                "badge_short": f"Plus · 5h {t5}t · Wk {t7}t",
                "chip_badge": f"5h {t5}t·Wk {t7}t",
                "five_hour_pct": None,
                "weekly_pct": None,
                "five_hour_reset": None,
                "weekly_reset": None,
                "five_hour_label": _fmt_local(t5, k5),
                "weekly_label": _fmt_local(t7, k7),
                "local_5h": loc["window_5h"],
                "local_7d": loc["window_7d"],
                "note": "ChatGPT Plus activity tracked by Minnie (Codex CLI does not expose % quota externally yet).",
            }

        # gemini_api
        return {
            "tier": "api_tracked",
            "badge_short": f"Free API · 5h {t5}t · Wk {t7}t",
            "chip_badge": f"5h {t5}t·Wk {t7}t",
            "five_hour_pct": None,
            "weekly_pct": None,
            "five_hour_reset": None,
            "weekly_reset": None,
            "five_hour_label": _fmt_local(t5, k5),
            "weekly_label": _fmt_local(t7, k7),
            "local_5h": loc["window_5h"],
            "local_7d": loc["window_7d"],
            "note": "Google AI Studio free-tier chat (tracked locally; separate from Antigravity Pro quota).",
        }

    def _profile_for_endpoint(
        self,
        ep: EndpointConfig,
        overrides: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        defaults = DEFAULT_ROSTER_META.get(ep.name, {})
        ov = (overrides if overrides is not None else self.profiles.list_profiles()).get(ep.name) or {}
        return {
            "endpoint": ep.name,
            "label": ep.label,
            "provider": ep.provider,
            "optional": ep.optional,
            "supports_build": ep.supports_build,
            "think_model": ep.think_model or ep.model,
            "build_model": ep.build_model or ep.model,
            "role_name": ov.get("role_name") or ep.role_name or defaults.get("role_name") or ep.label,
            "creature": ov.get("creature") or ep.creature or defaults.get("creature") or "moss-beetle",
            "accent_color": ov.get("accent_color") or ep.accent_color or defaults.get("accent_color") or "#1A8CFF",
            "description": ov.get("description") or ep.description or defaults.get("description") or "",
        }

    def roster(self) -> List[Dict[str, Any]]:
        """Return merged engine + customizable Studio Role roster for all configured endpoints."""
        overrides = self.profiles.list_profiles()
        local_usage = self._local_usage_map()
        items: List[Dict[str, Any]] = []
        with self._state_lock:
            states_copy = {k: dict(v) for k, v in self._endpoint_states.items()}
        with self._activity_lock:
            active_copy = {k: dict(v) for k, v in self._active_runs.items()}

        for name, ep in self.config.endpoints.items():
            entry = self._profile_for_endpoint(ep, overrides=overrides)
            st = states_copy.get(name, {})
            quota = self._client_quota(self.clients[name])
            entry["state"] = st.get("state", "unknown")
            entry["active"] = active_copy.get(name)
            entry["quota"] = quota
            entry["usage_summary"] = self._build_usage_summary(ep, quota, local_usage)
            items.append(entry)
        return items

    def update_roster_profile(
        self,
        endpoint: str,
        *,
        role_name: Optional[str] = None,
        creature: Optional[str] = None,
        accent_color: Optional[str] = None,
        description: Optional[str] = None,
    ) -> Dict[str, Any]:
        ep = self.config.get_endpoint(endpoint)
        self.profiles.upsert(
            ep.name,
            role_name=role_name,
            creature=creature,
            accent_color=accent_color,
            description=description,
        )
        return self._profile_for_endpoint(ep)

    def _begin_activity(
        self,
        endpoint: str,
        *,
        mode: str,
        summary: str,
        source: str = "user",
        project: Optional[str] = None,
    ) -> None:
        now = utc_now_iso()
        record = {
            "endpoint": endpoint,
            "mode": mode,
            "status": "building" if mode == "build" else "thinking",
            "source": source,
            "project": project,
            "summary": summary[:140],
            "started_at": now,
        }
        with self._activity_lock:
            self._active_runs[endpoint] = record
            self._recent_events.append(
                {
                    "type": "start",
                    "timestamp": now,
                    "from": source,
                    "to": endpoint,
                    "mode": mode,
                    "project": project,
                }
            )
            if len(self._recent_events) > 30:
                self._recent_events = self._recent_events[-30:]

    def _end_activity(
        self,
        endpoint: str,
        *,
        ok: bool,
        mode: str,
        source: str = "user",
        latency_ms: Optional[int] = None,
        error_kind: Optional[str] = None,
    ) -> None:
        now = utc_now_iso()
        with self._activity_lock:
            self._active_runs.pop(endpoint, None)
            self._recent_events.append(
                {
                    "type": "complete" if ok else "error",
                    "timestamp": now,
                    "from": source,
                    "to": endpoint,
                    "mode": mode,
                    "ok": ok,
                    "latency_ms": latency_ms,
                    "error_kind": error_kind,
                }
            )
            if len(self._recent_events) > 30:
                self._recent_events = self._recent_events[-30:]

    def activity_snapshot(self) -> Dict[str, Any]:
        """Return live running agents, recent pulse events, and cached quota telemetry."""
        with self._activity_lock:
            active = {k: dict(v) for k, v in self._active_runs.items()}
            events = list(self._recent_events[-20:])
        quotas: Dict[str, Any] = {}
        for name, client in self.clients.items():
            # Read cached quota without blocking on subprocesses
            if hasattr(client, "_quota_cache") and getattr(client, "_quota_cache") is not None:
                quotas[name] = getattr(client, "_quota_cache")
        return {
            "active": active,
            "recent_events": events,
            "quotas": quotas,
            "timestamp": utc_now_iso(),
        }

    def _record_endpoint_outcome(
        self,
        name: str,
        *,
        ok: bool,
        error: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Update in-memory reachability state so recovery transitions are visible."""
        now = utc_now_iso()
        with self._state_lock:
            st = self._endpoint_states[name]
            prev_state = st["state"]
            recovered = ok and prev_state == "offline"
            st["last_checked_at"] = now
            if ok:
                st["state"] = "online"
                st["last_ok_at"] = now
                st["consecutive_failures"] = 0
                st["last_error"] = None
                if recovered:
                    st["recovered_at"] = now
            else:
                st["state"] = "offline"
                st["consecutive_failures"] = int(st["consecutive_failures"]) + 1
                st["last_error"] = error
            return {
                "state": st["state"],
                "previous_state": prev_state,
                "recovered": recovered,
                "last_checked_at": st["last_checked_at"],
                "last_ok_at": st["last_ok_at"],
                "recovered_at": st["recovered_at"],
                "consecutive_failures": st["consecutive_failures"],
            }

    def _build_unavailable_hint(self, ep_name: str, optional: bool) -> str:
        """Build a clear, non-rerouting recovery hint for an unavailable endpoint."""
        required_others = [
            name
            for name, ep in self.config.endpoints.items()
            if name != ep_name and not ep.optional
        ]
        if optional:
            alt = (
                f" You can continue using {', '.join(required_others)} while '{ep_name}' is offline, "
                f"or reconnect '{ep_name}' and retry."
                if required_others
                else f" Reconnect '{ep_name}' and retry."
            )
            return (
                f"Optional endpoint '{ep_name}' is currently unavailable. "
                f"This request was NOT rerouted.{alt}"
            )
        return (
            f"Required endpoint '{ep_name}' is currently unavailable. "
            "This request was NOT rerouted. Check that the local model service is running and retry."
        )

    def health(self, target: Optional[str] = None) -> Dict[str, Any]:
        """Verify reachability and available models for one or all configured endpoints."""
        overrides = self.profiles.list_profiles()
        local_usage = self._local_usage_map()
        if target:
            client = self._get_client(target)
            res = client.health_check()
            track = self._record_endpoint_outcome(res.endpoint, ok=res.ok, error=res.error)
            profile = self._profile_for_endpoint(client.config, overrides=overrides)
            quota = self._client_quota(client)
            ep_info = {
                **res.to_dict(),
                **track,
                "supports_build": client.config.supports_build,
                "think_model": profile["think_model"],
                "build_model": profile["build_model"],
                "role_name": profile["role_name"],
                "creature": profile["creature"],
                "accent_color": profile["accent_color"],
                "description": profile["description"],
                "quota": quota,
                "usage_summary": self._build_usage_summary(client.config, quota, local_usage),
            }
            status = "ok" if res.ok else "unavailable"
            return {
                "status": status,
                "ready": res.ok,
                "all_ok": res.ok,
                "degraded_endpoints": [res.endpoint] if (not res.ok and res.optional) else [],
                "unavailable_required_endpoints": (
                    [res.endpoint] if (not res.ok and not res.optional) else []
                ),
                "endpoints": {res.endpoint: ep_info},
            }

        results: Dict[str, Any] = {}
        all_ok = True
        degraded_endpoints: List[str] = []
        unavailable_required: List[str] = []

        for name, client in self.clients.items():
            res = client.health_check()
            track = self._record_endpoint_outcome(name, ok=res.ok, error=res.error)
            profile = self._profile_for_endpoint(client.config, overrides=overrides)
            quota = self._client_quota(client)
            results[name] = {
                **res.to_dict(),
                **track,
                "supports_build": client.config.supports_build,
                "think_model": profile["think_model"],
                "build_model": profile["build_model"],
                "role_name": profile["role_name"],
                "creature": profile["creature"],
                "accent_color": profile["accent_color"],
                "description": profile["description"],
                "quota": quota,
                "usage_summary": self._build_usage_summary(client.config, quota, local_usage),
            }
            if not res.ok:
                all_ok = False
                if res.optional:
                    degraded_endpoints.append(name)
                else:
                    unavailable_required.append(name)

        ready = len(unavailable_required) == 0
        if all_ok:
            status = "ok"
        elif ready:
            status = "degraded"
        else:
            status = "unavailable"

        return {
            "status": status,
            "ready": ready,
            "all_ok": all_ok,
            "degraded_endpoints": degraded_endpoints,
            "unavailable_required_endpoints": unavailable_required,
            "endpoints": results,
        }

    def _build_context_messages(
        self,
        conversation: Dict[str, Any],
        target_name: str,
        system_prompt: Optional[str] = None,
        latest_user_text: str = "",
        extra_context_block: Optional[str] = None,
    ) -> List[Dict[str, str]]:
        """Convert recent saved conversation history and approved memories into chat API messages."""
        ep = self.config.get_endpoint(target_name)
        effective_system = system_prompt if system_prompt is not None else ep.system_prompt

        approved_memories = self.memory.relevant_for_prompt(latest_user_text, limit=5)
        if approved_memories:
            mem_lines = [f"- [{m['category']}] {m['content']}" for m in approved_memories]
            mem_block = "Approved user memories (use when relevant):\n" + "\n".join(mem_lines)
            effective_system = (
                f"{effective_system}\n\n{mem_block}" if effective_system else mem_block
            )

        if extra_context_block:
            effective_system = (
                f"{effective_system}\n\n{extra_context_block}"
                if effective_system
                else extra_context_block
            )

        messages: List[Dict[str, str]] = []
        if effective_system:
            messages.append({"role": "system", "content": effective_system})

        saved = conversation.get("messages", [])
        if self.config.history_limit > 0:
            recent = saved[-self.config.history_limit :]
        else:
            recent = []

        for item in recent:
            if item.get("error"):
                continue
            content = str(item.get("content", "")).strip()
            if not content:
                continue
            role = item.get("role")
            sender = item.get("sender")
            if role == "assistant" and sender == target_name:
                messages.append({"role": "assistant", "content": content})
            elif role == "assistant" and sender and sender != target_name:
                # Present replies from the other model clearly as context for this model.
                messages.append(
                    {
                        "role": "user",
                        "content": f"[Message from {sender}]: {content}",
                    }
                )
            else:
                messages.append({"role": "user", "content": content})

        return messages

    def send(
        self,
        target: str,
        message: str,
        *,
        conversation_id: Optional[str] = None,
        model: Optional[str] = None,
        system_prompt: Optional[str] = None,
        timeout: Optional[float] = None,
        sender: str = "user",
        relay_from: Optional[str] = None,
        mode: str = "think",
        project: Optional[str] = None,
        obsidian_note: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Send a message to a single endpoint and persist both prompt and reply/error."""
        text = message.strip()
        if not text:
            raise ValueError("Message cannot be empty.")

        clean_mode = (mode or "think").strip().lower()
        if clean_mode not in {"think", "build"}:
            raise ValueError(f"Invalid mode {mode!r}. Expected 'think' or 'build'.")

        client = self._get_client(target)
        ep_name = client.config.name
        clean_project = project.strip() if project and project.strip() else None
        branch_info: Optional[Dict[str, Any]] = None
        build_cwd = None

        if clean_mode == "build":
            if not client.config.supports_build:
                raise ValueError(
                    f"Endpoint '{ep_name}' ({client.config.label}) does not support Build mode."
                )
            if not clean_project:
                raise ValueError("Build mode requires selecting a sandboxed project folder.")
            branch_info = self.projects.prepare_build_branch(clean_project, slug=text[:28])
            build_cwd = self.projects.resolve_project_path(clean_project)

        extra_context_block: Optional[str] = None
        attached_note_path: Optional[str] = None
        if obsidian_note and obsidian_note.strip():
            note_data = self.obsidian.read_note(obsidian_note.strip())
            attached_note_path = note_data["path"]
            note_snippet = str(note_data.get("content") or "")[:12000]
            extra_context_block = (
                f"Attached Obsidian note (read-only) `{attached_note_path}`:\n"
                f"```markdown\n{note_snippet}\n```"
            )

        conv = self.store.get_or_create(conversation_id=conversation_id)
        cid = conv["id"]

        user_entry = self.store.append_message(
            cid,
            role="user",
            sender=sender,
            target=ep_name,
            content=text,
            relay_from=relay_from,
        )

        # Reload conversation so context includes the message we just saved.
        updated_conv = self.store.get(cid)
        chat_messages = self._build_context_messages(
            updated_conv,
            target_name=ep_name,
            system_prompt=system_prompt,
            latest_user_text=text,
            extra_context_block=extra_context_block,
        )

        self._begin_activity(
            ep_name,
            mode=clean_mode,
            summary=text,
            source=sender,
            project=clean_project,
        )
        try:
            with self._endpoint_locks[ep_name]:
                if isinstance(client, LocalModelClient):
                    reply = client.chat(
                        chat_messages,
                        model_override=model,
                        timeout=timeout,
                    )
                else:
                    reply = client.chat(
                        chat_messages,
                        model_override=model,
                        timeout=timeout,
                        mode=clean_mode,
                        cwd=build_cwd,
                        project_name=clean_project,
                    )
        except EndpointError as exc:
            err_dict = exc.to_dict()
            err_dict["optional"] = client.config.optional
            err_dict["rerouted"] = False
            err_dict["hint"] = self._build_unavailable_hint(ep_name, client.config.optional)
            track = self._record_endpoint_outcome(ep_name, ok=False, error=err_dict)
            self._end_activity(
                ep_name,
                ok=False,
                mode=clean_mode,
                source=sender,
                error_kind=exc.kind,
            )
            err_entry = self.store.append_message(
                cid,
                role="error",
                sender=ep_name,
                target=sender,
                content="",
                model=model or client.config.model,
                error=err_dict,
                relay_from=relay_from,
            )
            return {
                "ok": False,
                "conversation_id": cid,
                "target": ep_name,
                "mode": clean_mode,
                "project": clean_project,
                "attached_note": attached_note_path,
                "optional": client.config.optional,
                "rerouted": False,
                "recovered": False,
                "consecutive_failures": track["consecutive_failures"],
                "request_message": user_entry,
                "reply_message": err_entry,
                "error": err_dict,
            }

        track = self._record_endpoint_outcome(ep_name, ok=True)
        self._end_activity(
            ep_name,
            ok=True,
            mode=clean_mode,
            source=sender,
            latency_ms=reply.latency_ms,
        )
        reply_entry = self.store.append_message(
            cid,
            role="assistant",
            sender=ep_name,
            target=sender,
            content=reply.content,
            model=reply.model,
            latency_ms=reply.latency_ms,
            relay_from=relay_from,
            usage=reply.raw_usage,
        )

        git_summary = None
        if clean_mode == "build" and clean_project:
            try:
                git_summary = self.projects.get_diff_summary(clean_project)
            except Exception:
                git_summary = None

        return {
            "ok": True,
            "conversation_id": cid,
            "target": ep_name,
            "mode": clean_mode,
            "project": clean_project,
            "branch": branch_info["branch"] if branch_info else None,
            "git_summary": git_summary,
            "attached_note": attached_note_path,
            "optional": client.config.optional,
            "rerouted": False,
            "recovered": track["recovered"],
            "model": reply.model,
            "latency_ms": reply.latency_ms,
            "request_message": user_entry,
            "reply_message": reply_entry,
            "error": None,
        }

    def relay(
        self,
        source: str,
        target: str,
        message: str,
        *,
        conversation_id: Optional[str] = None,
        instruction: Optional[str] = None,
        round_trip: bool = False,
        source_model: Optional[str] = None,
        target_model: Optional[str] = None,
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Ask source model, pass its reply to target model, and optionally return to source."""
        source_ep = self.config.get_endpoint(source)
        target_ep = self.config.get_endpoint(target)
        if source_ep.name == target_ep.name:
            raise ConfigError("Relay source and target must be different endpoints.")

        text = message.strip()
        if not text:
            raise ValueError("Relay message cannot be empty.")

        steps: List[Dict[str, Any]] = []

        # Step 1: User -> Source
        step1 = self.send(
            source_ep.name,
            text,
            conversation_id=conversation_id,
            model=source_model,
            timeout=timeout,
            sender="user",
        )
        cid = step1["conversation_id"]
        steps.append({"hop": 1, "from": "user", "to": source_ep.name, **step1})
        if not step1["ok"]:
            return {
                "ok": False,
                "conversation_id": cid,
                "source": source_ep.name,
                "target": target_ep.name,
                "round_trip": round_trip,
                "steps": steps,
                "error": step1["error"],
            }

        source_reply_text = step1["reply_message"]["content"]
        if instruction and instruction.strip():
            forward_prompt = (
                f"Relayed from {source_ep.label} ({source_ep.name}):\n\n"
                f"{source_reply_text}\n\n"
                f"Instruction: {instruction.strip()}"
            )
        else:
            forward_prompt = (
                f"Relayed from {source_ep.label} ({source_ep.name}). "
                f"Please respond to or review this message:\n\n{source_reply_text}"
            )

        # Step 2: Source -> Target
        step2 = self.send(
            target_ep.name,
            forward_prompt,
            conversation_id=cid,
            model=target_model,
            timeout=timeout,
            sender=source_ep.name,
            relay_from=source_ep.name,
        )
        steps.append({"hop": 2, "from": source_ep.name, "to": target_ep.name, **step2})
        if not step2["ok"] or not round_trip:
            return {
                "ok": step2["ok"],
                "conversation_id": cid,
                "source": source_ep.name,
                "target": target_ep.name,
                "round_trip": round_trip,
                "steps": steps,
                "error": step2["error"],
            }

        # Step 3 (optional round-trip): Target -> Source
        target_reply_text = step2["reply_message"]["content"]
        return_prompt = (
            f"Reply from {target_ep.label} ({target_ep.name}):\n\n"
            f"{target_reply_text}\n\n"
            "Provide a concise follow-up or summary for the user."
        )
        step3 = self.send(
            source_ep.name,
            return_prompt,
            conversation_id=cid,
            model=source_model,
            timeout=timeout,
            sender=target_ep.name,
            relay_from=target_ep.name,
        )
        steps.append({"hop": 3, "from": target_ep.name, "to": source_ep.name, **step3})
        return {
            "ok": step3["ok"],
            "conversation_id": cid,
            "source": source_ep.name,
            "target": target_ep.name,
            "round_trip": round_trip,
            "steps": steps,
            "error": step3["error"],
        }

    def run_next_task(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        """Run the highest-priority eligible queued task using router + optional Obsidian vault."""
        return self.tasks.run_next(self, vault=self.obsidian, timeout=timeout)

    def run_flow(
        self,
        flow_id: str,
        prompt: str,
        *,
        conversation_id: Optional[str] = None,
        project: Optional[str] = None,
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Execute a saved visual Patchbay Flow sequentially across configured agents."""
        return self.flows.run_flow(
            flow_id,
            prompt,
            self,
            conversation_id=conversation_id,
            project=project,
            timeout=timeout,
        )
