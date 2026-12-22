"""SQLite-backed reusable multi-agent Patchbay Flows."""

from __future__ import annotations

import json
import sqlite3
import uuid
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from .db import MinnieDatabase
from .obsidian import ObsidianError
from .store import StoreError, utc_now_iso

if TYPE_CHECKING:
    from .router import MinnieRouter


class FlowStore:
    """Stores and runs reusable multi-step agent pipelines wired on the Node Map."""

    def __init__(self, db: MinnieDatabase) -> None:
        self.db = db

    def _row_to_dict(self, row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"],
            "description": row["description"],
            "steps": json.loads(row["steps_json"]),
            "input_obsidian_note": row["input_obsidian_note"],
            "output_obsidian_note": row["output_obsidian_note"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_flows(self) -> List[Dict[str, Any]]:
        with self.db.transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM flows ORDER BY updated_at DESC"
            ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def get(self, flow_id: str) -> Dict[str, Any]:
        fid = (flow_id or "").strip()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM flows WHERE id = ?", (fid,)).fetchone()
        if row is None:
            raise StoreError(f"Flow {flow_id!r} not found.")
        return self._row_to_dict(row)

    def create(
        self,
        name: str,
        steps: List[Dict[str, Any]],
        *,
        description: str = "",
        input_obsidian_note: Optional[str] = None,
        output_obsidian_note: Optional[str] = None,
    ) -> Dict[str, Any]:
        clean_name = (name or "").strip()[:100]
        if not clean_name:
            raise StoreError("Flow name cannot be empty.")
        if not isinstance(steps, list) or not steps:
            raise StoreError("Flow must contain at least one step.")
        if len(steps) > 8:
            raise StoreError("Flow can contain at most 8 steps.")

        normalized_steps: List[Dict[str, Any]] = []
        for idx, raw in enumerate(steps):
            if not isinstance(raw, dict):
                raise StoreError(f"Flow step {idx + 1} must be an object.")
            ep = str(raw.get("endpoint") or "").strip().lower()
            if not ep:
                raise StoreError(f"Flow step {idx + 1} requires an endpoint.")
            mode = str(raw.get("mode") or "think").strip().lower()
            if mode not in {"think", "build"}:
                raise StoreError(f"Flow step {idx + 1} mode must be 'think' or 'build'.")
            normalized_steps.append(
                {
                    "endpoint": ep,
                    "mode": mode,
                    "instruction": str(raw.get("instruction") or "").strip()[:400],
                }
            )

        fid = f"flow-{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        in_note = input_obsidian_note.strip() if input_obsidian_note and input_obsidian_note.strip() else None
        out_note = output_obsidian_note.strip() if output_obsidian_note and output_obsidian_note.strip() else None

        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO flows (
                    id, name, description, steps_json,
                    input_obsidian_note, output_obsidian_note,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    fid,
                    clean_name,
                    (description or "").strip()[:240],
                    json.dumps(normalized_steps, ensure_ascii=False),
                    in_note,
                    out_note,
                    now,
                    now,
                ),
            )
        return self.get(fid)

    def delete(self, flow_id: str) -> bool:
        fid = (flow_id or "").strip()
        with self.db.transaction() as conn:
            cur = conn.execute("DELETE FROM flows WHERE id = ?", (fid,))
            return cur.rowcount > 0

    def run_flow(
        self,
        flow_id: str,
        prompt: str,
        router: "MinnieRouter",
        *,
        conversation_id: Optional[str] = None,
        project: Optional[str] = None,
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Run every step of a saved Flow sequentially, passing each output to the next agent."""
        flow = self.get(flow_id)
        text = (prompt or "").strip()
        if not text:
            raise ValueError("Flow prompt cannot be empty.")

        cid = conversation_id
        prev_sender = "user"
        current_text = text
        step_results: List[Dict[str, Any]] = []

        for idx, step in enumerate(flow["steps"]):
            ep = step["endpoint"]
            mode = step.get("mode", "think")
            instr = step.get("instruction", "")

            if idx == 0:
                step_prompt = f"{current_text}\n\nInstruction: {instr}" if instr else current_text
                in_note = flow.get("input_obsidian_note")
            else:
                step_prompt = (
                    f"Flow '{flow['name']}' handoff from {prev_sender}:\n\n"
                    f"{current_text}\n\n"
                    + (f"Instruction: {instr}" if instr else "Continue and refine this work concisely.")
                )
                in_note = None

            res = router.send(
                ep,
                step_prompt,
                conversation_id=cid,
                timeout=timeout,
                sender=prev_sender,
                relay_from=None if idx == 0 else prev_sender,
                mode=mode,
                project=project if mode == "build" else None,
                obsidian_note=in_note,
            )
            cid = res.get("conversation_id") or cid
            step_results.append(
                {
                    "hop": idx + 1,
                    "from": prev_sender,
                    "to": ep,
                    "mode": mode,
                    **res,
                }
            )
            if not res["ok"]:
                return {
                    "ok": False,
                    "flow_id": flow["id"],
                    "flow_name": flow["name"],
                    "conversation_id": cid,
                    "steps": step_results,
                    "obsidian_write": None,
                    "error": res["error"],
                }

            current_text = res["reply_message"]["content"]
            prev_sender = ep

        obsidian_write = None
        if flow.get("output_obsidian_note") and router.obsidian.enabled:
            try:
                note_body = (
                    f"# Flow: {flow['name']}\n\n"
                    f"- Completed: `{utc_now_iso()}`\n"
                    f"- Chain: `{' -> '.join(s['endpoint'] for s in flow['steps'])}`\n\n"
                    f"{current_text}"
                )
                obsidian_write = router.obsidian.write_minnie_note(
                    flow["output_obsidian_note"],
                    note_body,
                    append=True,
                )
            except ObsidianError as exc:
                obsidian_write = {"error": str(exc)}

        return {
            "ok": True,
            "flow_id": flow["id"],
            "flow_name": flow["name"],
            "conversation_id": cid,
            "steps": step_results,
            "final_output": current_text,
            "obsidian_write": obsidian_write,
            "error": None,
        }
