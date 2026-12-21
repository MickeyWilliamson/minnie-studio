"""Minimal loopback-only JSON HTTP backend for Project Minnie."""

from __future__ import annotations

import json
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from .config import ConfigError, ensure_loopback_host
from .obsidian import ObsidianError
from .router import MinnieRouter
from .store import StoreError


WEB_DIR = (Path(__file__).resolve().parent / "web").resolve()
ALLOWED_STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json; charset=utf-8",
}


def _http_status_for_error(error: Optional[Dict[str, Any]]) -> int:
    if not error:
        return 500
    kind = error.get("kind")
    if kind == "timeout":
        return 504
    if kind in {"unavailable", "http_error", "invalid_response", "no_model"}:
        return 502
    return 500


def create_server(
    router: MinnieRouter,
    host: Optional[str] = None,
    port: Optional[int] = None,
) -> ThreadingHTTPServer:
    """Create a ThreadingHTTPServer bound strictly to a loopback address."""
    bind_host = ensure_loopback_host(host or router.config.server.host)
    bind_port = router.config.server.port if port is None else int(port)

    class MinnieHandler(BaseHTTPRequestHandler):
        def _send_json(self, status: int, payload: Dict[str, Any]) -> None:
            body = (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_static(self, rel_name: str) -> None:
            clean = rel_name.lstrip("/")
            if not clean or ".." in clean or "\\" in clean or "/" in clean:
                self._send_json(404, {"error": "Static asset not found"})
                return
            candidate = (WEB_DIR / clean).resolve()
            try:
                candidate.relative_to(WEB_DIR)
            except ValueError:
                self._send_json(404, {"error": "Static asset not found"})
                return
            content_type = ALLOWED_STATIC_TYPES.get(candidate.suffix.lower())
            if not content_type or not candidate.is_file():
                self._send_json(404, {"error": "Static asset not found"})
                return
            data = candidate.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)

        def _read_json_body(self) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return None, "Invalid Content-Length header."
            if length <= 0:
                return {}, None
            if length > 1_048_576:
                return None, "Request body exceeds 1 MiB limit."
            raw = self.rfile.read(length)
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError as exc:
                return None, f"Invalid JSON body: {exc}"
            if not isinstance(parsed, dict):
                return None, "JSON body must be an object."
            return parsed, None

        def log_message(self, format: str, *args: Any) -> None:
            # Keep server output concise and readable.
            return

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            query = parse_qs(parsed.query)

            if path == "/" or path == "/index.html":
                self._send_static("index.html")
                return

            if path.startswith("/static/"):
                self._send_static(path[len("/static/") :])
                return

            if path == "/health":
                target = query.get("target", [None])[0]
                strict = query.get("strict", ["0"])[0].lower() in {"1", "true", "yes"}
                try:
                    result = router.health(target=target)
                except ConfigError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                ok_http = result["all_ok"] if strict else result["ready"]
                status = 200 if ok_http else 503
                self._send_json(status, result)
                return

            if path == "/conversations":
                items = router.store.list_conversations()
                self._send_json(200, {"conversations": items})
                return

            if path.startswith("/conversations/"):
                conv_id = path[len("/conversations/") :]
                try:
                    conv = router.store.get(conv_id)
                except StoreError as exc:
                    self._send_json(404, {"error": str(exc)})
                    return
                self._send_json(200, conv)
                return

            if path == "/memories":
                status_filter = query.get("status", ["approved"])[0]
                category_filter = query.get("category", [None])[0]
                q_filter = query.get("q", [None])[0]
                try:
                    items = router.memory.list_memories(
                        status=status_filter,
                        category=category_filter,
                        query=q_filter,
                    )
                except StoreError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                self._send_json(200, {"memories": items})
                return

            if path == "/tasks":
                status_filter = query.get("status", [None])[0]
                try:
                    items = router.tasks.list_tasks(status=status_filter)
                except StoreError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                self._send_json(200, {"tasks": items})
                return

            if path.startswith("/tasks/"):
                task_id = path[len("/tasks/") :]
                try:
                    task = router.tasks.get(task_id)
                except StoreError as exc:
                    self._send_json(404, {"error": str(exc)})
                    return
                self._send_json(200, task)
                return

            if path == "/obsidian/status":
                self._send_json(200, router.obsidian.status())
                return

            if path == "/obsidian/notes":
                minnie_only = query.get("minnie_only", ["0"])[0].lower() in {"1", "true", "yes"}
                try:
                    notes = (
                        router.obsidian.list_minnie_notes()
                        if minnie_only
                        else router.obsidian.list_notes()
                    )
                except ObsidianError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                self._send_json(200, {"notes": notes})
                return

            if path == "/obsidian/search":
                q = query.get("q", [""])[0]
                try:
                    matches = router.obsidian.search(q)
                except ObsidianError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                self._send_json(200, {"matches": matches})
                return

            if path == "/obsidian/read":
                rel_path = query.get("path", [""])[0]
                try:
                    note = router.obsidian.read_note(rel_path)
                except ObsidianError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                self._send_json(200, note)
                return

            self._send_json(
                404,
                {
                    "error": "Not found",
                    "routes": [
                        "GET /health",
                        "GET /conversations",
                        "GET /conversations/<id>",
                        "POST /send",
                        "POST /relay",
                        "GET /memories",
                        "POST /memories",
                        "POST /memories/<id>/approve",
                        "POST /memories/<id>/reject",
                        "DELETE /memories/<id>",
                        "GET /tasks",
                        "POST /tasks",
                        "POST /tasks/run-next",
                        "POST /tasks/<id>/cancel",
                        "GET /obsidian/status",
                        "GET /obsidian/notes",
                        "GET /obsidian/search?q=...",
                        "POST /obsidian/notes",
                    ],
                },
            )

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"

            body, err = self._read_json_body()
            if err is not None or body is None:
                self._send_json(400, {"error": err or "Invalid request body"})
                return

            if path == "/conversations":
                title = body.get("title")
                try:
                    conv = router.store.create(title=str(title) if title else None)
                except StoreError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                self._send_json(201, conv)
                return

            if path == "/send":
                target = str(body.get("to") or router.config.default_target)
                message = str(body.get("message") or "")
                conv_id = body.get("conversation_id")
                model = body.get("model")
                timeout = body.get("timeout")
                try:
                    result = router.send(
                        target,
                        message,
                        conversation_id=str(conv_id) if conv_id else None,
                        model=str(model) if model else None,
                        timeout=float(timeout) if timeout is not None else None,
                    )
                except (ConfigError, StoreError, ValueError) as exc:
                    self._send_json(400, {"error": str(exc)})
                    return

                status = 200 if result["ok"] else _http_status_for_error(result["error"])
                self._send_json(status, result)
                return

            if path == "/relay":
                source = str(body.get("from") or "")
                target = str(body.get("to") or "")
                message = str(body.get("message") or "")
                conv_id = body.get("conversation_id")
                instruction = body.get("instruction")
                round_trip = bool(body.get("round_trip", False))
                source_model = body.get("source_model")
                target_model = body.get("target_model")
                timeout = body.get("timeout")
                try:
                    result = router.relay(
                        source,
                        target,
                        message,
                        conversation_id=str(conv_id) if conv_id else None,
                        instruction=str(instruction) if instruction else None,
                        round_trip=round_trip,
                        source_model=str(source_model) if source_model else None,
                        target_model=str(target_model) if target_model else None,
                        timeout=float(timeout) if timeout is not None else None,
                    )
                except (ConfigError, StoreError, ValueError) as exc:
                    self._send_json(400, {"error": str(exc)})
                    return

                status = 200 if result["ok"] else _http_status_for_error(result["error"])
                self._send_json(status, result)
                return

            if path == "/memories":
                try:
                    item = router.memory.add(
                        str(body.get("content") or ""),
                        category=str(body.get("category") or "fact"),
                        status=str(body.get("status") or "approved"),
                        tags=body.get("tags") if isinstance(body.get("tags"), list) else None,
                        source_conv_id=str(body["source_conv_id"])
                        if body.get("source_conv_id")
                        else None,
                    )
                except StoreError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                self._send_json(201, item)
                return

            if path.startswith("/memories/") and path.endswith("/approve"):
                mem_id = path[len("/memories/") : -len("/approve")]
                try:
                    item = router.memory.approve(mem_id)
                except StoreError as exc:
                    self._send_json(404, {"error": str(exc)})
                    return
                self._send_json(200, item)
                return

            if path.startswith("/memories/") and path.endswith("/reject"):
                mem_id = path[len("/memories/") : -len("/reject")]
                try:
                    item = router.memory.reject(mem_id)
                except StoreError as exc:
                    self._send_json(404, {"error": str(exc)})
                    return
                self._send_json(200, item)
                return

            if path == "/tasks":
                try:
                    task = router.tasks.enqueue(
                        str(body.get("title") or ""),
                        str(body.get("prompt") or ""),
                        routing=str(body.get("routing") or "auto"),
                        priority=int(body.get("priority", 0)),
                        conversation_id=str(body["conversation_id"])
                        if body.get("conversation_id")
                        else None,
                        write_obsidian_note=str(body["write_obsidian_note"])
                        if body.get("write_obsidian_note")
                        else None,
                    )
                except (StoreError, ValueError) as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                self._send_json(201, task)
                return

            if path == "/tasks/run-next":
                timeout = body.get("timeout")
                result = router.run_next_task(
                    timeout=float(timeout) if timeout is not None else None
                )
                self._send_json(200, result)
                return

            if path.startswith("/tasks/") and path.endswith("/cancel"):
                task_id = path[len("/tasks/") : -len("/cancel")]
                try:
                    task = router.tasks.cancel(task_id)
                except StoreError as exc:
                    self._send_json(404, {"error": str(exc)})
                    return
                self._send_json(200, task)
                return

            if path == "/obsidian/notes":
                try:
                    res = router.obsidian.write_minnie_note(
                        str(body.get("filename") or ""),
                        str(body.get("content") or ""),
                        append=bool(body.get("append", False)),
                    )
                except ObsidianError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                self._send_json(201, res)
                return

            self._send_json(404, {"error": "Not found"})

        def do_DELETE(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            if path.startswith("/memories/"):
                mem_id = path[len("/memories/") :]
                deleted = router.memory.delete(mem_id)
                if not deleted:
                    self._send_json(404, {"error": f"Memory {mem_id!r} not found."})
                    return
                self._send_json(200, {"deleted": True, "id": mem_id})
                return
            self._send_json(404, {"error": "Not found"})

    return ThreadingHTTPServer((bind_host, bind_port), MinnieHandler)
