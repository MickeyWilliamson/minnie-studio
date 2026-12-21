"""Command-line interface for the Project Minnie local saved-chat router."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, List, Optional

from .config import ConfigError, load_config
from .obsidian import ObsidianError
from .router import MinnieRouter
from .server import create_server
from .store import StoreError


def _print_json(data: Dict[str, Any]) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def _print_health(result: Dict[str, Any]) -> None:
    for name, info in result["endpoints"].items():
        if info["ok"]:
            status = "OK (RECOVERED)" if info.get("recovered") else "OK"
        elif info.get("optional"):
            status = "OPTIONAL OFFLINE"
        else:
            status = "UNAVAILABLE"
        role_tag = "optional" if info.get("optional") else "required"
        print(f"[{status}] {name} ({info['label']}, {role_tag}) -> {info['base_url']} ({info['latency_ms']} ms)")
        if info["ok"]:
            models = ", ".join(info["available_models"]) if info["available_models"] else "(none reported)"
            print(f"       configured: {info['configured_model']} | resolved: {info['resolved_model']}")
            print(f"       available : {models}")
        else:
            err = info.get("error") or {}
            print(f"       error ({err.get('kind', 'unknown')}): {err.get('message', 'unknown error')}")

    overall = result.get("status", "ok" if result.get("all_ok") else "unavailable")
    if overall == "ok":
        print("Overall: ok (all configured endpoints reachable)")
    elif overall == "degraded":
        degraded = ", ".join(result.get("degraded_endpoints", []))
        print(f"Overall: degraded (required endpoints ready; optional offline: {degraded})")
    else:
        missing = ", ".join(result.get("unavailable_required_endpoints", [])) or "target endpoint"
        print(f"Overall: unavailable ({missing} unreachable)")


def _print_conversation(conv: Dict[str, Any]) -> None:
    print(f"Conversation: {conv['id']}")
    print(f"Title       : {conv.get('title', '')}")
    print(f"Updated     : {conv.get('updated_at', '')}")
    print("-" * 60)
    for msg in conv.get("messages", []):
        ts = msg.get("timestamp", "")
        sender = msg.get("sender", "?")
        target = msg.get("target") or "?"
        role = msg.get("role", "")
        model = f" [{msg['model']}]" if msg.get("model") else ""
        latency = f" ({msg['latency_ms']} ms)" if msg.get("latency_ms") is not None else ""
        relay = f" <relay from {msg['relay_from']}>" if msg.get("relay_from") else ""
        print(f"{ts} | {sender} -> {target} ({role}){model}{latency}{relay}")
        if msg.get("error"):
            err = msg["error"]
            print(f"  ERROR ({err.get('kind')}): {err.get('message')}")
        else:
            print(f"  {msg.get('content', '')}")
        print()


def _cmd_chat(router: MinnieRouter, initial_target: str, conv_id: Optional[str]) -> int:
    target = router.config.get_endpoint(initial_target).name
    conv = router.store.get_or_create(conversation_id=conv_id)
    active_conv_id = conv["id"]

    print(f"Minnie local chat | conversation: {active_conv_id} | active target: {target}")
    print("Commands: /to <pi|pc>, /relay <from> <to> <msg>, /roundtrip <from> <to> <msg>, /remember <fact>, /health, /history, /new, /quit")
    print()

    while True:
        try:
            line = input(f"[{target}] > ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nSaved conversation:", active_conv_id)
            return 0

        if not line:
            continue

        if line in {"/quit", "/exit"}:
            print("Saved conversation:", active_conv_id)
            return 0

        if line in {"/health", "/status"}:
            _print_health(router.health())
            continue

        if line == "/history":
            _print_conversation(router.store.get(active_conv_id))
            continue

        if line == "/new":
            conv = router.store.create()
            active_conv_id = conv["id"]
            print(f"Started new conversation: {active_conv_id}")
            continue

        if line.startswith("/remember "):
            fact = line[len("/remember ") :].strip()
            try:
                mem = router.memory.add(fact, source_conv_id=active_conv_id)
                print(f"Saved memory {mem['id']} [{mem['category']}]: {mem['content']}")
            except StoreError as exc:
                print(f"Error: {exc}")
            continue

        if line.startswith("/to "):
            candidate = line[4:].strip()
            try:
                target = router.config.get_endpoint(candidate).name
                print(f"Active target switched to: {target}")
            except ConfigError as exc:
                print(f"Error: {exc}")
            continue

        if line.startswith("/relay ") or line.startswith("/roundtrip "):
            round_trip = line.startswith("/roundtrip ")
            parts = line.split(None, 3)
            if len(parts) < 4:
                print("Usage: /relay <from> <to> <message>  (or /roundtrip <from> <to> <message>)")
                continue
            _, src, dst, msg = parts
            try:
                res = router.relay(
                    src,
                    dst,
                    msg,
                    conversation_id=active_conv_id,
                    round_trip=round_trip,
                )
            except (ConfigError, ValueError, StoreError) as exc:
                print(f"Error: {exc}")
                continue
            for step in res["steps"]:
                if step["ok"]:
                    reply = step["reply_message"]
                    rec = " | recovered" if step.get("recovered") else ""
                    print(f"\n[{step['to']} | {step['model']} | {step['latency_ms']} ms{rec}]")
                    print(reply["content"])
                else:
                    err = step["error"]
                    print(f"\n[{step['to']} ERROR ({err['kind']})]: {err['message']}")
                    if err.get("hint"):
                        print(f"  {err['hint']}")
            print()
            continue

        result = router.send(target, line, conversation_id=active_conv_id)
        if result["ok"]:
            rec = " | recovered" if result.get("recovered") else ""
            print(f"\n[{result['target']} | {result['model']} | {result['latency_ms']} ms{rec}]")
            print(result["reply_message"]["content"])
            print()
        else:
            err = result["error"]
            print(f"\n[{result['target']} ERROR ({err['kind']})]: {err['message']}")
            if err.get("hint"):
                print(f"  {err['hint']}")
            print()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="minnie",
        description="Project Minnie local saved-chat and model router prototype (loopback-only).",
    )
    parser.add_argument(
        "--config",
        default=None,
        help="Path to config.json (defaults to ./config.json).",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    p_health = sub.add_parser("health", help="Check reachability and models on local endpoints.")
    p_health.add_argument("--target", default=None, help="Check a single endpoint (e.g. pi or pc).")
    p_health.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero if any optional endpoint is offline.",
    )
    p_health.add_argument("--json", action="store_true", help="Output raw JSON.")

    p_send = sub.add_parser("send", help="Send a single message to a target endpoint and save it.")
    p_send.add_argument("--to", required=True, help="Target endpoint name (e.g. pi or pc).")
    p_send.add_argument("--conv", default=None, help="Existing or custom conversation ID.")
    p_send.add_argument("--model", default=None, help="Override model name for this call.")
    p_send.add_argument("--timeout", type=float, default=None, help="Override request timeout (seconds).")
    p_send.add_argument("--json", action="store_true", help="Output raw JSON.")
    p_send.add_argument("message", help="Prompt text to send.")

    p_relay = sub.add_parser("relay", help="Ask one model, then pass its reply to the other model.")
    p_relay.add_argument("--from", dest="source", required=True, help="Starting endpoint (e.g. pi).")
    p_relay.add_argument("--to", dest="target", required=True, help="Receiving endpoint (e.g. pc).")
    p_relay.add_argument("--conv", default=None, help="Existing or custom conversation ID.")
    p_relay.add_argument("--instruction", default=None, help="Optional instruction for the receiving model.")
    p_relay.add_argument(
        "--round-trip",
        action="store_true",
        help="Also send the receiving model's reply back to the starting model.",
    )
    p_relay.add_argument("--timeout", type=float, default=None, help="Override request timeout (seconds).")
    p_relay.add_argument("--json", action="store_true", help="Output raw JSON.")
    p_relay.add_argument("message", help="Initial prompt sent to --from.")

    p_chat = sub.add_parser("chat", help="Start an interactive local saved-chat session.")
    p_chat.add_argument("--to", default=None, help="Initial target endpoint (defaults to config default_target).")
    p_chat.add_argument("--conv", default=None, help="Resume an existing conversation ID.")

    p_convs = sub.add_parser("conversations", help="List locally saved conversations.")
    p_convs.add_argument("--json", action="store_true", help="Output raw JSON.")

    p_show = sub.add_parser("show", help="Display a saved conversation.")
    p_show.add_argument("conversation_id", help="Conversation ID to display.")
    p_show.add_argument("--json", action="store_true", help="Output raw JSON.")

    p_serve = sub.add_parser("serve", help="Run the minimal loopback-only JSON HTTP backend.")
    p_serve.add_argument("--host", default=None, help="Loopback bind host (default from config.json).")
    p_serve.add_argument("--port", type=int, default=None, help="Port (default from config.json).")

    # Memory commands
    p_mem = sub.add_parser("memory", help="Manage long-term approved and proposed memories.")
    mem_sub = p_mem.add_subparsers(dest="memory_action", required=True)

    p_mem_add = mem_sub.add_parser("add", help="Add an approved memory.")
    p_mem_add.add_argument("content", help="Memory text to save.")
    p_mem_add.add_argument("--category", default="fact", help="fact|project|idea|preference|reminder|note")
    p_mem_add.add_argument("--tags", default="", help="Comma-separated tags.")
    p_mem_add.add_argument("--json", action="store_true", help="Output raw JSON.")

    p_mem_prop = mem_sub.add_parser("propose", help="Propose a memory awaiting approval.")
    p_mem_prop.add_argument("content", help="Proposed memory text.")
    p_mem_prop.add_argument("--category", default="fact", help="fact|project|idea|preference|reminder|note")
    p_mem_prop.add_argument("--tags", default="", help="Comma-separated tags.")
    p_mem_prop.add_argument("--json", action="store_true", help="Output raw JSON.")

    p_mem_app = mem_sub.add_parser("approve", help="Approve a proposed memory.")
    p_mem_app.add_argument("memory_id", help="Memory ID.")
    p_mem_app.add_argument("--json", action="store_true", help="Output raw JSON.")

    p_mem_rej = mem_sub.add_parser("reject", help="Archive/reject a proposed memory.")
    p_mem_rej.add_argument("memory_id", help="Memory ID.")
    p_mem_rej.add_argument("--json", action="store_true", help="Output raw JSON.")

    p_mem_del = mem_sub.add_parser("delete", help="Delete a memory permanently.")
    p_mem_del.add_argument("memory_id", help="Memory ID.")

    p_mem_list = mem_sub.add_parser("list", help="List saved memories.")
    p_mem_list.add_argument("--status", default="approved", help="approved|proposed|archived|all")
    p_mem_list.add_argument("--query", default=None, help="Filter substring.")
    p_mem_list.add_argument("--json", action="store_true", help="Output raw JSON.")

    # Task queue commands
    p_task = sub.add_parser("task", help="Manage and run Minnie's local task queue.")
    task_sub = p_task.add_subparsers(dest="task_action", required=True)

    p_task_add = task_sub.add_parser("add", help="Queue a new task.")
    p_task_add.add_argument("--title", required=True, help="Short task title.")
    p_task_add.add_argument("--prompt", required=True, help="Prompt to run for this task.")
    p_task_add.add_argument("--routing", default="auto", help="pi | pc | auto")
    p_task_add.add_argument("--priority", type=int, default=0, help="Higher runs first.")
    p_task_add.add_argument("--note", default=None, help="Optional Minnie/<note>.md output file in Obsidian.")
    p_task_add.add_argument("--json", action="store_true", help="Output raw JSON.")

    p_task_list = task_sub.add_parser("list", help="List tasks.")
    p_task_list.add_argument("--status", default=None, help="Filter by status.")
    p_task_list.add_argument("--json", action="store_true", help="Output raw JSON.")

    p_task_show = task_sub.add_parser("show", help="Show a task and its result.")
    p_task_show.add_argument("task_id", help="Task ID.")
    p_task_show.add_argument("--json", action="store_true", help="Output raw JSON.")

    p_task_cancel = task_sub.add_parser("cancel", help="Cancel a queued task.")
    p_task_cancel.add_argument("task_id", help="Task ID.")
    p_task_cancel.add_argument("--json", action="store_true", help="Output raw JSON.")

    p_task_run = task_sub.add_parser("run-next", help="Run the next eligible queued task.")
    p_task_run.add_argument("--timeout", type=float, default=None, help="Override model timeout.")
    p_task_run.add_argument("--json", action="store_true", help="Output raw JSON.")

    # Obsidian vault commands
    p_obs = sub.add_parser("obsidian", help="Read Obsidian vault notes or write inside Minnie/.")
    obs_sub = p_obs.add_subparsers(dest="obsidian_action", required=True)

    p_obs_st = obs_sub.add_parser("status", help="Show Obsidian vault connection status.")
    p_obs_st.add_argument("--json", action="store_true", help="Output raw JSON.")

    p_obs_search = obs_sub.add_parser("search", help="Search notes across the vault (read-only).")
    p_obs_search.add_argument("query", help="Search text.")
    p_obs_search.add_argument("--json", action="store_true", help="Output raw JSON.")

    p_obs_read = obs_sub.add_parser("read", help="Read a Markdown note from the vault (read-only).")
    p_obs_read.add_argument("path", help="Relative path inside the vault.")
    p_obs_read.add_argument("--json", action="store_true", help="Output raw JSON.")

    p_obs_write = obs_sub.add_parser("write", help="Write a Markdown note inside Minnie/.")
    p_obs_write.add_argument("filename", help="Note filename inside Minnie/ (e.g. daily.md).")
    p_obs_write.add_argument("content", help="Markdown content.")
    p_obs_write.add_argument("--append", action="store_true", help="Append to existing note.")
    p_obs_write.add_argument("--json", action="store_true", help="Output raw JSON.")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config)
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    router = MinnieRouter(config)

    if args.command == "health":
        try:
            res = router.health(target=args.target)
        except ConfigError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
        if args.json:
            _print_json(res)
        else:
            _print_health(res)
        ok_exit = res["all_ok"] if args.strict else res["ready"]
        return 0 if ok_exit else 1

    if args.command == "send":
        try:
            res = router.send(
                args.to,
                args.message,
                conversation_id=args.conv,
                model=args.model,
                timeout=args.timeout,
            )
        except (ConfigError, StoreError, ValueError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
        if args.json:
            _print_json(res)
        elif res["ok"]:
            print(f"Conversation: {res['conversation_id']}")
            rec = " | recovered" if res.get("recovered") else ""
            print(f"[{res['target']} | {res['model']} | {res['latency_ms']} ms{rec}]")
            print(res["reply_message"]["content"])
        else:
            err = res["error"]
            print(f"Conversation: {res['conversation_id']}", file=sys.stderr)
            print(f"[{res['target']} ERROR ({err['kind']})]: {err['message']}", file=sys.stderr)
            if err.get("hint"):
                print(err["hint"], file=sys.stderr)
        return 0 if res["ok"] else 1

    if args.command == "relay":
        try:
            res = router.relay(
                args.source,
                args.target,
                args.message,
                conversation_id=args.conv,
                instruction=args.instruction,
                round_trip=args.round_trip,
                timeout=args.timeout,
            )
        except (ConfigError, StoreError, ValueError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
        if args.json:
            _print_json(res)
        else:
            print(f"Conversation: {res['conversation_id']}")
            for step in res["steps"]:
                print(f"\n--- Hop {step['hop']}: {step['from']} -> {step['to']} ---")
                if step["ok"]:
                    rec = " | recovered" if step.get("recovered") else ""
                    print(f"[{step['to']} | {step['model']} | {step['latency_ms']} ms{rec}]")
                    print(step["reply_message"]["content"])
                else:
                    err = step["error"]
                    print(f"ERROR ({err['kind']}): {err['message']}", file=sys.stderr)
                    if err.get("hint"):
                        print(err["hint"], file=sys.stderr)
        return 0 if res["ok"] else 1

    if args.command == "chat":
        initial_target = args.to or config.default_target
        try:
            return _cmd_chat(router, initial_target, args.conv)
        except (ConfigError, StoreError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2

    if args.command == "conversations":
        items = router.store.list_conversations()
        if args.json:
            _print_json({"conversations": items})
        elif not items:
            print("No saved conversations yet.")
        else:
            for item in items:
                print(
                    f"{item['id']} | {item['message_count']} msgs | "
                    f"{item['updated_at']} | {item['title']}"
                )
        return 0

    if args.command == "show":
        try:
            conv = router.store.get(args.conversation_id)
        except StoreError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
        if args.json:
            _print_json(conv)
        else:
            _print_conversation(conv)
        return 0

    if args.command == "serve":
        try:
            srv = create_server(router, host=args.host, port=args.port)
        except ConfigError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
        host, port = srv.server_address[:2]
        print(f"Minnie Local Studio listening on http://{host}:{port}/ (loopback only)")
        print("Open that URL in your browser. Press Ctrl+C to stop.")
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            print("\nShutting down server.")
        finally:
            srv.server_close()
        return 0

    if args.command == "memory":
        try:
            if args.memory_action in {"add", "propose"}:
                tags = [t.strip() for t in args.tags.split(",") if t.strip()]
                item = (
                    router.memory.add(args.content, category=args.category, tags=tags)
                    if args.memory_action == "add"
                    else router.memory.propose(args.content, category=args.category, tags=tags)
                )
                if args.json:
                    _print_json(item)
                else:
                    print(f"[{item['status']}] {item['id']} ({item['category']}): {item['content']}")
                return 0
            if args.memory_action in {"approve", "reject"}:
                item = (
                    router.memory.approve(args.memory_id)
                    if args.memory_action == "approve"
                    else router.memory.reject(args.memory_id)
                )
                if args.json:
                    _print_json(item)
                else:
                    print(f"[{item['status']}] {item['id']}: {item['content']}")
                return 0
            if args.memory_action == "delete":
                ok = router.memory.delete(args.memory_id)
                print(f"Deleted {args.memory_id}" if ok else f"Memory {args.memory_id!r} not found.")
                return 0 if ok else 1
            if args.memory_action == "list":
                items = router.memory.list_memories(status=args.status, query=args.query)
                if args.json:
                    _print_json({"memories": items})
                elif not items:
                    print("No memories found.")
                else:
                    for m in items:
                        tags_str = f" #{',#'.join(m['tags'])}" if m["tags"] else ""
                        print(f"{m['id']} | {m['status']} | {m['category']} | {m['content']}{tags_str}")
                return 0
        except StoreError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2

    if args.command == "task":
        try:
            if args.task_action == "add":
                t = router.tasks.enqueue(
                    args.title,
                    args.prompt,
                    routing=args.routing,
                    priority=args.priority,
                    write_obsidian_note=args.note,
                )
                if args.json:
                    _print_json(t)
                else:
                    print(f"Queued {t['id']} [{t['routing']}] ({t['status']}): {t['title']}")
                return 0
            if args.task_action == "list":
                items = router.tasks.list_tasks(status=args.status)
                if args.json:
                    _print_json({"tasks": items})
                elif not items:
                    print("No tasks found.")
                else:
                    for t in items:
                        print(
                            f"{t['id']} | {t['status']} | route={t['routing']} | "
                            f"prio={t['priority']} | {t['title']}"
                        )
                return 0
            if args.task_action == "show":
                t = router.tasks.get(args.task_id)
                if args.json:
                    _print_json(t)
                else:
                    print(f"Task   : {t['id']} ({t['status']})")
                    print(f"Title  : {t['title']}")
                    print(f"Routing: {t['routing']} | Used: {t['used_endpoint'] or '-'}")
                    print(f"Prompt : {t['prompt']}")
                    if t["result"]:
                        print(f"\nResult:\n{t['result']}")
                    if t["error"]:
                        print(f"\nError: {t['error']}")
                return 0
            if args.task_action == "cancel":
                t = router.tasks.cancel(args.task_id)
                if args.json:
                    _print_json(t)
                else:
                    print(f"Cancelled {t['id']} ({t['status']})")
                return 0
            if args.task_action == "run-next":
                res = router.run_next_task(timeout=args.timeout)
                if args.json:
                    _print_json(res)
                elif not res["ran"]:
                    print(f"No task ran ({res.get('reason')}).")
                else:
                    t = res["task"]
                    print(f"Task {t['id']} -> {t['status']} (endpoint={t['used_endpoint']})")
                    if t["result"]:
                        print(t["result"])
                return 0
        except StoreError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2

    if args.command == "obsidian":
        try:
            if args.obsidian_action == "status":
                st = router.obsidian.status()
                if args.json:
                    _print_json(st)
                else:
                    print(
                        f"Obsidian enabled={st['enabled']} exists={st['exists']} "
                        f"vault={st['vault_path']} subdir={st['minnie_subdir']} "
                        f"notes={st['note_count']} minnie_notes={st['minnie_note_count']}"
                    )
                return 0
            if args.obsidian_action == "search":
                matches = router.obsidian.search(args.query)
                if args.json:
                    _print_json({"matches": matches})
                elif not matches:
                    print("No matching notes found.")
                else:
                    for m in matches:
                        print(f"{m['path']}: {m['snippet']}")
                return 0
            if args.obsidian_action == "read":
                note = router.obsidian.read_note(args.path)
                if args.json:
                    _print_json(note)
                else:
                    print(note["content"])
                return 0
            if args.obsidian_action == "write":
                res = router.obsidian.write_minnie_note(
                    args.filename,
                    args.content,
                    append=args.append,
                )
                if args.json:
                    _print_json(res)
                else:
                    print(f"Wrote {res['path']} ({res['bytes']} bytes)")
                return 0
        except ObsidianError as exc:
            print(f"Obsidian error: {exc}", file=sys.stderr)
            return 2

    return 2
