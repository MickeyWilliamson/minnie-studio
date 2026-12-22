"""Automated tests for Phase 2: Minnie Local Studio static UI and new API endpoints."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from minnie_router.config import AppConfig, EndpointConfig, ObsidianConfig, ServerConfig
from minnie_router.router import MinnieRouter
from minnie_router.server import create_server
from test_router import _start_mock_lm_studio, _start_mock_ollama


class Phase2WebAppTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp_dir.name)
        self.vault_dir = self.root / "MyVault"
        (self.vault_dir / "Projects").mkdir(parents=True, exist_ok=True)
        (self.vault_dir / "Projects" / "Plan.md").write_text(
            "# Plan\nPersonal note content.\n",
            encoding="utf-8",
        )

        self.pi_server, _, self.pi_url = _start_mock_ollama()
        self.pc_server, _, self.pc_url = _start_mock_lm_studio()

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
                    timeout_seconds=3.5,
                    health_timeout_seconds=3.5,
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
                ),
            },
        )
        self.router = MinnieRouter(self.config)
        self.srv = create_server(self.router, host="127.0.0.1", port=0)
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def tearDown(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()
        self.pi_server.shutdown()
        self.pi_server.server_close()
        self.pc_server.shutdown()
        self.pc_server.server_close()
        self.tmp_dir.cleanup()

    def test_static_web_ui_assets_served_safely(self) -> None:
        with self.opener.open(f"http://127.0.0.1:{self.port}/", timeout=3) as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn("text/html", resp.headers.get("Content-Type", ""))
            html = resp.read().decode("utf-8")
            self.assertIn("Minnie", html)
            self.assertIn("/static/app.js", html)
            self.assertIn("/static/terrarium.js", html)
            self.assertIn("panel-terrarium", html)
            self.assertIn("btn-wire-flow", html)
            self.assertIn("agent-chips-row", html)
            self.assertIn("btn-mode-build", html)
            self.assertIn("btn-attach-note", html)

        with self.opener.open(f"http://127.0.0.1:{self.port}/static/styles.css", timeout=3) as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn("text/css", resp.headers.get("Content-Type", ""))

        with self.opener.open(f"http://127.0.0.1:{self.port}/static/terrarium.css", timeout=3) as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn("text/css", resp.headers.get("Content-Type", ""))

        with self.opener.open(f"http://127.0.0.1:{self.port}/static/app.js", timeout=3) as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn("javascript", resp.headers.get("Content-Type", ""))

        with self.opener.open(f"http://127.0.0.1:{self.port}/static/terrarium.js", timeout=3) as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn("javascript", resp.headers.get("Content-Type", ""))

        # Path traversal attempts must be blocked with 404
        for bad_path in ("/static/../config.py", "/static/..%5Cconfig.py", "/static/missing.js"):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self.opener.open(f"http://127.0.0.1:{self.port}{bad_path}", timeout=3)
            self.assertEqual(ctx.exception.code, 404)

    def test_obsidian_read_and_conversation_create_routes(self) -> None:
        with self.opener.open(
            f"http://127.0.0.1:{self.port}/obsidian/read?path=Projects/Plan.md",
            timeout=3,
        ) as resp:
            self.assertEqual(resp.status, 200)
            note = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(note["path"], "Projects/Plan.md")
            self.assertFalse(note["writable"])
            self.assertIn("Personal note content", note["content"])

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.opener.open(
                f"http://127.0.0.1:{self.port}/obsidian/read?path=../outside.md",
                timeout=3,
            )
        self.assertEqual(ctx.exception.code, 400)

        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/conversations",
            data=json.dumps({"title": "Studio Chat"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.opener.open(req, timeout=3) as resp:
            self.assertEqual(resp.status, 201)
            created = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(created["title"], "Studio Chat")


if __name__ == "__main__":
    unittest.main()
