"""SQLite storage backend for Project Minnie (conversations, memories, tasks)."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from .store import SAFE_ID_RE, StoreError, utc_now_iso


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL UNIQUE,
    conversation_id TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    role TEXT NOT NULL,
    sender TEXT NOT NULL,
    target TEXT,
    model TEXT,
    content TEXT NOT NULL,
    latency_ms INTEGER,
    error_json TEXT,
    relay_from TEXT,
    usage_json TEXT,
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_messages_conv_seq
    ON messages(conversation_id, seq);

CREATE TABLE IF NOT EXISTS memories (
    id TEXT PRIMARY KEY,
    content TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'fact',
    status TEXT NOT NULL DEFAULT 'approved',
    source_conv_id TEXT,
    tags_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_memories_status_updated
    ON memories(status, updated_at);

CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    prompt TEXT NOT NULL,
    routing TEXT NOT NULL DEFAULT 'auto',
    status TEXT NOT NULL DEFAULT 'pending',
    priority INTEGER NOT NULL DEFAULT 0,
    conversation_id TEXT,
    result TEXT,
    used_endpoint TEXT,
    used_model TEXT,
    error_json TEXT,
    write_obsidian_note TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_tasks_status_priority
    ON tasks(status, priority DESC, created_at ASC);
"""


class MinnieDatabase:
    """Thread-safe SQLite database for Project Minnie."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        return conn

    def _init_schema(self) -> None:
        with self.transaction() as conn:
            conn.executescript(SCHEMA_SQL)

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = self._connect()
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def import_legacy_json_dir(self, json_dir: Path) -> int:
        """Import any existing JSON conversation files not yet in SQLite (non-destructive)."""
        path = Path(json_dir)
        if not path.exists() or not path.is_dir():
            return 0

        imported = 0
        with self.transaction() as conn:
            for file_path in sorted(path.glob("*.json")):
                try:
                    raw = json.loads(file_path.read_text(encoding="utf-8"))
                except Exception:
                    continue
                if not isinstance(raw, dict):
                    continue
                cid = str(raw.get("id") or file_path.stem).strip()
                if not SAFE_ID_RE.match(cid):
                    continue
                existing = conn.execute(
                    "SELECT 1 FROM conversations WHERE id = ?",
                    (cid,),
                ).fetchone()
                if existing is not None:
                    continue

                now = utc_now_iso()
                conn.execute(
                    """
                    INSERT INTO conversations (id, title, created_at, updated_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        cid,
                        str(raw.get("title") or "Imported conversation")[:120],
                        str(raw.get("created_at") or now),
                        str(raw.get("updated_at") or now),
                    ),
                )
                for msg in raw.get("messages", []):
                    if not isinstance(msg, dict):
                        continue
                    mid = str(msg.get("id") or f"msg-{uuid.uuid4().hex[:10]}")
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO messages (
                            id, conversation_id, timestamp, role, sender, target,
                            model, content, latency_ms, error_json, relay_from, usage_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            mid,
                            cid,
                            str(msg.get("timestamp") or now),
                            str(msg.get("role") or "user"),
                            str(msg.get("sender") or "user"),
                            msg.get("target"),
                            msg.get("model"),
                            str(msg.get("content") or ""),
                            msg.get("latency_ms"),
                            json.dumps(msg["error"], ensure_ascii=False)
                            if msg.get("error") is not None
                            else None,
                            msg.get("relay_from"),
                            json.dumps(msg["usage"], ensure_ascii=False)
                            if msg.get("usage") is not None
                            else None,
                        ),
                    )
                imported += 1
        return imported


class SQLiteConversationStore:
    """SQLite-backed conversation store matching the ConversationStore interface."""

    def __init__(self, db: MinnieDatabase, legacy_json_dir: Optional[Path] = None) -> None:
        self.db = db
        if legacy_json_dir is not None:
            self.db.import_legacy_json_dir(legacy_json_dir)

    def _validate_id(self, conversation_id: str) -> str:
        cid = conversation_id.strip()
        if not SAFE_ID_RE.match(cid):
            raise StoreError(
                f"Invalid conversation_id {conversation_id!r}. "
                "Use only letters, numbers, hyphens, and underscores (max 80 chars)."
            )
        return cid

    def _row_to_message(self, row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "timestamp": row["timestamp"],
            "role": row["role"],
            "sender": row["sender"],
            "target": row["target"],
            "model": row["model"],
            "content": row["content"],
            "latency_ms": row["latency_ms"],
            "error": json.loads(row["error_json"]) if row["error_json"] else None,
            "relay_from": row["relay_from"],
            "usage": json.loads(row["usage_json"]) if row["usage_json"] else None,
        }

    def create(
        self,
        title: Optional[str] = None,
        conversation_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        if conversation_id is None:
            stamp = utc_now_iso()[:19].replace("-", "").replace("T", "-").replace(":", "")
            cid = f"conv-{stamp}-{uuid.uuid4().hex[:6]}"
        else:
            cid = self._validate_id(conversation_id)

        now = utc_now_iso()
        clean_title = (title or "New conversation").strip()[:120]
        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT 1 FROM conversations WHERE id = ?",
                (cid,),
            ).fetchone()
            if existing is not None:
                raise StoreError(f"Conversation {cid!r} already exists.")
            conn.execute(
                "INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (cid, clean_title, now, now),
            )
        return {
            "id": cid,
            "title": clean_title,
            "created_at": now,
            "updated_at": now,
            "messages": [],
        }

    def get(self, conversation_id: str) -> Dict[str, Any]:
        cid = self._validate_id(conversation_id)
        with self.db.transaction() as conn:
            conv_row = conn.execute(
                "SELECT id, title, created_at, updated_at FROM conversations WHERE id = ?",
                (cid,),
            ).fetchone()
            if conv_row is None:
                raise StoreError(f"Conversation {conversation_id!r} not found.")
            msg_rows = conn.execute(
                """
                SELECT id, timestamp, role, sender, target, model, content,
                       latency_ms, error_json, relay_from, usage_json
                FROM messages
                WHERE conversation_id = ?
                ORDER BY seq ASC
                """,
                (cid,),
            ).fetchall()
        return {
            "id": conv_row["id"],
            "title": conv_row["title"],
            "created_at": conv_row["created_at"],
            "updated_at": conv_row["updated_at"],
            "messages": [self._row_to_message(r) for r in msg_rows],
        }

    def get_or_create(
        self,
        conversation_id: Optional[str] = None,
        title: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not conversation_id:
            return self.create(title=title)
        cid = self._validate_id(conversation_id)
        with self.db.transaction() as conn:
            exists = conn.execute(
                "SELECT 1 FROM conversations WHERE id = ?",
                (cid,),
            ).fetchone()
        if exists is not None:
            return self.get(cid)
        return self.create(title=title, conversation_id=cid)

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
        cid = self._validate_id(conversation_id)
        now = utc_now_iso()
        mid = f"msg-{uuid.uuid4().hex[:10]}"
        entry: Dict[str, Any] = {
            "id": mid,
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
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT title FROM conversations WHERE id = ?",
                (cid,),
            ).fetchone()
            if row is None:
                raise StoreError(f"Conversation {conversation_id!r} not found.")

            conn.execute(
                """
                INSERT INTO messages (
                    id, conversation_id, timestamp, role, sender, target,
                    model, content, latency_ms, error_json, relay_from, usage_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mid,
                    cid,
                    now,
                    role,
                    sender,
                    target,
                    model,
                    content,
                    latency_ms,
                    json.dumps(error, ensure_ascii=False) if error is not None else None,
                    relay_from,
                    json.dumps(usage, ensure_ascii=False) if usage is not None else None,
                ),
            )
            new_title = row["title"]
            if new_title == "New conversation" and role == "user" and content.strip():
                new_title = content.strip().splitlines()[0][:80]
            conn.execute(
                "UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?",
                (new_title, now, cid),
            )
        return entry

    def list_conversations(self) -> List[Dict[str, Any]]:
        with self.db.transaction() as conn:
            rows = conn.execute(
                """
                SELECT c.id, c.title, c.created_at, c.updated_at,
                       COUNT(m.id) AS message_count
                FROM conversations c
                LEFT JOIN messages m ON m.conversation_id = c.id
                GROUP BY c.id
                ORDER BY c.updated_at DESC
                """
            ).fetchall()
        return [
            {
                "id": r["id"],
                "title": r["title"],
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
                "message_count": int(r["message_count"]),
            }
            for r in rows
        ]
