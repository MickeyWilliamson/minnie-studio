"""Automated tests for the Project Minnie local saved-chat and router prototype."""

from __future__ import annotations

import json
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Tuple

from minnie_router.config import (
    AppConfig,
    ConfigError,
    EndpointConfig,
    ServerConfig,
    ensure_endpoint_url,
    ensure_loopback_host,
    ensure_loopback_url,
    load_config,
)
from minnie_router.router import MinnieRouter
from minnie_router.server import create_server


def _unused_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class _MockState:
    def __init__(self) -> None:
        self.delay_seconds: float = 0.0
        self.fail_status: int = 0
        self.models: list[str] = ["other-model", "qwen/qwen3-4b"]
        self.requests: list[Dict[str, Any]] = []


def _start_mock_ollama() -> Tuple[ThreadingHTTPServer, _MockState, str]:
    state = _MockState()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send(self, code: int, payload: Dict[str, Any]) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            try:
                self.wfile.write(raw)
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                pass

        def do_GET(self) -> None:  # noqa: N802
            if state.delay_seconds > 0:
                time.sleep(state.delay_seconds)
            if state.fail_status:
                self._send(state.fail_status, {"error": "mock failure"})
                return
            if self.path == "/api/tags":
                self._send(200, {"models": [{"name": "qwen2.5:1.5b"}]})
                return
            self._send(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            if state.delay_seconds > 0:
                time.sleep(state.delay_seconds)
            if state.fail_status:
                self._send(state.fail_status, {"error": "mock ollama error"})
                return
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            state.requests.append(body)
            last_msg = body["messages"][-1]["content"]
            self._send(
                200,
                {
                    "model": body["model"],
                    "message": {
                        "role": "assistant",
                        "content": f"PI_REPLY({last_msg})",
                    },
                    "done": True,
                },
            )

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    return server, state, f"http://127.0.0.1:{port}"


def _start_mock_lm_studio(
    port: int = 0,
    state: _MockState | None = None,
) -> Tuple[ThreadingHTTPServer, _MockState, str]:
    state = state or _MockState()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send(self, code: int, payload: Dict[str, Any]) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            try:
                self.wfile.write(raw)
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                pass

        def do_GET(self) -> None:  # noqa: N802
            if state.delay_seconds > 0:
                time.sleep(state.delay_seconds)
            if state.fail_status:
                self._send(state.fail_status, {"error": "mock failure"})
                return
            if self.path == "/v1/models":
                self._send(
                    200,
                    {"data": [{"id": mid} for mid in state.models]},
                )
                return
            self._send(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            if state.delay_seconds > 0:
                time.sleep(state.delay_seconds)
            if state.fail_status:
                self._send(state.fail_status, {"error": "mock lm studio error"})
                return
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            state.requests.append(body)
            last_msg = body["messages"][-1]["content"]
            self._send(
                200,
                {
                    "model": body["model"],
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": f"PC_REPLY({last_msg})",
                            },
                        }
                    ],
                    "usage": {"total_tokens": 25},
                },
            )

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    bound_port = server.server_address[1]
    return server, state, f"http://127.0.0.1:{bound_port}/v1"


class MinnieRouterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.pi_server, self.pi_state, self.pi_url = _start_mock_ollama()
        self.pc_server, self.pc_state, self.pc_url = _start_mock_lm_studio()

        self.config = AppConfig(
            base_dir=Path(self.tmp_dir.name),
            data_dir=Path(self.tmp_dir.name) / "conversations",
            default_target="pc",
            history_limit=10,
            server=ServerConfig(host="127.0.0.1", port=0),
            endpoints={
                "pi": EndpointConfig(
                    name="pi",
                    label="Raspberry Pi (Ollama)",
                    provider="ollama",
                    base_url=self.pi_url,
                    model="qwen2.5:1.5b",
                    optional=False,
                    timeout_seconds=3.5,
                    health_timeout_seconds=3.5,
                    system_prompt="You are Pi.",
                ),
                "pc": EndpointConfig(
                    name="pc",
                    label="Windows PC (LM Studio)",
                    provider="openai_compat",
                    base_url=self.pc_url,
                    model="auto",
                    optional=True,
                    preferred_model_hint="qwen3",
                    timeout_seconds=3.5,
                    health_timeout_seconds=3.5,
                    system_prompt="You are PC.",
                ),
            },
        )
        self.router = MinnieRouter(self.config)

    def tearDown(self) -> None:
        self.pi_server.shutdown()
        self.pi_server.server_close()
        self.pc_server.shutdown()
        self.pc_server.server_close()
        self.tmp_dir.cleanup()

    def test_loopback_policy_enforced(self) -> None:
        self.assertEqual(ensure_loopback_url("http://127.0.0.1:11435/"), "http://127.0.0.1:11435")
        self.assertEqual(ensure_loopback_host("localhost"), "localhost")
        with self.assertRaises(ConfigError):
            ensure_loopback_url("http://192.168.1.50:11434")
        with self.assertRaises(ConfigError):
            ensure_loopback_host("0.0.0.0")

        # Tailscale HTTPS (*.ts.net) requires explicit opt-in and strict https://
        ts_url = "https://my-pc.tail1234.ts.net/v1/"
        with self.assertRaises(ConfigError):
            ensure_endpoint_url(ts_url, allow_tailscale_https=False)
        self.assertEqual(
            ensure_endpoint_url(ts_url, allow_tailscale_https=True),
            "https://my-pc.tail1234.ts.net/v1",
        )
        with self.assertRaises(ConfigError):
            ensure_endpoint_url("http://my-pc.tail1234.ts.net/v1", allow_tailscale_https=True)
        with self.assertRaises(ConfigError):
            ensure_endpoint_url("https://example.com/v1", allow_tailscale_https=True)

    def test_default_config_loads_cleanly(self) -> None:
        cfg = load_config()
        self.assertIn("pi", cfg.endpoints)
        self.assertIn("pc", cfg.endpoints)
        self.assertFalse(cfg.endpoints["pi"].optional)
        self.assertTrue(cfg.endpoints["pc"].optional)
        self.assertEqual(cfg.server.host, "127.0.0.1")

        pi_cfg = load_config(Path(__file__).resolve().parent.parent / "config.pi.example.json")
        self.assertEqual(pi_cfg.default_target, "pi")
        self.assertEqual(pi_cfg.endpoints["pi"].base_url, "http://127.0.0.1:11434")
        self.assertFalse(pi_cfg.endpoints["pi"].optional)
        self.assertTrue(pi_cfg.endpoints["pc"].optional)

    def test_health_verifies_both_endpoints_and_resolves_auto_model(self) -> None:
        health = self.router.health()
        self.assertTrue(health["all_ok"])
        self.assertEqual(health["endpoints"]["pi"]["resolved_model"], "qwen2.5:1.5b")
        self.assertEqual(health["endpoints"]["pc"]["resolved_model"], "qwen/qwen3-4b")

    def test_send_to_both_models_and_persist_conversation(self) -> None:
        r1 = self.router.send("pi", "Hello Pi")
        self.assertTrue(r1["ok"])
        self.assertEqual(r1["reply_message"]["content"], "PI_REPLY(Hello Pi)")

        cid = r1["conversation_id"]
        r2 = self.router.send("pc", "Hello PC", conversation_id=cid)
        self.assertTrue(r2["ok"])
        self.assertEqual(r2["model"], "qwen/qwen3-4b")
        self.assertEqual(r2["reply_message"]["content"], "PC_REPLY(Hello PC)")

        saved = self.router.store.get(cid)
        self.assertEqual(len(saved["messages"]), 4)
        self.assertEqual(saved["messages"][0]["target"], "pi")
        self.assertEqual(saved["messages"][1]["sender"], "pi")
        self.assertEqual(saved["messages"][2]["target"], "pc")
        self.assertEqual(saved["messages"][3]["sender"], "pc")

    def test_relay_and_round_trip(self) -> None:
        res = self.router.relay(
            "pi",
            "pc",
            "Draft a quick greeting",
            instruction="Keep it short.",
            round_trip=True,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["steps"]), 3)
        self.assertEqual(res["steps"][0]["to"], "pi")
        self.assertEqual(res["steps"][1]["to"], "pc")
        self.assertEqual(res["steps"][2]["to"], "pi")

        saved = self.router.store.get(res["conversation_id"])
        # 3 hops * (request + reply) = 6 persisted entries
        self.assertEqual(len(saved["messages"]), 6)
        self.assertEqual(saved["messages"][2]["relay_from"], "pi")
        self.assertEqual(saved["messages"][4]["relay_from"], "pc")

    def test_unavailable_endpoint_handled_gracefully(self) -> None:
        dead_port = _unused_loopback_port()
        dead_cfg = AppConfig(
            base_dir=self.config.base_dir,
            data_dir=self.config.data_dir,
            default_target="pi",
            history_limit=10,
            server=ServerConfig(),
            endpoints={
                "pi": EndpointConfig(
                    name="pi",
                    label="Dead Pi",
                    provider="ollama",
                    base_url=f"http://127.0.0.1:{dead_port}",
                    model="qwen2.5:1.5b",
                    timeout_seconds=3.5,
                    health_timeout_seconds=3.5,
                )
            },
        )
        router = MinnieRouter(dead_cfg)

        health = router.health()
        self.assertFalse(health["all_ok"])
        self.assertEqual(health["endpoints"]["pi"]["error"]["kind"], "unavailable")

        res = router.send("pi", "Are you there?")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["kind"], "unavailable")
        saved = router.store.get(res["conversation_id"])
        self.assertEqual(saved["messages"][-1]["role"], "error")

    def test_timeout_handled_gracefully(self) -> None:
        self.pi_state.delay_seconds = 0.6
        res = self.router.send("pi", "Slow request", timeout=0.15)
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["kind"], "timeout")

    def test_mid_relay_http_error_preserves_first_hop(self) -> None:
        self.pc_state.fail_status = 500
        res = self.router.relay("pi", "pc", "Start on Pi")
        self.assertFalse(res["ok"])
        self.assertEqual(len(res["steps"]), 2)
        self.assertTrue(res["steps"][0]["ok"])
        self.assertFalse(res["steps"][1]["ok"])
        self.assertEqual(res["error"]["kind"], "http_error")
        self.assertEqual(res["error"]["status_code"], 500)

    def test_loopback_http_server_routes(self) -> None:
        srv = create_server(self.router, host="127.0.0.1", port=0)
        port = srv.server_address[1]
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            # GET /health
            with opener.open(f"http://127.0.0.1:{port}/health", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                health_data = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(health_data["all_ok"])

            # POST /relay
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/relay",
                data=json.dumps({"from": "pi", "to": "pc", "message": "Ping"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with opener.open(req, timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                relay_data = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(relay_data["ok"])
                cid = relay_data["conversation_id"]

            # GET /conversations/<id>
            with opener.open(f"http://127.0.0.1:{port}/conversations/{cid}", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                conv = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(len(conv["messages"]), 4)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_optional_pc_loss_and_return_without_rerouting(self) -> None:
        # 1. Both online initially
        h1 = self.router.health()
        self.assertEqual(h1["status"], "ok")
        self.assertTrue(h1["ready"])
        self.assertTrue(h1["all_ok"])

        pc_port = self.pc_server.server_address[1]
        r_init = self.router.send("pc", "Initial PC check")
        self.assertTrue(r_init["ok"])
        cid = r_init["conversation_id"]
        pi_calls_before_outage = len(self.pi_state.requests)

        # 2. Simulate PC disconnect (stop mock LM Studio server)
        self.pc_server.shutdown()
        self.pc_server.server_close()

        h2 = self.router.health()
        self.assertEqual(h2["status"], "degraded")
        self.assertTrue(h2["ready"])
        self.assertFalse(h2["all_ok"])
        self.assertEqual(h2["degraded_endpoints"], ["pc"])
        self.assertEqual(h2["unavailable_required_endpoints"], [])

        # Single-target health check for PC must report not ready
        h_pc = self.router.health(target="pc")
        self.assertFalse(h_pc["ready"])
        self.assertEqual(h_pc["status"], "unavailable")

        # PC send fails clearly and does NOT silently reroute to Pi
        r_pc_down = self.router.send("pc", "PC request during outage", conversation_id=cid)
        self.assertFalse(r_pc_down["ok"])
        self.assertFalse(r_pc_down["rerouted"])
        self.assertFalse(r_pc_down["error"]["rerouted"])
        self.assertIn("NOT rerouted", r_pc_down["error"]["hint"])
        self.assertEqual(len(self.pi_state.requests), pi_calls_before_outage)

        # Pi-only chat remains usable in the same saved conversation
        r_pi_ok = self.router.send("pi", "Pi still works while PC is down", conversation_id=cid)
        self.assertTrue(r_pi_ok["ok"])
        self.assertEqual(r_pi_ok["reply_message"]["content"], "PI_REPLY(Pi still works while PC is down)")

        # 3. Simulate PC return (restart mock LM Studio on the same loopback port)
        self.pc_server, self.pc_state, _ = _start_mock_lm_studio(port=pc_port)

        # Direct send after return recovers immediately without requiring a manual reset
        r_pc_back = self.router.send("pc", "PC back online", conversation_id=cid)
        self.assertTrue(r_pc_back["ok"])
        self.assertTrue(r_pc_back["recovered"])
        self.assertEqual(r_pc_back["reply_message"]["content"], "PC_REPLY(PC back online)")

        h3 = self.router.health()
        self.assertEqual(h3["status"], "ok")
        self.assertTrue(h3["ready"])
        self.assertTrue(h3["all_ok"])

    def test_pc_no_model_loaded_then_recovers(self) -> None:
        self.pc_state.models = []
        h_empty = self.router.health()
        self.assertEqual(h_empty["status"], "degraded")
        self.assertTrue(h_empty["ready"])
        self.assertFalse(h_empty["endpoints"]["pc"]["ok"])
        self.assertEqual(h_empty["endpoints"]["pc"]["error"]["kind"], "no_model")

        self.pc_state.models = ["qwen/qwen3-4b"]
        h_loaded = self.router.health()
        self.assertEqual(h_loaded["status"], "ok")
        self.assertTrue(h_loaded["endpoints"]["pc"]["ok"])
        self.assertTrue(h_loaded["endpoints"]["pc"]["recovered"])

    def test_saved_chat_reload_after_pc_outage_and_restart(self) -> None:
        pc_port = self.pc_server.server_address[1]
        r1 = self.router.send("pi", "Turn 1 on Pi")
        cid = r1["conversation_id"]

        # Drop PC, record failed PC attempt, keep chatting on Pi
        self.pc_server.shutdown()
        self.pc_server.server_close()
        r_err = self.router.send("pc", "Failed PC turn", conversation_id=cid)
        self.assertFalse(r_err["ok"])
        r2 = self.router.send("pi", "Turn 2 on Pi", conversation_id=cid)
        self.assertTrue(r2["ok"])

        # Bring PC back and simulate a full router/store restart (fresh instance)
        self.pc_server, self.pc_state, _ = _start_mock_lm_studio(port=pc_port)
        reloaded_router = MinnieRouter(self.config)

        listed = reloaded_router.store.list_conversations()
        self.assertEqual([c["id"] for c in listed], [cid])
        reloaded_conv = reloaded_router.store.get(cid)
        # 2 Pi turns (4 msgs) + 1 failed PC turn (2 msgs: user + error) = 6 entries
        self.assertEqual(len(reloaded_conv["messages"]), 6)

        # Continue conversation on reloaded router and confirm error entry is excluded from model context
        r3 = reloaded_router.send("pc", "Turn 3 on reloaded PC", conversation_id=cid)
        self.assertTrue(r3["ok"])
        sent_contents = [m["content"] for m in self.pc_state.requests[-1]["messages"]]
        self.assertTrue(any("Turn 1 on Pi" in c for c in sent_contents))
        self.assertTrue(any("Turn 2 on Pi" in c for c in sent_contents))
        self.assertTrue(any("Turn 3 on reloaded PC" in c for c in sent_contents))
        self.assertFalse(any(c == "" for c in sent_contents))

    def test_http_health_degraded_vs_strict_when_pc_offline(self) -> None:
        self.pc_server.shutdown()
        self.pc_server.server_close()

        srv = create_server(self.router, host="127.0.0.1", port=0)
        port = srv.server_address[1]
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            # Default /health returns 200 (ready=True, status=degraded)
            with opener.open(f"http://127.0.0.1:{port}/health", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                data = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(data["status"], "degraded")
                self.assertTrue(data["ready"])

            # /health?strict=1 returns 503 because optional PC is down
            with self.assertRaises(urllib.error.HTTPError) as ctx_strict:
                opener.open(f"http://127.0.0.1:{port}/health?strict=1", timeout=5)
            self.assertEqual(ctx_strict.exception.code, 503)

            # /health?target=pc returns 503 because specifically queried PC is down
            with self.assertRaises(urllib.error.HTTPError) as ctx_pc:
                opener.open(f"http://127.0.0.1:{port}/health?target=pc", timeout=5)
            self.assertEqual(ctx_pc.exception.code, 503)
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
