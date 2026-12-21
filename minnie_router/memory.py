"""Hybrid long-term memory store backed by SQLite."""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from typing import Any, Dict, List, Optional, Sequence

from .db import MinnieDatabase
from .store import StoreError, utc_now_iso


VALID_MEMORY_STATUSES = {"approved", "proposed", "archived"}
VALID_MEMORY_CATEGORIES = {"fact", "project", "idea", "preference", "reminder", "note"}
WORD_RE = re.compile(r"[a-z0-9]{3,}")


class MemoryStore:
    """Stores approved and proposed long-term memories in SQLite."""

    def __init__(self, db: MinnieDatabase) -> None:
        self.db = db

    def _row_to_dict(self, row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "content": row["content"],
            "category": row["category"],
            "status": row["status"],
            "source_conv_id": row["source_conv_id"],
            "tags": json.loads(row["tags_json"]) if row["tags_json"] else [],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def _clean_tags(self, tags: Optional[Sequence[str]]) -> List[str]:
        if not tags:
            return []
        cleaned: List[str] = []
        for t in tags:
            s = str(t).strip().lower()
            if s and s not in cleaned:
                cleaned.append(s[:40])
        return cleaned[:10]

    def add(
        self,
        content: str,
        *,
        category: str = "fact",
        status: str = "approved",
        tags: Optional[Sequence[str]] = None,
        source_conv_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        text = content.strip()
        if not text:
            raise StoreError("Memory content cannot be empty.")

        cat = category.strip().lower() or "fact"
        if cat not in VALID_MEMORY_CATEGORIES:
            raise StoreError(
                f"Invalid memory category {category!r}. Valid: {', '.join(sorted(VALID_MEMORY_CATEGORIES))}"
            )
        st = status.strip().lower()
        if st not in VALID_MEMORY_STATUSES:
            raise StoreError(
                f"Invalid memory status {status!r}. Valid: {', '.join(sorted(VALID_MEMORY_STATUSES))}"
            )

        mid = f"mem-{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        clean_tags = self._clean_tags(tags)
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO memories (id, content, category, status, source_conv_id, tags_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mid,
                    text,
                    cat,
                    st,
                    source_conv_id,
                    json.dumps(clean_tags, ensure_ascii=False),
                    now,
                    now,
                ),
            )
        return self.get(mid)

    def propose(
        self,
        content: str,
        *,
        category: str = "fact",
        tags: Optional[Sequence[str]] = None,
        source_conv_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Add a proposed memory awaiting user approval."""
        return self.add(
            content,
            category=category,
            status="proposed",
            tags=tags,
            source_conv_id=source_conv_id,
        )

    def get(self, memory_id: str) -> Dict[str, Any]:
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM memories WHERE id = ?",
                (memory_id.strip(),),
            ).fetchone()
        if row is None:
            raise StoreError(f"Memory {memory_id!r} not found.")
        return self._row_to_dict(row)

    def update(
        self,
        memory_id: str,
        *,
        content: Optional[str] = None,
        category: Optional[str] = None,
        status: Optional[str] = None,
        tags: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]:
        existing = self.get(memory_id)
        new_content = existing["content"] if content is None else content.strip()
        if not new_content:
            raise StoreError("Memory content cannot be empty.")

        new_cat = existing["category"] if category is None else category.strip().lower()
        if new_cat not in VALID_MEMORY_CATEGORIES:
            raise StoreError(f"Invalid memory category {category!r}.")

        new_status = existing["status"] if status is None else status.strip().lower()
        if new_status not in VALID_MEMORY_STATUSES:
            raise StoreError(f"Invalid memory status {status!r}.")

        new_tags = existing["tags"] if tags is None else self._clean_tags(tags)
        now = utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                UPDATE memories
                SET content = ?, category = ?, status = ?, tags_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    new_content,
                    new_cat,
                    new_status,
                    json.dumps(new_tags, ensure_ascii=False),
                    now,
                    existing["id"],
                ),
            )
        return self.get(existing["id"])

    def approve(self, memory_id: str) -> Dict[str, Any]:
        return self.update(memory_id, status="approved")

    def reject(self, memory_id: str) -> Dict[str, Any]:
        return self.update(memory_id, status="archived")

    def delete(self, memory_id: str) -> bool:
        with self.db.transaction() as conn:
            cur = conn.execute("DELETE FROM memories WHERE id = ?", (memory_id.strip(),))
            return cur.rowcount > 0

    def list_memories(
        self,
        *,
        status: Optional[str] = "approved",
        category: Optional[str] = None,
        query: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if status and status != "all":
            if status not in VALID_MEMORY_STATUSES:
                raise StoreError(f"Invalid status filter {status!r}.")
            clauses.append("status = ?")
            params.append(status)
        if category:
            clauses.append("category = ?")
            params.append(category.strip().lower())
        if query and query.strip():
            like = f"%{query.strip()}%"
            clauses.append("(content LIKE ? OR tags_json LIKE ?)")
            params.extend([like, like])

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM memories {where} ORDER BY updated_at DESC LIMIT ?"
        params.append(max(1, int(limit)))

        with self.db.transaction() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def relevant_for_prompt(self, query: str, limit: int = 6) -> List[Dict[str, Any]]:
        """Return approved memories ranked by keyword overlap with the prompt plus recency."""
        approved = self.list_memories(status="approved", limit=100)
        if not approved or limit <= 0:
            return []

        q_words = set(WORD_RE.findall(query.lower()))
        scored = []
        for idx, mem in enumerate(approved):
            haystack = f"{mem['content']} {mem['category']} {' '.join(mem['tags'])}".lower()
            m_words = set(WORD_RE.findall(haystack))
            overlap = len(q_words & m_words)
            # Prefer keyword matches first, then most recently updated.
            scored.append((overlap, -idx, mem))

        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [item[2] for item in scored[:limit]]
