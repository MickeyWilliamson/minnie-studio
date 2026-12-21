"""Core message router connecting local model endpoints with saved chat history."""

from __future__ import annotations

import threading
from typing import Any, Dict, List, Optional

from .clients import EndpointError, LocalModelClient
from .config import AppConfig, ConfigError
from .db import MinnieDatabase, SQLiteConversationStore
from .memory import MemoryStore
from .obsidian import ObsidianVault
from .store import utc_now_iso
from .tasks import TaskQueue


class MinnieRouter:
    """Routes messages between local models (e.g., Pi Ollama and PC LM Studio) and persists chats."""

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
        self.clients: Dict[str, LocalModelClient] = {
            name: LocalModelClient(ep) for name, ep in config.endpoints.items()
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

    def _get_client(self, target: str) -> LocalModelClient:
        ep = self.config.get_endpoint(target)
        return self.clients[ep.name]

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
        if target:
            client = self._get_client(target)
            res = client.health_check()
            track = self._record_endpoint_outcome(res.endpoint, ok=res.ok, error=res.error)
            ep_info = {**res.to_dict(), **track}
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
            results[name] = {**res.to_dict(), **track}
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
    ) -> Dict[str, Any]:
        """Send a message to a single endpoint and persist both prompt and reply/error."""
        text = message.strip()
        if not text:
            raise ValueError("Message cannot be empty.")

        client = self._get_client(target)
        ep_name = client.config.name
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
        )

        try:
            with self._endpoint_locks[ep_name]:
                reply = client.chat(
                    chat_messages,
                    model_override=model,
                    timeout=timeout,
                )
        except EndpointError as exc:
            err_dict = exc.to_dict()
            err_dict["optional"] = client.config.optional
            err_dict["rerouted"] = False
            err_dict["hint"] = self._build_unavailable_hint(ep_name, client.config.optional)
            track = self._record_endpoint_outcome(ep_name, ok=False, error=err_dict)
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
                "optional": client.config.optional,
                "rerouted": False,
                "recovered": False,
                "consecutive_failures": track["consecutive_failures"],
                "request_message": user_entry,
                "reply_message": err_entry,
                "error": err_dict,
            }

        track = self._record_endpoint_outcome(ep_name, ok=True)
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

        return {
            "ok": True,
            "conversation_id": cid,
            "target": ep_name,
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
