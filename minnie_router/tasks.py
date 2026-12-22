"""SQLite-backed task queue with per-task routing (pi, pc, auto)."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from .db import MinnieDatabase
from .obsidian import ObsidianError, ObsidianVault
from .store import SAFE_ID_RE, StoreError, utc_now_iso

if TYPE_CHECKING:
    from .router import MinnieRouter


VALID_TASK_ROUTING = {"pi", "pc", "auto"}
VALID_TASK_STATUSES = {"pending", "waiting_for_pc", "running", "done", "failed", "cancelled"}
VALID_TASK_MODES = {"think", "build"}


class TaskQueue:
    """Durable task queue with explicit per-task routing and serial execution."""

    def __init__(self, db: MinnieDatabase) -> None:
        self.db = db
        self._run_lock = threading.Lock()

    def _row_to_dict(self, row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "title": row["title"],
            "prompt": row["prompt"],
            "routing": row["routing"],
            "status": row["status"],
            "priority": int(row["priority"]),
            "conversation_id": row["conversation_id"],
            "result": row["result"],
            "used_endpoint": row["used_endpoint"],
            "used_model": row["used_model"],
            "error": json.loads(row["error_json"]) if row["error_json"] else None,
            "write_obsidian_note": row["write_obsidian_note"],
            "mode": row["mode"] if "mode" in row.keys() and row["mode"] else "think",
            "project": row["project"] if "project" in row.keys() else None,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "completed_at": row["completed_at"],
        }

    def enqueue(
        self,
        title: str,
        prompt: str,
        *,
        routing: str = "auto",
        priority: int = 0,
        conversation_id: Optional[str] = None,
        write_obsidian_note: Optional[str] = None,
        mode: str = "think",
        project: Optional[str] = None,
    ) -> Dict[str, Any]:
        clean_title = title.strip()
        clean_prompt = prompt.strip()
        if not clean_title:
            raise StoreError("Task title cannot be empty.")
        if not clean_prompt:
            raise StoreError("Task prompt cannot be empty.")

        rt = routing.strip().lower()
        if not rt or (rt not in VALID_TASK_ROUTING and not SAFE_ID_RE.match(rt)):
            raise StoreError(
                f"Invalid task routing {routing!r}. Use 'auto' or a configured endpoint name."
            )
        clean_mode = (mode or "think").strip().lower()
        if clean_mode not in VALID_TASK_MODES:
            raise StoreError(f"Invalid task mode {mode!r}. Expected 'think' or 'build'.")
        clean_project = project.strip() if project and project.strip() else None

        tid = f"task-{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        note_name = write_obsidian_note.strip() if write_obsidian_note and write_obsidian_note.strip() else None

        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO tasks (
                    id, title, prompt, routing, status, priority,
                    conversation_id, write_obsidian_note, mode, project, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tid,
                    clean_title[:120],
                    clean_prompt,
                    rt,
                    int(priority),
                    conversation_id,
                    note_name,
                    clean_mode,
                    clean_project,
                    now,
                    now,
                ),
            )
        return self.get(tid)

    def get(self, task_id: str) -> Dict[str, Any]:
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM tasks WHERE id = ?",
                (task_id.strip(),),
            ).fetchone()
        if row is None:
            raise StoreError(f"Task {task_id!r} not found.")
        return self._row_to_dict(row)

    def list_tasks(
        self,
        *,
        status: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        params: List[Any] = []
        where = ""
        if status and status != "all":
            if status not in VALID_TASK_STATUSES:
                raise StoreError(f"Invalid task status {status!r}.")
            where = "WHERE status = ?"
            params.append(status)
        params.append(max(1, int(limit)))
        with self.db.transaction() as conn:
            rows = conn.execute(
                f"SELECT * FROM tasks {where} ORDER BY priority DESC, created_at ASC LIMIT ?",
                params,
            ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def cancel(self, task_id: str) -> Dict[str, Any]:
        task = self.get(task_id)
        if task["status"] in {"done", "cancelled"}:
            return task
        now = utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE tasks SET status = 'cancelled', updated_at = ? WHERE id = ?",
                (now, task["id"]),
            )
        return self.get(task["id"])

    def _set_status(
        self,
        task_id: str,
        status: str,
        *,
        conversation_id: Optional[str] = None,
        result: Optional[str] = None,
        used_endpoint: Optional[str] = None,
        used_model: Optional[str] = None,
        error: Optional[Dict[str, Any]] = None,
        completed: bool = False,
    ) -> Dict[str, Any]:
        now = utc_now_iso()
        completed_at = now if completed else None
        with self.db.transaction() as conn:
            conn.execute(
                """
                UPDATE tasks
                SET status = ?,
                    conversation_id = COALESCE(?, conversation_id),
                    result = COALESCE(?, result),
                    used_endpoint = COALESCE(?, used_endpoint),
                    used_model = COALESCE(?, used_model),
                    error_json = ?,
                    updated_at = ?,
                    completed_at = COALESCE(?, completed_at)
                WHERE id = ?
                """,
                (
                    status,
                    conversation_id,
                    result,
                    used_endpoint,
                    used_model,
                    json.dumps(error, ensure_ascii=False) if error is not None else None,
                    now,
                    completed_at,
                    task_id,
                ),
            )
        return self.get(task_id)

    def _pick_target_for_task(
        self,
        routing: str,
        router: "MinnieRouter",
        pc_online: Optional[bool],
    ) -> tuple[Optional[str], Optional[bool]]:
        """Resolve which endpoint should run this task, probing PC at most once per run_next."""
        if routing == "auto":
            if "pc" not in router.config.endpoints:
                return router.config.default_target, False
            if pc_online is None:
                pc_online = bool(router.health(target="pc")["ready"])
            return ("pc" if pc_online else "pi"), pc_online

        if routing == "pc":
            if "pc" not in router.config.endpoints:
                return None, False
            if pc_online is None:
                pc_online = bool(router.health(target="pc")["ready"])
            return ("pc" if pc_online else None), pc_online

        if routing in router.config.endpoints:
            return routing, pc_online
        return routing, pc_online

    def run_next(
        self,
        router: "MinnieRouter",
        *,
        vault: Optional[ObsidianVault] = None,
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Run the highest-priority eligible task (serial lock protects Pi Ollama)."""
        with self._run_lock:
            with self.db.transaction() as conn:
                rows = conn.execute(
                    """
                    SELECT * FROM tasks
                    WHERE status IN ('pending', 'waiting_for_pc')
                    ORDER BY priority DESC, created_at ASC
                    """
                ).fetchall()

            if not rows:
                return {"ran": False, "reason": "queue_empty", "task": None}

            pc_online: Optional[bool] = None
            deferred_ids: List[str] = []

            for row in rows:
                task = self._row_to_dict(row)
                target, pc_online = self._pick_target_for_task(task["routing"], router, pc_online)
                if target is None:
                    # Task requires PC and PC is currently offline -> defer cleanly.
                    if task["status"] != "waiting_for_pc":
                        self._set_status(
                            task["id"],
                            "waiting_for_pc",
                            error={
                                "endpoint": "pc",
                                "kind": "unavailable",
                                "message": "Waiting for optional PC endpoint to come online.",
                                "rerouted": False,
                            },
                        )
                    deferred_ids.append(task["id"])
                    continue

                # Found an eligible task to run now.
                self._set_status(task["id"], "running")
                conv_id = task["conversation_id"] or f"task-{task['id']}"
                try:
                    res = router.send(
                        target,
                        task["prompt"],
                        conversation_id=conv_id,
                        timeout=timeout,
                        sender="task_queue",
                        mode=task.get("mode", "think"),
                        project=task.get("project"),
                    )
                except Exception as exc:
                    err = {"endpoint": target, "kind": "invalid_task", "message": str(exc)}
                    updated = self._set_status(
                        task["id"],
                        "failed",
                        conversation_id=conv_id,
                        used_endpoint=target,
                        error=err,
                        completed=True,
                    )
                    return {
                        "ran": True,
                        "ok": False,
                        "deferred": False,
                        "task": updated,
                        "obsidian_write": None,
                    }
                if not res["ok"]:
                    err = res["error"] or {}
                    # If a PC-only task failed because PC dropped mid-call, move back to waiting_for_pc.
                    if task["routing"] == "pc" and err.get("kind") in {"unavailable", "timeout", "no_model"}:
                        updated = self._set_status(
                            task["id"],
                            "waiting_for_pc",
                            conversation_id=res["conversation_id"],
                            used_endpoint=target,
                            error=err,
                        )
                        return {
                            "ran": True,
                            "ok": False,
                            "deferred": True,
                            "task": updated,
                            "obsidian_write": None,
                        }
                    updated = self._set_status(
                        task["id"],
                        "failed",
                        conversation_id=res["conversation_id"],
                        used_endpoint=target,
                        error=err,
                        completed=True,
                    )
                    return {
                        "ran": True,
                        "ok": False,
                        "deferred": False,
                        "task": updated,
                        "obsidian_write": None,
                    }

                reply_text = res["reply_message"]["content"]
                obsidian_write = None
                if task["write_obsidian_note"] and vault is not None and vault.enabled:
                    try:
                        note_body = (
                            f"# {task['title']}\n\n"
                            f"- Task ID: `{task['id']}`\n"
                            f"- Endpoint: `{target}` (`{res['model']}`)\n"
                            f"- Completed: `{utc_now_iso()}`\n\n"
                            f"{reply_text}"
                        )
                        obsidian_write = vault.write_minnie_note(
                            task["write_obsidian_note"],
                            note_body,
                            append=True,
                        )
                    except ObsidianError as exc:
                        obsidian_write = {"error": str(exc)}

                updated = self._set_status(
                    task["id"],
                    "done",
                    conversation_id=res["conversation_id"],
                    result=reply_text,
                    used_endpoint=target,
                    used_model=res["model"],
                    error=None,
                    completed=True,
                )
                return {
                    "ran": True,
                    "ok": True,
                    "deferred": False,
                    "task": updated,
                    "obsidian_write": obsidian_write,
                }

            return {
                "ran": False,
                "reason": "all_waiting_for_pc",
                "deferred_task_ids": deferred_ids,
                "task": None,
            }
