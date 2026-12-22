"""Automated tests for Phase 1 multi-agent adapters (Gemini Light Chat, Agy CLI, Codex CLI), Roster, and Activity."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Tuple
from unittest.mock import patch

from minnie_router.config import (
    AppConfig,
    ConfigError,
    EndpointConfig,
    ObsidianConfig,
    ServerConfig,
    ensure_gemini_url,
)
from minnie_router.router import MinnieRouter
from minnie_router.server import create_server
from test_router import _start_mock_ollama


def _start_mock_gemini() -> Tuple[ThreadingHTTPServer, Dict[str, Any], str]:
    state: Dict[str, Any] = {"requests": [], "headers": []}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send(self, code: int, payload: Dict[str, Any]) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            api_key = self.headers.get("x-goog-api-key")
            state["headers"].append({"path": self.path, "api_key": api_key})
            if api_key != "test-gemini-secret":
                self._send(401, {"error": "unauthorized"})
                return
            if self.path == "/v1beta/models":
                self._send(
                    200,
                    {
                        "models": [
                            {"name": "models/gemini-2.5-flash"},
                            {"name": "models/gemini-2.5-flash-lite"},
                        ]
                    },
                )
                return
            self._send(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            api_key = self.headers.get("x-goog-api-key")
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            state["requests"].append({"path": self.path, "api_key": api_key, "body": body})
            if api_key != "test-gemini-secret":
                self._send(401, {"error": "unauthorized"})
                return
            user_text = body["contents"][-1]["parts"][0]["text"]
            self._send(
                200,
                {
                    "candidates": [
                        {
                            "content": {
                                "role": "model",
                                "parts": [{"text": f"GEMINI_REPLY({user_text})"}],
                            }
                        }
                    ],
                    "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": 8},
                },
            )

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    return server, state, f"http://127.0.0.1:{port}/v1beta"


class Phase3AgentAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp_dir.name)
        self.vault_dir = self.root / "Vault"
        (self.vault_dir / "Notes").mkdir(parents=True, exist_ok=True)
        (self.vault_dir / "Notes" / "Brief.md").write_text(
            "# Studio Brief\nMake the Terrarium feel warm and tactile.\n",
            encoding="utf-8",
        )

        self.pi_server, self.pi_state, self.pi_url = _start_mock_ollama()
        self.gem_server, self.gem_state, self.gem_url = _start_mock_gemini()
        self.old_gem_env = os.environ.get("MINNIE_TEST_GEMINI_KEY")
        os.environ["MINNIE_TEST_GEMINI_KEY"] = "test-gemini-secret"

        self.config = AppConfig(
            base_dir=self.root,
            data_dir=self.root / "data" / "conversations",
            db_path=self.root / "data" / "minnie.db",
            default_target="pi",
            history_limit=10,
            server=ServerConfig(host="127.0.0.1", port=0),
            obsidian=ObsidianConfig(vault_path=self.vault_dir, minnie_subdir="Minnie"),
            endpoints={
                "pi": EndpointConfig(
                    name="pi",
                    label="Raspberry Pi (Ollama)",
                    provider="ollama",
                    base_url=self.pi_url,
                    model="qwen2.5:1.5b",
                    optional=False,
                    timeout_seconds=5.0,
                    health_timeout_seconds=3.0,
                ),
                "gemini": EndpointConfig(
                    name="gemini",
                    label="Gemini Light Chat",
                    provider="gemini_api",
                    base_url=self.gem_url,
                    api_key_env="MINNIE_TEST_GEMINI_KEY",
                    model="gemini-2.5-flash",
                    think_model="gemini-2.5-flash",
                    optional=True,
                    supports_build=False,
                    timeout_seconds=5.0,
                    health_timeout_seconds=3.0,
                ),
                "agy": EndpointConfig(
                    name="agy",
                    label="Antigravity CLI",
                    provider="agy_cli",
                    base_url="cli://agy_cli",
                    cli_command="agy",
                    model="Gemini Hydrogen",
                    think_model="Gemini Hydrogen",
                    build_model="Gemini Neon",
                    optional=True,
                    supports_build=True,
                    timeout_seconds=10.0,
                    health_timeout_seconds=3.0,
                ),
                "codex": EndpointConfig(
                    name="codex",
                    label="OpenAI Codex CLI",
                    provider="codex_cli",
                    base_url="cli://codex_cli",
                    cli_command="codex",
                    model="auto",
                    think_model="codex-mini",
                    build_model="gpt-5-codex",
                    optional=True,
                    supports_build=True,
                    timeout_seconds=10.0,
                    health_timeout_seconds=3.0,
                ),
            },
        )
        self.router = MinnieRouter(self.config)

    def tearDown(self) -> None:
        if self.old_gem_env is None:
            os.environ.pop("MINNIE_TEST_GEMINI_KEY", None)
        else:
            os.environ["MINNIE_TEST_GEMINI_KEY"] = self.old_gem_env
        self.pi_server.shutdown()
        self.pi_server.server_close()
        self.gem_server.shutdown()
        self.gem_server.server_close()
        self.tmp_dir.cleanup()

    def test_gemini_url_whitelist(self) -> None:
        self.assertEqual(
            ensure_gemini_url("https://generativelanguage.googleapis.com/v1beta/"),
            "https://generativelanguage.googleapis.com/v1beta",
        )
        self.assertEqual(
            ensure_gemini_url("http://127.0.0.1:9999/v1beta/"),
            "http://127.0.0.1:9999/v1beta",
        )
        with self.assertRaises(ConfigError):
            ensure_gemini_url("http://generativelanguage.googleapis.com/v1beta")
        with self.assertRaises(ConfigError):
            ensure_gemini_url("https://example.com/v1beta")

    def test_gemini_light_chat_header_auth_and_obsidian_attachment(self) -> None:
        h = self.router.health(target="gemini")
        self.assertTrue(h["ready"])
        self.assertIn("gemini-2.5-flash", h["endpoints"]["gemini"]["available_models"])

        res = self.router.send(
            "gemini",
            "Summarize my brief",
            obsidian_note="Notes/Brief.md",
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["reply_message"]["content"], "GEMINI_REPLY(Summarize my brief)")
        self.assertEqual(res["attached_note"], "Notes/Brief.md")
        # Verify API key went via header (not URL) and Obsidian note entered systemInstruction
        last_req = self.gem_state["requests"][-1]
        self.assertNotIn("test-gemini-secret", last_req["path"])
        self.assertEqual(last_req["api_key"], "test-gemini-secret")
        sys_txt = last_req["body"]["systemInstruction"]["parts"][0]["text"]
        self.assertIn("Make the Terrarium feel warm and tactile.", sys_txt)

        # Build mode must be rejected on Gemini Light Chat
        with self.assertRaises(ValueError):
            self.router.send("gemini", "Edit files", mode="build", project="demo")

        # Missing API key fails cleanly without rerouting to Pi
        os.environ.pop("MINNIE_TEST_GEMINI_KEY", None)
        fail = self.router.send("gemini", "Still there?")
        self.assertFalse(fail["ok"])
        self.assertFalse(fail["rerouted"])
        self.assertEqual(fail["error"]["kind"], "missing_api_key")
        self.assertEqual(len(self.pi_state.requests), 0)

    def test_agy_cli_think_mode_and_quota_telemetry(self) -> None:
        calls: List[List[str]] = []

        def fake_run(args: List[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            calls.append(list(args))
            if args[1:] == ["--version"]:
                return subprocess.CompletedProcess(args, 0, stdout="agy 1.8.0\n", stderr="")
            if args[1:] == ["usage", "--json"]:
                return subprocess.CompletedProcess(
                    args,
                    0,
                    stdout=json.dumps({"fiveHour": {"remainingPercent": 82}, "weekly": {"remainingPercent": 91}}),
                    stderr="",
                )
            return subprocess.CompletedProcess(
                args,
                0,
                stdout=json.dumps({"text": "AGY_THINK_OK", "model": "Gemini Hydrogen", "usage": {"tokens": 42}}),
                stderr="",
            )

        with patch("minnie_router.agents.shutil.which", return_value="/usr/local/bin/agy"), patch(
            "minnie_router.agents.subprocess.run", side_effect=fake_run
        ):
            h = self.router.health(target="agy")
            self.assertTrue(h["ready"])
            self.assertEqual(h["endpoints"]["agy"]["quota"]["fiveHour"]["remainingPercent"], 82)

            res = self.router.send("agy", "Brainstorm a color palette", mode="think")
            self.assertTrue(res["ok"])
            self.assertEqual(res["reply_message"]["content"], "AGY_THINK_OK")
            self.assertEqual(res["model"], "Gemini Hydrogen")

        prompt_call = [c for c in calls if "-p" in c][0]
        self.assertIn("--model", prompt_call)
        self.assertIn("Gemini Hydrogen", prompt_call)
        self.assertNotIn("--dangerously-skip-permissions", prompt_call)

    def test_codex_cli_jsonl_parsing_in_think_mode(self) -> None:
        calls: List[List[str]] = []
        jsonl_stdout = "\n".join(
            [
                json.dumps({"type": "thread.started", "thread_id": "t1"}),
                json.dumps(
                    {
                        "type": "item.completed",
                        "item": {"type": "agent_message", "text": "CODEX_THINK_REPLY"},
                    }
                ),
                json.dumps({"type": "turn.completed", "usage": {"input_tokens": 50, "output_tokens": 20}}),
            ]
        )

        def fake_run(args: List[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            calls.append(list(args))
            if args[1:] == ["--version"]:
                return subprocess.CompletedProcess(args, 0, stdout="codex 0.42.0\n", stderr="")
            return subprocess.CompletedProcess(args, 0, stdout=jsonl_stdout, stderr="")

        with patch("minnie_router.agents.shutil.which", return_value="/usr/local/bin/codex"), patch(
            "minnie_router.agents.subprocess.run", side_effect=fake_run
        ):
            h = self.router.health(target="codex")
            self.assertTrue(h["ready"])
            res = self.router.send("codex", "Explain this idea", mode="think")
            self.assertTrue(res["ok"])
            self.assertEqual(res["reply_message"]["content"], "CODEX_THINK_REPLY")

        exec_call = [c for c in calls if "exec" in c][0]
        self.assertIn("--sandbox", exec_call)
        self.assertIn("read-only", exec_call)
        self.assertIn("-m", exec_call)
        self.assertIn("codex-mini", exec_call)

    def test_roster_and_activity_http_endpoints(self) -> None:
        srv = create_server(self.router, host="127.0.0.1", port=0)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(f"http://127.0.0.1:{port}/roster", timeout=3) as resp:
                roster = json.loads(resp.read().decode("utf-8"))
            names = [a["endpoint"] for a in roster["agents"]]
            self.assertEqual(names, ["pi", "gemini", "agy", "codex"])

            req = urllib.request.Request(
                url=f"http://127.0.0.1:{port}/roster/agy",
                data=json.dumps({"role_name": "Studio Director", "creature": "fern-fox"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with opener.open(req, timeout=3) as resp:
                updated = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(updated["role_name"], "Studio Director")
            self.assertEqual(updated["creature"], "fern-fox")

            # Run a real send to Pi and confirm /activity recorded the completed event
            self.router.send("pi", "Ping for activity")
            with opener.open(f"http://127.0.0.1:{port}/activity", timeout=3) as resp:
                act = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(act["active"], {})
            self.assertTrue(any(ev.get("to") == "pi" and ev.get("type") == "complete" for ev in act["recent_events"]))
        finally:
            srv.shutdown()
            srv.server_close()

    def test_usage_summary_all_agents_5h_and_weekly(self) -> None:
        # 1) Send turns to Pi, Gemini, and mocked Codex so SQLite records 5h + 7d usage
        self.assertTrue(self.router.send("pi", "Hello local Pi")["ok"])
        self.assertTrue(self.router.send("gemini", "Hello Gemini")["ok"])

        codex_jsonl = "\n".join(
            [
                json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "CODEX_OK"}}),
                json.dumps({"type": "turn.completed", "usage": {"input_tokens": 50, "output_tokens": 20}}),
            ]
        )

        def fake_codex(args: List[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            if args[1:] == ["--version"]:
                return subprocess.CompletedProcess(args, 0, stdout="codex 0.42\n", stderr="")
            return subprocess.CompletedProcess(args, 0, stdout=codex_jsonl, stderr="")

        real_agy_usage = {
            "status": "SUCCESS",
            "command": {
                "name": "usage",
                "data": {
                    "groups": [
                        {
                            "name": "Gemini Models",
                            "buckets": [
                                {
                                    "id": "gemini-weekly",
                                    "window": "weekly",
                                    "remaining_fraction": 0.3574,
                                    "reset_time": "2026-12-23T04:15:28Z",
                                },
                                {
                                    "id": "gemini-5h",
                                    "window": "5h",
                                    "remaining_fraction": 0.8054,
                                    "reset_time": "2026-12-22T05:46:40Z",
                                },
                            ],
                        }
                    ]
                },
            },
        }

        def fake_agy(args: List[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            if args[1:] == ["--version"]:
                return subprocess.CompletedProcess(args, 0, stdout="agy 1.8.0\n", stderr="")
            if args[1:] == ["usage", "--json"]:
                return subprocess.CompletedProcess(args, 0, stdout=json.dumps(real_agy_usage), stderr="")
            return subprocess.CompletedProcess(args, 0, stdout=json.dumps({"text": "ok"}), stderr="")

        with patch("minnie_router.agents.shutil.which", return_value="/usr/local/bin/cli"), patch.object(
            self.router.clients["codex"], "_run_subprocess", side_effect=fake_codex
        ), patch.object(
            self.router.clients["agy"], "_run_subprocess", side_effect=fake_agy
        ):
            self.assertTrue(self.router.send("codex", "Hello Codex")["ok"])
            h = self.router.health()

        eps = h["endpoints"]
        self.assertEqual(eps["pi"]["usage_summary"]["tier"], "local_free")
        self.assertEqual(eps["pi"]["usage_summary"]["badge_short"], "∞ Free Local")
        self.assertEqual(eps["pi"]["usage_summary"]["local_5h"]["turns"], 1)

        self.assertEqual(eps["gemini"]["usage_summary"]["tier"], "api_tracked")
        self.assertEqual(eps["gemini"]["usage_summary"]["local_5h"]["turns"], 1)
        self.assertEqual(eps["gemini"]["usage_summary"]["local_5h"]["tokens"], 20)

        self.assertEqual(eps["codex"]["usage_summary"]["tier"], "subscription_tracked")
        self.assertEqual(eps["codex"]["usage_summary"]["local_5h"]["turns"], 1)
        self.assertEqual(eps["codex"]["usage_summary"]["local_5h"]["tokens"], 70)

        self.assertEqual(eps["agy"]["usage_summary"]["tier"], "subscription_quota")
        self.assertEqual(eps["agy"]["usage_summary"]["five_hour_pct"], 81)
        self.assertEqual(eps["agy"]["usage_summary"]["weekly_pct"], 36)
        self.assertEqual(eps["agy"]["usage_summary"]["badge_short"], "5h 81% · Wk 36%")

    def test_cli_agents_handle_unicode_smart_quotes_and_utf8_env(self) -> None:
        captured: Dict[str, Any] = {}

        def fake_run(args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
            captured["args"] = args
            captured["env"] = kwargs.get("env", {})
            return subprocess.CompletedProcess(
                args,
                0,
                stdout=json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "SAVED_UTF8"}}),
                stderr="",
            )

        with patch("minnie_router.agents.shutil.which", return_value="/usr/local/bin/codex"), patch(
            "minnie_router.agents.subprocess.run", side_effect=fake_run
        ):
            res = self.router.send("codex", "Save \u201cCalder\u2019s Playground\u201d \u2014 \u2728", mode="think")
        self.assertTrue(res["ok"])
        self.assertEqual(res["reply_message"]["content"], "SAVED_UTF8")
        self.assertEqual(captured["env"].get("LANG"), "C.UTF-8")
        self.assertEqual(captured["env"].get("LC_ALL"), "C.UTF-8")
        self.assertEqual(captured["env"].get("PYTHONUTF8"), "1")


if __name__ == "__main__":
    unittest.main()
