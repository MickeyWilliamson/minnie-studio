"""Safe Obsidian vault connector: read-only vault search, write-only inside Minnie/."""

from __future__ import annotations

import os
import re
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import ObsidianConfig


IGNORED_DIRS = {".obsidian", ".trash", ".stfolder", ".git", ".syncthing"}
SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.-]{0,119}$")


class ObsidianError(ValueError):
    """Raised when Obsidian vault access is disabled, invalid, or violates safety boundaries."""


class ObsidianVault:
    """Reads Markdown notes across an Obsidian vault and writes only under Minnie/."""

    def __init__(self, config: ObsidianConfig) -> None:
        self.config = config

    @property
    def enabled(self) -> bool:
        return self.config.vault_path is not None

    @property
    def vault_root(self) -> Path:
        if self.config.vault_path is None:
            raise ObsidianError(
                "Obsidian vault is not configured. Set obsidian.vault_path in config.json."
            )
        root = self.config.vault_path.resolve()
        if not root.exists() or not root.is_dir():
            raise ObsidianError(f"Configured Obsidian vault path does not exist: {root}")
        return root

    @property
    def minnie_root(self) -> Path:
        root = self.vault_root
        target = (root / self.config.minnie_subdir).resolve()
        if not self._is_within(target, root) or target == root:
            raise ObsidianError("obsidian.minnie_subdir must resolve inside the vault root.")
        return target

    @staticmethod
    def _is_within(path: Path, parent: Path) -> bool:
        try:
            path.relative_to(parent)
            return True
        except ValueError:
            return False

    def status(self) -> Dict[str, Any]:
        if not self.enabled:
            return {
                "enabled": False,
                "exists": False,
                "vault_path": None,
                "minnie_subdir": self.config.minnie_subdir,
                "minnie_dir_exists": False,
                "note_count": 0,
                "minnie_note_count": 0,
            }
        vp = self.config.vault_path
        assert vp is not None
        exists = vp.exists() and vp.is_dir()
        if not exists:
            return {
                "enabled": True,
                "exists": False,
                "vault_path": str(vp),
                "minnie_subdir": self.config.minnie_subdir,
                "minnie_dir_exists": False,
                "note_count": 0,
                "minnie_note_count": 0,
            }
        minnie_dir = self.minnie_root
        return {
            "enabled": True,
            "exists": True,
            "vault_path": str(self.vault_root),
            "minnie_subdir": self.config.minnie_subdir,
            "minnie_dir_exists": minnie_dir.exists(),
            "note_count": len(self.list_notes(limit=5000)),
            "minnie_note_count": len(self.list_minnie_notes(limit=1000)) if minnie_dir.exists() else 0,
        }

    def _iter_markdown_files(self, base: Path) -> List[Path]:
        results: List[Path] = []
        if not base.exists():
            return results
        for root_dir, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(
                d for d in dirnames if d not in IGNORED_DIRS and not d.startswith(".")
            )
            for fname in sorted(filenames):
                if fname.lower().endswith(".md"):
                    results.append(Path(root_dir) / fname)
        return results

    def list_notes(self, subdir: Optional[str] = None, limit: int = 100) -> List[str]:
        """List relative Markdown note paths in the vault (read-only)."""
        root = self.vault_root
        if subdir:
            base = (root / subdir).resolve()
            if not self._is_within(base, root):
                raise ObsidianError(f"Subdirectory escapes vault root: {subdir!r}")
        else:
            base = root

        files = self._iter_markdown_files(base)
        rel_paths = [p.relative_to(root).as_posix() for p in files[: max(1, int(limit))]]
        return rel_paths

    def list_minnie_notes(self, limit: int = 100) -> List[str]:
        """List relative paths of notes inside the dedicated Minnie/ folder."""
        root = self.vault_root
        mdir = self.minnie_root
        if not mdir.exists():
            return []
        files = self._iter_markdown_files(mdir)
        return [p.relative_to(root).as_posix() for p in files[: max(1, int(limit))]]

    def read_note(self, relative_path: str, max_chars: int = 16000) -> Dict[str, Any]:
        """Read a Markdown note anywhere inside the vault (read-only)."""
        root = self.vault_root
        candidate = (root / relative_path).resolve()
        if not self._is_within(candidate, root):
            raise ObsidianError(f"Path escapes Obsidian vault: {relative_path!r}")
        if not candidate.exists() or not candidate.is_file():
            raise ObsidianError(f"Note not found: {relative_path!r}")
        if candidate.suffix.lower() != ".md":
            raise ObsidianError("Only Markdown (.md) notes can be read.")

        text = candidate.read_text(encoding="utf-8", errors="replace")
        truncated = len(text) > max_chars
        return {
            "path": candidate.relative_to(root).as_posix(),
            "content": text[:max_chars],
            "truncated": truncated,
            "writable": self._is_within(candidate, self.minnie_root),
        }

    def search(self, query: str, limit: int = 5) -> List[Dict[str, Any]]:
        """Case-insensitive filename and content search across the vault (read-only)."""
        q = query.strip().lower()
        if not q:
            return []
        root = self.vault_root
        matches: List[Dict[str, Any]] = []
        for file_path in self._iter_markdown_files(root):
            rel = file_path.relative_to(root).as_posix()
            score = 0
            if q in rel.lower():
                score += 5
            try:
                text = file_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            lower_text = text.lower()
            idx = lower_text.find(q)
            if idx != -1:
                score += 3 + min(lower_text.count(q), 5)
            if score == 0:
                continue
            if idx != -1:
                start = max(0, idx - 80)
                end = min(len(text), idx + len(q) + 160)
                snippet = text[start:end].replace("\n", " ").strip()
            else:
                snippet = text[:200].replace("\n", " ").strip()
            matches.append(
                {
                    "path": rel,
                    "score": score,
                    "snippet": snippet,
                }
            )
        matches.sort(key=lambda item: (-item["score"], item["path"]))
        return matches[: max(1, int(limit))]

    def write_minnie_note(
        self,
        filename: str,
        content: str,
        *,
        append: bool = False,
    ) -> Dict[str, Any]:
        """Atomically write or append a Markdown note strictly inside <vault>/<minnie_subdir>/."""
        raw_name = filename.strip().replace("\\", "/")
        if not raw_name or "/" in raw_name or ".." in raw_name:
            raise ObsidianError(
                f"Filename must be a single note name inside {self.config.minnie_subdir}/, got {filename!r}"
            )
        if not raw_name.lower().endswith(".md"):
            raw_name = f"{raw_name}.md"
        if not SAFE_FILENAME_RE.match(raw_name):
            raise ObsidianError(
                f"Unsafe note filename {raw_name!r}. Use letters, numbers, spaces, hyphens, underscores, or dots."
            )

        root = self.vault_root
        mdir = self.minnie_root
        mdir.mkdir(parents=True, exist_ok=True)

        target = (mdir / raw_name).resolve()
        if not self._is_within(target, mdir):
            raise ObsidianError(f"Refusing to write outside {self.config.minnie_subdir}/.")

        if append and target.exists():
            existing = target.read_text(encoding="utf-8", errors="replace")
            sep = "\n\n" if existing and not existing.endswith("\n\n") else ""
            final_text = f"{existing}{sep}{content.rstrip()}\n"
        else:
            final_text = f"{content.rstrip()}\n"

        tmp_path = target.with_suffix(f".md.{uuid.uuid4().hex[:8]}.tmp")
        tmp_path.write_text(final_text, encoding="utf-8")
        os.replace(tmp_path, target)

        return {
            "path": target.relative_to(root).as_posix(),
            "appended": append,
            "bytes": len(final_text.encode("utf-8")),
        }
