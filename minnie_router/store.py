"""Local JSON-backed conversation store."""

from __future__ import annotations

import json
import os
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class StoreError(ValueError):
    """Raised when a conversation ID is invalid or not found."""


class ConversationStore:
    """Persists conversations as human-readable JSON files in a local directory."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def _validate_id(self, conversation_id: str) -> str:
        cid = conversation_id.strip()
        if not SAFE_ID_RE.match(cid):
            raise StoreError(
                f"Invalid conversation_id {conversation_id!r}. "
                "Use only letters, numbers, hyphens, and underscores (max 80 chars)."
            )
        return cid

    def _path_for(self, conversation_id: str) -> Path:
        cid = self._validate_id(conversation_id)
        return self.data_dir / f"{cid}.json"

    def _write_atomic(self, path: Path, payload: Dict[str, Any]) -> None:
        tmp_path = path.with_suffix(f".json.{uuid.uuid4().hex[:8]}.tmp")
        serialized = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
        tmp_path.write_text(serialized, encoding="utf-8")
        os.replace(tmp_path, path)

    def create(
        self,
        title: Optional[str] = None,
        conversation_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Create and persist a new empty conversation."""
        with self._lock:
            if conversation_id is None:
                stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
                cid = f"conv-{stamp}-{uuid.uuid4().hex[:6]}"
            else:
                cid = self._validate_id(conversation_id)

            path = self._path_for(cid)
            if path.exists():
                raise StoreError(f"Conversation {cid!r} already exists.")

            now = utc_now_iso()
            conv: Dict[str, Any] = {
                "id": cid,
                "title": (title or "New conversation").strip()[:120],
                "created_at": now,
                "updated_at": now,
                "messages": [],
            }
            self._write_atomic(path, conv)
            return conv

    def get(self, conversation_id: str) -> Dict[str, Any]:
        """Load an existing conversation by ID."""
        path = self._path_for(conversation_id)
        if not path.exists():
            raise StoreError(f"Conversation {conversation_id!r} not found.")
        return json.loads(path.read_text(encoding="utf-8"))

    def get_or_create(
        self,
        conversation_id: Optional[str] = None,
        title: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Return an existing conversation or create a new one."""
        if not conversation_id:
            return self.create(title=title)
        path = self._path_for(conversation_id)
        if path.exists():
            return self.get(conversation_id)
        return self.create(title=title, conversation_id=conversation_id)

    def append_message(
        self,
        conversation_id: str,
        *,
        role: str,
        sender: str,
        target: Optional[str],
        content: str,
        model: Optional[str] = None,
        latency_ms: Optional[int] = None,
        error: Optional[Dict[str, Any]] = None,
        relay_from: Optional[str] = None,
        usage: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Append a message entry to a conversation and persist it immediately."""
        with self._lock:
            path = self._path_for(conversation_id)
            if not path.exists():
                raise StoreError(f"Conversation {conversation_id!r} not found.")

            conv = json.loads(path.read_text(encoding="utf-8"))
            now = utc_now_iso()
            entry: Dict[str, Any] = {
                "id": f"msg-{uuid.uuid4().hex[:10]}",
                "timestamp": now,
                "role": role,
                "sender": sender,
                "target": target,
                "model": model,
                "content": content,
                "latency_ms": latency_ms,
                "error": error,
                "relay_from": relay_from,
                "usage": usage,
            }
            conv["messages"].append(entry)
            conv["updated_at"] = now
            if conv.get("title") == "New conversation" and role == "user" and content.strip():
                conv["title"] = content.strip().splitlines()[0][:80]
            self._write_atomic(path, conv)
            return entry

    def list_conversations(self) -> List[Dict[str, Any]]:
        """List saved conversations sorted by most recently updated first."""
        items: List[Dict[str, Any]] = []
        for path in self.data_dir.glob("*.json"):
            try:
                conv = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            messages = conv.get("messages", [])
            items.append(
                {
                    "id": conv.get("id", path.stem),
                    "title": conv.get("title", ""),
                    "created_at": conv.get("created_at", ""),
                    "updated_at": conv.get("updated_at", ""),
                    "message_count": len(messages) if isinstance(messages, list) else 0,
                }
            )
        items.sort(key=lambda item: item.get("updated_at", ""), reverse=True)
        return items
