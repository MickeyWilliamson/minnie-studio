"""Automated tests for sandboxed Builder Mode projects, safe minnie/* git branches, Flows, and chat CRUD."""

from __future__ import annotations

import json
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, List
from unittest.mock import patch

from minnie_router.config import (
    AppConfig,
    EndpointConfig,
    ObsidianConfig,
    ProjectsConfig,
    ServerConfig,
)
from minnie_router.projects import ProjectError
from minnie_router.router import MinnieRouter
from minnie_router.server import create_server
from test_router import _start_mock_lm_studio, _start_mock_ollama


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


class Phase3ProjectsAndFlowsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp_dir.name)
        self.vault_dir = self.root / "Vault"
        (self.vault_dir / "Specs").mkdir(parents=True, exist_ok=True)
        (self.vault_dir / "Specs" / "Idea.md").write_text(
            "# Idea\nBuild a botanical soundboard.\n",
            encoding="utf-8",
        )

        self.projects_dir = self.root / "minnie-projects"
        self.projects_dir.mkdir()
        self.repo_dir = self.projects_dir / "demo-studio"
        self.repo_dir.mkdir()
        _git(self.repo_dir, "init", "-b", "main")
        _git(self.repo_dir, "config", "user.email", "test@minnie.local")
        _git(self.repo_dir, "config", "user.name", "Minnie Test")
        (self.repo_dir / "README.md").write_text("# Demo Studio\n", encoding="utf-8")
        _git(self.repo_dir, "add", "README.md")
        _git(self.repo_dir, "commit", "-m", "Initial commit")
        _git(self.repo_dir, "remote", "add", "origin", "https://github.com/example/demo-studio.git")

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
            projects=ProjectsConfig(root_dir=self.projects_dir, branch_prefix="minnie"),
            endpoints={
                "pi": EndpointConfig(
                    name="pi",
                    label="Pi Ollama",
                    provider="ollama",
                    base_url=self.pi_url,
                    model="qwen2.5:1.5b",
                    optional=False,
                    timeout_seconds=4.0,
                    health_timeout_seconds=3.0,
                ),
                "pc": EndpointConfig(
                    name="pc",
                    label="PC LM Studio",
                    provider="openai_compat",
                    base_url=self.pc_url,
                    model="auto",
                    optional=True,
                    preferred_model_hint="qwen3",
                    timeout_seconds=4.0,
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

    def _req(self, path: str, method: str = "GET", body: Any = None) -> tuple[int, Any]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = urllib.request.Request(
            url=f"http://127.0.0.1:{self.port}{path}",
            data=data,
            headers=headers,
            method=method,
        )
        try:
            with self.opener.open(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_project_sandbox_safe_branch_build_and_push(self) -> None:
        # Path traversal is blocked
        with self.assertRaises(ProjectError):
            self.router.projects.resolve_project_path("../outside")

        # Refuses to push directly to main
        code_block, err_block = self._req("/projects/demo-studio/push", method="POST", body={})
        self.assertEqual(code_block, 400)
        self.assertIn("Safety block", err_block["error"])

        # Mock an agy Builder Mode run that edits a file inside the sandboxed cwd
        def fake_agy_run(args: List[str], *, timeout: float = 10.0, cwd: Any = None) -> subprocess.CompletedProcess[str]:
            work = Path(cwd)
            (work / "design.txt").write_text("Terrarium palette v1\n", encoding="utf-8")
            return subprocess.CompletedProcess(
                args,
                0,
                stdout=json.dumps({"text": "Added design.txt with Terrarium palette.", "model": "Gemini Neon"}),
                stderr="",
            )

        with patch("minnie_router.agents.shutil.which", return_value="/usr/local/bin/agy"), patch.object(
            self.router.clients["agy"], "_run_subprocess", side_effect=fake_agy_run
        ):
            code, res = self._req(
                "/send",
                method="POST",
                body={
                    "to": "agy",
                    "message": "Create palette notes",
                    "mode": "build",
                    "project": "demo-studio",
                },
            )
        self.assertEqual(code, 200)
        self.assertTrue(res["ok"])
        self.assertTrue(res["branch"].startswith("minnie/"))
        self.assertTrue(res["git_summary"]["dirty"])
        self.assertTrue(res["git_summary"]["can_push"])
        self.assertEqual(res["git_summary"]["files"][0]["path"], "design.txt")
        self.assertIn("--- NEW FILE: design.txt ---", res["git_summary"]["diff_preview"])
        self.assertIn("Terrarium palette v1", res["git_summary"]["diff_preview"])
        self.assertEqual(
            res["git_summary"]["pr_url"],
            f"https://github.com/example/demo-studio/compare/{res['branch']}?expand=1",
        )

        # Test sandboxed live HTML preview route (and verify dotfiles/disallowed exts/traversal blocked)
        (self.repo_dir / "index.html").write_text("<h1>Calder Live</h1>", encoding="utf-8")
        (self.repo_dir / ".env").write_text("SECRET=nope", encoding="utf-8")
        (self.repo_dir / "script.py").write_text("print('hi')", encoding="utf-8")

        with self.opener.open(f"http://127.0.0.1:{self.port}/preview/demo-studio/index.html", timeout=3) as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn("text/html", resp.headers.get("Content-Type", ""))
            self.assertIn("Calder Live", resp.read().decode("utf-8"))

        for bad_preview in (
            "/preview/demo-studio/.env",
            "/preview/demo-studio/.git/HEAD",
            "/preview/demo-studio/script.py",
            "/preview/demo-studio/../outside.html",
        ):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self.opener.open(f"http://127.0.0.1:{self.port}{bad_preview}", timeout=3)
            self.assertEqual(ctx.exception.code, 404)

        # Now one-tap Push Branch commits for real on minnie/* and verifies exact push command
        orig_run_git = self.router.projects._run_git
        pushed_cmds: List[List[str]] = []

        def intercept_push(repo_path: Path, args: List[str], *, timeout: float = 15.0):
            if args and args[0] == "push":
                pushed_cmds.append(list(args))
                return 0, f"To origin\n * [new branch] {res['branch']} -> {res['branch']}", ""
            return orig_run_git(repo_path, args, timeout=timeout)

        with patch.object(self.router.projects, "_run_git", side_effect=intercept_push):
            code_push, push_res = self._req(
                "/projects/demo-studio/push",
                method="POST",
                body={"message": "Add Terrarium palette notes"},
            )
        self.assertEqual(code_push, 200)
        self.assertTrue(push_res["pushed"])
        self.assertTrue(push_res["committed"])
        self.assertEqual(pushed_cmds, [["push", "-u", "origin", res["branch"]]])
        # Verify real commit landed on minnie/* and main stayed untouched
        self.assertEqual(_git(self.repo_dir, "rev-parse", "--abbrev-ref", "HEAD"), res["branch"])
        self.assertIn("Add Terrarium palette notes", _git(self.repo_dir, "log", "-1", "--pretty=%s"))
        self.assertNotIn("Add Terrarium palette notes", _git(self.repo_dir, "log", "main", "-1", "--pretty=%s"))

    def test_saved_flows_run_and_write_obsidian_and_conv_crud(self) -> None:
        code, flow = self._req(
            "/flows",
            method="POST",
            body={
                "name": "Pi to PC Polish",
                "description": "Draft on Pi, refine on PC",
                "input_obsidian_note": "Specs/Idea.md",
                "output_obsidian_note": "flow-out.md",
                "steps": [
                    {"endpoint": "pi", "mode": "think", "instruction": "Outline briefly"},
                    {"endpoint": "pc", "mode": "think", "instruction": "Polish into 3 bullets"},
                ],
            },
        )
        self.assertEqual(code, 201)
        flow_id = flow["id"]

        code_run, run_res = self._req(
            f"/flows/{flow_id}/run",
            method="POST",
            body={"prompt": "Kick off soundboard plan"},
        )
        self.assertEqual(code_run, 200)
        self.assertTrue(run_res["ok"])
        self.assertEqual(len(run_res["steps"]), 2)
        self.assertEqual(run_res["obsidian_write"]["path"], "Minnie/flow-out.md")
        self.assertTrue((self.vault_dir / "Minnie" / "flow-out.md").exists())

        # Rename & delete the generated conversation
        cid = run_res["conversation_id"]
        code_ren, ren = self._req(
            f"/conversations/{cid}",
            method="PATCH",
            body={"title": "Soundboard Session"},
        )
        self.assertEqual(code_ren, 200)
        self.assertEqual(ren["title"], "Soundboard Session")

        code_del, del_res = self._req(f"/conversations/{cid}", method="DELETE")
        self.assertEqual(code_del, 200)
        self.assertTrue(del_res["deleted"])

        code_fdel, fdel = self._req(f"/flows/{flow_id}", method="DELETE")
        self.assertEqual(code_fdel, 200)
        self.assertTrue(fdel["deleted"])


if __name__ == "__main__":
    unittest.main()
