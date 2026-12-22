"""Sandboxed GitHub project workspace manager for Builder Mode (safe minnie/* branches)."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .config import ProjectsConfig


SAFE_PROJECT_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}$")
PROTECTED_BRANCHES = {"main", "master", "production", "prod"}


class ProjectError(RuntimeError):
    """Raised when a sandboxed project action is invalid or violates safety rules."""


def _slugify(text: str, fallback: str = "studio") -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", (text or "").lower()).strip("-")
    return (cleaned[:32].strip("-")) or fallback


class ProjectWorkspaceManager:
    """Strictly confines Builder Mode file edits and git pushes to a dedicated projects folder."""

    def __init__(self, config: ProjectsConfig) -> None:
        self.config = config

    @property
    def enabled(self) -> bool:
        return self.config.root_dir is not None

    @property
    def branch_prefix(self) -> str:
        return self.config.branch_prefix or "minnie"

    def _require_root(self) -> Path:
        if self.config.root_dir is None:
            raise ProjectError(
                "Projects directory is not configured. Set 'projects.root_dir' in config.json."
            )
        root = self.config.root_dir.resolve()
        if not root.exists() or not root.is_dir():
            raise ProjectError(f"Configured projects.root_dir does not exist: {root}")
        return root

    def resolve_project_path(self, project_name: str) -> Path:
        root = self._require_root()
        name = (project_name or "").strip()
        if not name or not SAFE_PROJECT_RE.match(name) or ".." in name:
            raise ProjectError(
                f"Invalid project name {project_name!r}. Use a direct folder name inside projects.root_dir."
            )
        candidate = (root / name).resolve()
        try:
            candidate.relative_to(root)
        except ValueError as exc:
            raise ProjectError("Project path escapes configured projects.root_dir.") from exc
        if candidate == root or not candidate.exists() or not candidate.is_dir():
            raise ProjectError(f"Project {name!r} not found inside {root}.")
        if not (candidate / ".git").exists():
            raise ProjectError(f"Folder {name!r} is not a git repository (missing .git).")
        return candidate

    def _run_git(
        self,
        repo_path: Path,
        args: List[str],
        *,
        timeout: float = 15.0,
    ) -> Tuple[int, str, str]:
        child_env = os.environ.copy()
        child_env["LANG"] = "C.UTF-8"
        child_env["LC_ALL"] = "C.UTF-8"
        raw_args = ["git", *args]
        exec_args: Any = (
            [a.encode("utf-8") if isinstance(a, str) else a for a in raw_args]
            if os.name == "posix"
            else raw_args
        )
        try:
            proc = subprocess.run(
                exec_args,
                cwd=str(repo_path),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                env=child_env,
                shell=False,
            )
            return proc.returncode, proc.stdout, proc.stderr
        except FileNotFoundError as exc:
            raise ProjectError("git executable not found on this host.") from exc
        except subprocess.TimeoutExpired as exc:
            raise ProjectError(f"git {' '.join(args)} timed out after {timeout:.1f}s.") from exc
        except OSError as exc:
            raise ProjectError(f"Could not run git: {exc}") from exc

    def _current_branch(self, repo_path: Path) -> str:
        rc, out, _ = self._run_git(repo_path, ["rev-parse", "--abbrev-ref", "HEAD"])
        if rc == 0 and out.strip():
            return out.strip()
        return "HEAD"

    def _remote_url(self, repo_path: Path) -> str:
        rc, out, _ = self._run_git(repo_path, ["config", "--get", "remote.origin.url"])
        if rc != 0:
            return ""
        url = out.strip()
        # Scrub any embedded userinfo credentials before returning to UI.
        return re.sub(r"://[^/@]+@", "://", url)

    def _status_files(self, repo_path: Path) -> List[Dict[str, str]]:
        rc, out, _ = self._run_git(repo_path, ["status", "--porcelain"])
        if rc != 0:
            return []
        files: List[Dict[str, str]] = []
        for raw_line in out.splitlines():
            if len(raw_line) < 4:
                continue
            files.append({"status": raw_line[:2].strip() or "?", "path": raw_line[3:].strip()})
        return files

    def status(self) -> Dict[str, Any]:
        if not self.enabled or self.config.root_dir is None:
            return {
                "enabled": False,
                "exists": False,
                "root_dir": None,
                "branch_prefix": self.branch_prefix,
                "project_count": 0,
            }
        root = self.config.root_dir.resolve()
        exists = root.exists() and root.is_dir()
        count = len(self.list_projects()) if exists else 0
        return {
            "enabled": True,
            "exists": exists,
            "root_dir": str(root),
            "branch_prefix": self.branch_prefix,
            "project_count": count,
        }

    def list_projects(self) -> List[Dict[str, Any]]:
        if not self.enabled or self.config.root_dir is None:
            return []
        root = self.config.root_dir.resolve()
        if not root.exists() or not root.is_dir():
            return []

        items: List[Dict[str, Any]] = []
        for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            if not (entry / ".git").exists():
                continue
            branch = self._current_branch(entry)
            files = self._status_files(entry)
            items.append(
                {
                    "name": entry.name,
                    "branch": branch,
                    "dirty": len(files) > 0,
                    "changed_count": len(files),
                    "remote_url": self._remote_url(entry),
                    "is_safe_branch": branch.startswith(f"{self.branch_prefix}/"),
                    "is_protected_branch": branch.lower() in PROTECTED_BRANCHES,
                }
            )
        return items

    def prepare_build_branch(self, project_name: str, slug: str = "studio") -> Dict[str, Any]:
        """Ensure the repo is checked out on a safe <prefix>/* branch before Builder Mode runs."""
        repo_path = self.resolve_project_path(project_name)
        current = self._current_branch(repo_path)
        prefix = f"{self.branch_prefix}/"
        if current.startswith(prefix):
            return {
                "project": project_name,
                "path": str(repo_path),
                "branch": current,
                "created": False,
            }

        target_branch = f"{prefix}{_slugify(slug)}"
        # Check if branch already exists locally
        rc_exists, _, _ = self._run_git(repo_path, ["show-ref", "--verify", f"refs/heads/{target_branch}"])
        if rc_exists == 0:
            rc, _, err = self._run_git(repo_path, ["checkout", target_branch])
            created = False
        else:
            rc, _, err = self._run_git(repo_path, ["checkout", "-b", target_branch])
            created = True

        if rc != 0:
            raise ProjectError(
                f"Failed to switch project {project_name!r} to safe branch {target_branch!r}: {err.strip()}"
            )
        return {
            "project": project_name,
            "path": str(repo_path),
            "branch": target_branch,
            "created": created,
        }

    def get_diff_summary(self, project_name: str, max_preview_chars: int = 12000) -> Dict[str, Any]:
        repo_path = self.resolve_project_path(project_name)
        branch = self._current_branch(repo_path)
        files = self._status_files(repo_path)
        _, stat_out, _ = self._run_git(repo_path, ["diff", "--stat"])
        _, diff_out, _ = self._run_git(repo_path, ["diff"])
        preview = diff_out[:max_preview_chars]
        truncated = len(diff_out) > max_preview_chars
        is_safe = branch.startswith(f"{self.branch_prefix}/") and branch.lower() not in PROTECTED_BRANCHES
        return {
            "project": project_name,
            "branch": branch,
            "dirty": len(files) > 0,
            "changed_count": len(files),
            "files": files,
            "stat": stat_out.strip(),
            "diff_preview": preview,
            "truncated": truncated,
            "can_push": is_safe,
            "remote_url": self._remote_url(repo_path),
        }

    def commit_and_push(
        self,
        project_name: str,
        *,
        commit_message: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Stage, commit (if dirty), and push a safe minnie/* branch to origin. Hard-blocks main."""
        repo_path = self.resolve_project_path(project_name)
        branch = self._current_branch(repo_path)
        prefix = f"{self.branch_prefix}/"
        if branch.lower() in PROTECTED_BRANCHES or not branch.startswith(prefix):
            raise ProjectError(
                f"Safety block: refusing to push branch {branch!r}. "
                f"Minnie only pushes branches prefixed with '{prefix}'."
            )

        files = self._status_files(repo_path)
        committed = False
        if files:
            rc_add, _, err_add = self._run_git(repo_path, ["add", "-A"])
            if rc_add != 0:
                raise ProjectError(f"git add failed: {err_add.strip()}")
            msg = (commit_message or f"Minnie Studio update on {branch}").strip()[:200]
            rc_com, _, err_com = self._run_git(repo_path, ["commit", "-m", msg])
            if rc_com != 0:
                raise ProjectError(f"git commit failed: {err_com.strip()}")
            committed = True

        rc_push, out_push, err_push = self._run_git(
            repo_path,
            ["push", "-u", "origin", branch],
            timeout=45.0,
        )
        if rc_push != 0:
            raise ProjectError(f"git push failed: {(err_push or out_push).strip()}")

        _, rev_out, _ = self._run_git(repo_path, ["rev-parse", "--short", "HEAD"])
        return {
            "ok": True,
            "project": project_name,
            "branch": branch,
            "committed": committed,
            "pushed": True,
            "commit": rev_out.strip(),
            "output": (out_push + "\n" + err_push).strip(),
        }
