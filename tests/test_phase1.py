"""Automated tests for Phase 1: SQLite storage, hybrid memory, Obsidian vault, and task queue."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

from minnie_router.config import AppConfig, EndpointConfig, ObsidianConfig, ServerConfig
from minnie_router.obsidian import ObsidianError
from minnie_router.router import MinnieRouter
from minnie_router.server import create_server
from minnie_router.store import ConversationStore
from test_router import _start_mock_lm_studio, _start_mock_ollama


class Phase1BackendTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp_dir.name)
        self.vault_dir = self.root / "MyVault"
        self.vault_dir.mkdir(parents=True, exist_ok=True)
        (self.vault_dir / "Projects").mkdir(parents=True, exist_ok=True)
        (self.vault_dir / "Projects" / "MinnieIdeas.md").write_text(
            "# Minnie Ideas\nBuild a personal assistant with Syncthing notes.\n",
            encoding="utf-8",
        )

        self.pi_server, self.pi_state, self.pi_url = _start_mock_ollama()
        self.pc_server, self.pc_state, self.pc_url = _start_mock_lm_studio()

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

    def test_legacy_json_conversations_imported_into_sqlite(self) -> None:
        legacy_dir = self.root / "legacy_json"
        legacy_store = ConversationStore(legacy_dir)
        conv = legacy_store.create(conversation_id="legacy-conv-1", title="Old Chat")
        legacy_store.append_message(
            conv["id"],
            role="user",
            sender="user",
            target="pi",
            content="Hello from JSON",
        )
        legacy_store.append_message(
            conv["id"],
            role="assistant",
            sender="pi",
            target="user",
            content="Hi from Pi",
            model="qwen2.5:1.5b",
        )

        cfg = AppConfig(
            base_dir=self.root,
            data_dir=legacy_dir,
            db_path=self.root / "data" / "migrated.db",
            default_target="pi",
            history_limit=10,
            server=ServerConfig(),
            endpoints=self.config.endpoints,
        )
        router = MinnieRouter(cfg)
        loaded = router.store.get("legacy-conv-1")
        self.assertEqual(len(loaded["messages"]), 2)
        self.assertEqual(loaded["messages"][0]["content"], "Hello from JSON")
        # Original JSON file must remain intact.
        self.assertTrue((legacy_dir / "legacy-conv-1.json").exists())

    def test_hybrid_memory_only_injects_approved_memories(self) -> None:
        self.router.memory.add("User keeps notes in Obsidian on Pi.", category="fact", tags=["obsidian"])
        proposed = self.router.memory.propose("User likes purple coffee mugs.", category="preference")

        r1 = self.router.send("pi", "Where do I keep my Obsidian notes?")
        self.assertTrue(r1["ok"])
        sys_prompt_1 = self.pi_state.requests[-1]["messages"][0]["content"]
        self.assertIn("User keeps notes in Obsidian on Pi.", sys_prompt_1)
        self.assertNotIn("purple coffee mugs", sys_prompt_1)

        # Approve proposed memory and confirm it is now injected.
        self.router.memory.approve(proposed["id"])
        r2 = self.router.send("pi", "What coffee mugs do I like?")
        self.assertTrue(r2["ok"])
        sys_prompt_2 = self.pi_state.requests[-1]["messages"][0]["content"]
        self.assertIn("purple coffee mugs", sys_prompt_2)

    def test_obsidian_read_whole_vault_write_only_minnie_subdir(self) -> None:
        st = self.router.obsidian.status()
        self.assertTrue(st["enabled"])
        self.assertTrue(st["exists"])
        self.assertEqual(st["note_count"], 1)

        matches = self.router.obsidian.search("Syncthing")
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["path"], "Projects/MinnieIdeas.md")

        note = self.router.obsidian.read_note("Projects/MinnieIdeas.md")
        self.assertFalse(note["writable"])
        self.assertIn("Syncthing", note["content"])

        # Writing inside Minnie/ succeeds and supports append
        w1 = self.router.obsidian.write_minnie_note("daily.md", "# Daily\nItem 1")
        self.assertEqual(w1["path"], "Minnie/daily.md")
        w2 = self.router.obsidian.write_minnie_note("daily.md", "Item 2", append=True)
        self.assertTrue(w2["appended"])
        written = (self.vault_dir / "Minnie" / "daily.md").read_text(encoding="utf-8")
        self.assertIn("Item 1", written)
        self.assertIn("Item 2", written)

        # Path traversal or writing outside Minnie/ is strictly blocked
        with self.assertRaises(ObsidianError):
            self.router.obsidian.write_minnie_note("../Projects/MinnieIdeas.md", "overwrite")
        with self.assertRaises(ObsidianError):
            self.router.obsidian.write_minnie_note("Projects/MinnieIdeas.md", "overwrite")
        with self.assertRaises(ObsidianError):
            self.router.obsidian.read_note("../outside.md")

    def test_task_queue_per_task_routing_and_pc_recovery(self) -> None:
        pc_port = self.pc_server.server_address[1]
        # Shut down PC to test offline behavior
        self.pc_server.shutdown()
        self.pc_server.server_close()

        t_pc = self.router.tasks.enqueue(
            "Heavy PC draft",
            "Draft long outline",
            routing="pc",
            priority=10,
        )
        t_auto = self.router.tasks.enqueue(
            "Auto summary",
            "Summarize day",
            routing="auto",
            priority=5,
            write_obsidian_note="summaries.md",
        )

        # First run_next: t_pc has higher priority, gets deferred to waiting_for_pc,
        # then t_auto runs on Pi and writes to Minnie/summaries.md!
        res1 = self.router.run_next_task()
        self.assertTrue(res1["ran"])
        self.assertTrue(res1["ok"])
        self.assertEqual(res1["task"]["id"], t_auto["id"])
        self.assertEqual(res1["task"]["used_endpoint"], "pi")
        self.assertEqual(res1["obsidian_write"]["path"], "Minnie/summaries.md")
        self.assertEqual(self.router.tasks.get(t_pc["id"])["status"], "waiting_for_pc")

        # Next run_next while PC is still down -> nothing runs, all_waiting_for_pc
        res2 = self.router.run_next_task()
        self.assertFalse(res2["ran"])
        self.assertEqual(res2["reason"], "all_waiting_for_pc")

        # Bring PC back online -> waiting_for_pc task runs on PC!
        self.pc_server, self.pc_state, _ = _start_mock_lm_studio(port=pc_port)
        res3 = self.router.run_next_task()
        self.assertTrue(res3["ran"])
        self.assertTrue(res3["ok"])
        self.assertEqual(res3["task"]["id"], t_pc["id"])
        self.assertEqual(res3["task"]["status"], "done")
        self.assertEqual(res3["task"]["used_endpoint"], "pc")

    def test_http_api_memories_tasks_and_obsidian(self) -> None:
        srv = create_server(self.router, host="127.0.0.1", port=0)
        port = srv.server_address[1]
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            # POST /memories (proposed) -> approve -> list
            req_m = urllib.request.Request(
                f"http://127.0.0.1:{port}/memories",
                data=json.dumps({"content": "Prefer concise answers", "status": "proposed"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with opener.open(req_m, timeout=3) as resp:
                self.assertEqual(resp.status, 201)
                mem = json.loads(resp.read().decode("utf-8"))
                mem_id = mem["id"]

            req_app = urllib.request.Request(
                f"http://127.0.0.1:{port}/memories/{mem_id}/approve",
                data=b"{}",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with opener.open(req_app, timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(json.loads(resp.read().decode("utf-8"))["status"], "approved")

            # POST /tasks -> POST /tasks/run-next
            req_t = urllib.request.Request(
                f"http://127.0.0.1:{port}/tasks",
                data=json.dumps({"title": "Quick note", "prompt": "Say ok", "routing": "pi"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with opener.open(req_t, timeout=3) as resp:
                self.assertEqual(resp.status, 201)

            req_run = urllib.request.Request(
                f"http://127.0.0.1:{port}/tasks/run-next",
                data=b"{}",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with opener.open(req_run, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                run_data = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(run_data["ran"])
                self.assertEqual(run_data["task"]["status"], "done")

            # GET /obsidian/status & POST /obsidian/notes
            with opener.open(f"http://127.0.0.1:{port}/obsidian/status", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                self.assertTrue(json.loads(resp.read().decode("utf-8"))["enabled"])

            req_note = urllib.request.Request(
                f"http://127.0.0.1:{port}/obsidian/notes",
                data=json.dumps({"filename": "api-test.md", "content": "Hello Obsidian"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with opener.open(req_note, timeout=3) as resp:
                self.assertEqual(resp.status, 201)
                self.assertEqual(json.loads(resp.read().decode("utf-8"))["path"], "Minnie/api-test.md")
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
