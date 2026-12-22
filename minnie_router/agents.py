"""Multi-agent adapters for Gemini Light Chat, Antigravity CLI (agy), and OpenAI Codex CLI."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from .clients import ChatResponse, EndpointError, HealthResult, LocalModelClient
from .config import LOOPBACK_HOSTS, EndpointConfig


def _messages_to_cli_prompt(
    messages: List[Dict[str, str]],
    *,
    mode: str = "think",
    project_name: Optional[str] = None,
) -> str:
    """Flatten chat history into a single clean prompt for headless CLI agent execution."""
    parts: List[str] = []
    if mode == "build":
        proj = project_name or "selected workspace"
        parts.append(
            f"[MINNIE STUDIO MODE: BUILD]\n"
            f"You are working inside the sandboxed project '{proj}' on a safe minnie/ git branch. "
            "Make only the requested changes cleanly and summarize what you changed."
        )
    else:
        parts.append(
            "[MINNIE STUDIO MODE: THINK (READ-ONLY)]\n"
            "Do NOT modify files or run write/destructive commands. "
            "Provide a clear, concise, helpful reply directly."
        )

    sys_blocks: List[str] = []
    history_lines: List[str] = []
    for msg in messages:
        role = str(msg.get("role") or "user").strip().lower()
        content = str(msg.get("content") or "").strip()
        if not content:
            continue
        if role == "system":
            sys_blocks.append(content)
        elif role == "assistant":
            history_lines.append(f"Assistant:\n{content}")
        else:
            history_lines.append(f"User:\n{content}")

    if sys_blocks:
        parts.append("System Context:\n" + "\n\n".join(sys_blocks))
    if history_lines:
        parts.append("Conversation:\n" + "\n\n".join(history_lines))

    return "\n\n---\n\n".join(parts)


def _extract_json_text(raw_stdout: str) -> Tuple[str, Optional[Dict[str, Any]], Optional[str]]:
    """Extract reply text, optional usage dict, and optional model from CLI JSON/JSONL output."""
    text = raw_stdout.strip()
    if not text:
        return "", None, None

    # Try single JSON object first (e.g. agy --output-format json)
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            for key in ("text", "response", "result", "content", "output", "message"):
                val = parsed.get(key)
                if isinstance(val, str) and val.strip():
                    usage = parsed.get("usage") if isinstance(parsed.get("usage"), dict) else None
                    model = str(parsed.get("model")) if parsed.get("model") else None
                    return val.strip(), usage, model
                if isinstance(val, dict) and isinstance(val.get("content"), str):
                    usage = parsed.get("usage") if isinstance(parsed.get("usage"), dict) else None
                    model = str(parsed.get("model")) if parsed.get("model") else None
                    return val["content"].strip(), usage, model
    except json.JSONDecodeError:
        pass

    # Try JSON Lines (e.g. codex exec --json)
    collected: List[str] = []
    usage: Optional[Dict[str, Any]] = None
    model: Optional[str] = None
    parsed_any_json = False

    for line in text.splitlines():
        line = line.strip()
        if not line or not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        parsed_any_json = True
        if isinstance(obj.get("usage"), dict):
            usage = obj["usage"]
        if isinstance(obj.get("model"), str) and obj["model"]:
            model = obj["model"]

        # Codex JSONL patterns:
        # {"type":"item.completed","item":{"type":"agent_message","text":"..."}}
        item = obj.get("item")
        if isinstance(item, dict):
            item_type = str(item.get("type") or "").lower()
            if item_type in {"agent_message", "assistant_message", "message", "text"}:
                if isinstance(item.get("text"), str) and item["text"].strip():
                    collected.append(item["text"].strip())
                elif isinstance(item.get("content"), str) and item["content"].strip():
                    collected.append(item["content"].strip())
                elif isinstance(item.get("content"), list):
                    for part in item["content"]:
                        if isinstance(part, dict) and isinstance(part.get("text"), str):
                            collected.append(part["text"].strip())
        # Direct message/text fields on event objects
        for key in ("text", "output_text", "final_response", "response"):
            val = obj.get(key)
            if isinstance(val, str) and val.strip():
                collected.append(val.strip())

    if collected:
        return collected[-1], usage, model

    if parsed_any_json:
        return text, usage, model

    return text, None, None


class GeminiApiClient:
    """Zero-dependency lightweight chat client for Google Gemini API (pure chat, zero agent loop)."""

    def __init__(self, config: EndpointConfig) -> None:
        self.config = config

    def _api_key(self) -> str:
        env_name = self.config.api_key_env or "GEMINI_API_KEY"
        return os.environ.get(env_name, "").strip()

    def _open_json(
        self,
        url: str,
        *,
        method: str = "GET",
        payload: Optional[Dict[str, Any]] = None,
        timeout: float = 15.0,
    ) -> Dict[str, Any]:
        api_key = self._api_key()
        if not api_key:
            env_name = self.config.api_key_env or "GEMINI_API_KEY"
            raise EndpointError(
                endpoint=self.config.name,
                kind="missing_api_key",
                message=f"Environment variable {env_name} is not set.",
            )

        data = None
        headers = {
            "Accept": "application/json",
            "x-goog-api-key": api_key,
        }
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url=url, data=data, headers=headers, method=method)
        parsed_host = (urlparse(url).hostname or "").lower()
        opener = (
            urllib.request.build_opener(urllib.request.ProxyHandler({}))
            if parsed_host in LOOPBACK_HOSTS
            else urllib.request.build_opener()
        )

        try:
            with opener.open(req, timeout=timeout) as resp:
                body = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            snippet = ""
            try:
                snippet = exc.read().decode("utf-8", errors="replace").strip()[:280]
            except Exception:
                pass
            detail = f" ({snippet})" if snippet else ""
            raise EndpointError(
                endpoint=self.config.name,
                kind="http_error",
                message=f"HTTP {exc.code} from Gemini API{detail}",
                status_code=exc.code,
            ) from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                raise EndpointError(
                    endpoint=self.config.name,
                    kind="timeout",
                    message=f"Timed out after {timeout:.1f}s contacting Gemini API",
                ) from exc
            raise EndpointError(
                endpoint=self.config.name,
                kind="unavailable",
                message=f"Could not reach Gemini API: {exc.reason}",
            ) from exc
        except (TimeoutError, socket.timeout) as exc:
            raise EndpointError(
                endpoint=self.config.name,
                kind="timeout",
                message=f"Timed out after {timeout:.1f}s waiting for Gemini API",
            ) from exc
        except OSError as exc:
            raise EndpointError(
                endpoint=self.config.name,
                kind="unavailable",
                message=f"Network error contacting Gemini API: {exc}",
            ) from exc

        try:
            parsed = json.loads(body)
        except json.JSONDecodeError as exc:
            raise EndpointError(
                endpoint=self.config.name,
                kind="invalid_response",
                message=f"Invalid JSON returned by Gemini API: {exc}",
            ) from exc
        if not isinstance(parsed, dict):
            raise EndpointError(
                endpoint=self.config.name,
                kind="invalid_response",
                message="Expected JSON object from Gemini API.",
            )
        return parsed

    def quota_info(self) -> Optional[Dict[str, Any]]:
        return None

    def health_check(self, timeout: Optional[float] = None) -> HealthResult:
        start = time.monotonic()
        eff_timeout = timeout if timeout is not None else self.config.health_timeout_seconds
        try:
            data = self._open_json(f"{self.config.base_url}/models", method="GET", timeout=eff_timeout)
            raw_models = data.get("models", [])
            available: List[str] = []
            if isinstance(raw_models, list):
                for item in raw_models:
                    if isinstance(item, dict) and item.get("name"):
                        name = str(item["name"])
                        if name.startswith("models/"):
                            name = name[len("models/") :]
                        available.append(name)
            resolved = self.config.think_model or self.config.model
            if not resolved or resolved.lower() == "auto":
                resolved = available[0] if available else "gemini-2.5-flash"
            elapsed_ms = int((time.monotonic() - start) * 1000)
            return HealthResult(
                endpoint=self.config.name,
                label=self.config.label,
                provider=self.config.provider,
                base_url=self.config.base_url,
                optional=self.config.optional,
                ok=True,
                latency_ms=elapsed_ms,
                configured_model=self.config.model,
                resolved_model=resolved,
                available_models=available[:25],
                error=None,
            )
        except EndpointError as exc:
            elapsed_ms = int((time.monotonic() - start) * 1000)
            return HealthResult(
                endpoint=self.config.name,
                label=self.config.label,
                provider=self.config.provider,
                base_url=self.config.base_url,
                optional=self.config.optional,
                ok=False,
                latency_ms=elapsed_ms,
                configured_model=self.config.model,
                resolved_model=None,
                available_models=[],
                error=exc.to_dict(),
            )

    def chat(
        self,
        messages: List[Dict[str, str]],
        model_override: Optional[str] = None,
        timeout: Optional[float] = None,
        *,
        mode: str = "think",
        cwd: Optional[Path] = None,
        project_name: Optional[str] = None,
    ) -> ChatResponse:
        if mode == "build":
            raise EndpointError(
                endpoint=self.config.name,
                kind="unsupported_mode",
                message=f"{self.config.label} is a lightweight chat endpoint and does not support Build mode.",
            )

        eff_timeout = timeout if timeout is not None else self.config.timeout_seconds
        model = (model_override or self.config.think_model or self.config.model or "gemini-2.5-flash").strip()
        if model.lower() == "auto":
            model = "gemini-2.5-flash"
        if model.startswith("models/"):
            model = model[len("models/") :]

        sys_texts: List[str] = []
        contents: List[Dict[str, Any]] = []
        for msg in messages:
            role = str(msg.get("role") or "user").strip().lower()
            text = str(msg.get("content") or "").strip()
            if not text:
                continue
            if role == "system":
                sys_texts.append(text)
            elif role == "assistant":
                contents.append({"role": "model", "parts": [{"text": text}]})
            else:
                contents.append({"role": "user", "parts": [{"text": text}]})

        if not contents:
            contents.append({"role": "user", "parts": [{"text": "Hello"}]})

        payload: Dict[str, Any] = {"contents": contents}
        if sys_texts:
            payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(sys_texts)}]}

        safe_model = urllib.parse.quote(model, safe=".-_")
        url = f"{self.config.base_url}/models/{safe_model}:generateContent"
        start = time.monotonic()
        data = self._open_json(url, method="POST", payload=payload, timeout=eff_timeout)
        elapsed_ms = int((time.monotonic() - start) * 1000)

        candidates = data.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            raise EndpointError(
                endpoint=self.config.name,
                kind="invalid_response",
                message=f"Gemini response missing candidates: {str(data)[:200]}",
            )
        first = candidates[0] if isinstance(candidates[0], dict) else {}
        content_obj = first.get("content") if isinstance(first.get("content"), dict) else {}
        parts = content_obj.get("parts") if isinstance(content_obj.get("parts"), list) else []
        reply_chunks = [
            str(p.get("text") or "")
            for p in parts
            if isinstance(p, dict) and p.get("text") is not None
        ]
        reply_text = "\n".join(c for c in reply_chunks if c).strip()
        if not reply_text:
            raise EndpointError(
                endpoint=self.config.name,
                kind="invalid_response",
                message="Gemini returned an empty reply.",
            )

        usage = data.get("usageMetadata") if isinstance(data.get("usageMetadata"), dict) else None
        return ChatResponse(
            endpoint=self.config.name,
            model=model,
            content=reply_text,
            latency_ms=elapsed_ms,
            raw_usage=usage,
        )


class _BaseCliAgentClient:
    """Base runner for local CLI subscription agents (agy, codex) using stdlib subprocess."""

    default_binary: str = ""

    def __init__(self, config: EndpointConfig) -> None:
        self.config = config

    def _resolve_binary(self) -> Optional[str]:
        cmd = (self.config.cli_command or self.default_binary).strip()
        if not cmd:
            return None
        candidate = Path(cmd)
        if candidate.is_file():
            return str(candidate)
        return shutil.which(cmd)

    def _run_subprocess(
        self,
        args: List[str],
        *,
        timeout: float,
        cwd: Optional[Path] = None,
    ) -> subprocess.CompletedProcess[str]:
        child_env = os.environ.copy()
        child_env["LANG"] = "C.UTF-8"
        child_env["LC_ALL"] = "C.UTF-8"
        child_env["PYTHONUTF8"] = "1"
        # On POSIX hosts with a non-UTF-8 locale (e.g. en_US / iso8859-1), passing raw UTF-8
        # bytes for argv bypasses sys.getfilesystemencoding() so smart quotes/emojis never fail.
        exec_args: Any = (
            [a.encode("utf-8") if isinstance(a, str) else a for a in args]
            if os.name == "posix"
            else args
        )
        try:
            return subprocess.run(
                exec_args,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                cwd=str(cwd) if cwd is not None else None,
                env=child_env,
                shell=False,
            )
        except FileNotFoundError as exc:
            raise EndpointError(
                endpoint=self.config.name,
                kind="unavailable",
                message=f"CLI binary not found: {args[0]}",
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise EndpointError(
                endpoint=self.config.name,
                kind="timeout",
                message=f"{self.config.label} timed out after {timeout:.1f}s.",
            ) from exc
        except OSError as exc:
            raise EndpointError(
                endpoint=self.config.name,
                kind="unavailable",
                message=f"Could not launch {self.config.label}: {exc}",
            ) from exc

    def quota_info(self) -> Optional[Dict[str, Any]]:
        return None


class AgyCliClient(_BaseCliAgentClient):
    """Adapter for Google Antigravity CLI (`agy`) using Google AI Pro subscription."""

    default_binary = "agy"

    def __init__(self, config: EndpointConfig) -> None:
        super().__init__(config)
        self._quota_cache: Optional[Dict[str, Any]] = None
        self._quota_cached_at: float = 0.0

    def quota_info(self, *, force: bool = False, timeout: float = 5.0) -> Optional[Dict[str, Any]]:
        now = time.monotonic()
        if not force and self._quota_cache is not None and (now - self._quota_cached_at) < 60.0:
            return self._quota_cache
        binary = self._resolve_binary()
        if not binary:
            return None
        try:
            proc = self._run_subprocess([binary, "usage", "--json"], timeout=timeout)
            if proc.returncode == 0 and proc.stdout.strip():
                parsed = json.loads(proc.stdout.strip())
                if isinstance(parsed, dict):
                    self._quota_cache = parsed
                    self._quota_cached_at = now
                    return parsed
        except Exception:
            pass
        return self._quota_cache

    def health_check(self, timeout: Optional[float] = None) -> HealthResult:
        start = time.monotonic()
        eff_timeout = timeout if timeout is not None else self.config.health_timeout_seconds
        binary = self._resolve_binary()
        if not binary:
            elapsed_ms = int((time.monotonic() - start) * 1000)
            err = EndpointError(
                endpoint=self.config.name,
                kind="unavailable",
                message=f"Antigravity CLI ('{self.config.cli_command or 'agy'}') is not installed on this host.",
            )
            return HealthResult(
                endpoint=self.config.name,
                label=self.config.label,
                provider=self.config.provider,
                base_url=self.config.base_url,
                optional=self.config.optional,
                ok=False,
                latency_ms=elapsed_ms,
                configured_model=self.config.think_model or self.config.model,
                resolved_model=None,
                available_models=[],
                error=err.to_dict(),
            )

        try:
            proc = self._run_subprocess([binary, "--version"], timeout=eff_timeout)
            elapsed_ms = int((time.monotonic() - start) * 1000)
            if proc.returncode != 0:
                err = EndpointError(
                    endpoint=self.config.name,
                    kind="unavailable",
                    message=(proc.stderr or proc.stdout or f"agy exited with {proc.returncode}").strip()[:240],
                )
                return HealthResult(
                    endpoint=self.config.name,
                    label=self.config.label,
                    provider=self.config.provider,
                    base_url=self.config.base_url,
                    optional=self.config.optional,
                    ok=False,
                    latency_ms=elapsed_ms,
                    configured_model=self.config.think_model or self.config.model,
                    resolved_model=None,
                    available_models=[],
                    error=err.to_dict(),
                )
            # Best-effort quota telemetry refresh
            self.quota_info(timeout=min(eff_timeout, 4.0))
            models = [m for m in (self.config.think_model, self.config.build_model, self.config.model) if m and m.lower() != "auto"]
            unique_models = list(dict.fromkeys(models))
            resolved = self.config.think_model or self.config.model
            return HealthResult(
                endpoint=self.config.name,
                label=self.config.label,
                provider=self.config.provider,
                base_url=self.config.base_url,
                optional=self.config.optional,
                ok=True,
                latency_ms=elapsed_ms,
                configured_model=self.config.model,
                resolved_model=resolved,
                available_models=unique_models,
                error=None,
            )
        except EndpointError as exc:
            elapsed_ms = int((time.monotonic() - start) * 1000)
            return HealthResult(
                endpoint=self.config.name,
                label=self.config.label,
                provider=self.config.provider,
                base_url=self.config.base_url,
                optional=self.config.optional,
                ok=False,
                latency_ms=elapsed_ms,
                configured_model=self.config.model,
                resolved_model=None,
                available_models=[],
                error=exc.to_dict(),
            )

    def chat(
        self,
        messages: List[Dict[str, str]],
        model_override: Optional[str] = None,
        timeout: Optional[float] = None,
        *,
        mode: str = "think",
        cwd: Optional[Path] = None,
        project_name: Optional[str] = None,
    ) -> ChatResponse:
        binary = self._resolve_binary()
        if not binary:
            raise EndpointError(
                endpoint=self.config.name,
                kind="unavailable",
                message=f"Antigravity CLI ('{self.config.cli_command or 'agy'}') is not installed.",
            )
        if mode == "build" and not self.config.supports_build:
            raise EndpointError(
                endpoint=self.config.name,
                kind="unsupported_mode",
                message=f"Build mode is disabled for {self.config.label}.",
            )

        eff_timeout = timeout if timeout is not None else self.config.timeout_seconds
        default_model = self.config.build_model if mode == "build" else self.config.think_model
        model = (model_override or default_model or self.config.model or "").strip()
        prompt_text = _messages_to_cli_prompt(messages, mode=mode, project_name=project_name)

        args = [binary, "-p", prompt_text, "--output-format", "json"]
        if model and model.lower() != "auto":
            args.extend(["--model", model])
        if mode == "build":
            # Only pass non-interactive permission flag inside verified sandboxed project build runs.
            args.append("--dangerously-skip-permissions")

        start = time.monotonic()
        proc = self._run_subprocess(args, timeout=eff_timeout, cwd=cwd if mode == "build" else None)
        elapsed_ms = int((time.monotonic() - start) * 1000)

        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()[:300]
            raise EndpointError(
                endpoint=self.config.name,
                kind="http_error",
                message=f"Antigravity CLI failed (exit {proc.returncode}): {detail}",
                status_code=proc.returncode,
            )

        reply_text, usage, parsed_model = _extract_json_text(proc.stdout)
        if not reply_text:
            raise EndpointError(
                endpoint=self.config.name,
                kind="invalid_response",
                message="Antigravity CLI returned an empty response.",
            )

        return ChatResponse(
            endpoint=self.config.name,
            model=parsed_model or model or "agy",
            content=reply_text,
            latency_ms=elapsed_ms,
            raw_usage=usage,
        )


class CodexCliClient(_BaseCliAgentClient):
    """Adapter for OpenAI Codex CLI (`codex`) using ChatGPT Plus subscription."""

    default_binary = "codex"

    def health_check(self, timeout: Optional[float] = None) -> HealthResult:
        start = time.monotonic()
        eff_timeout = timeout if timeout is not None else self.config.health_timeout_seconds
        binary = self._resolve_binary()
        if not binary:
            elapsed_ms = int((time.monotonic() - start) * 1000)
            err = EndpointError(
                endpoint=self.config.name,
                kind="unavailable",
                message=f"Codex CLI ('{self.config.cli_command or 'codex'}') is not installed on this host.",
            )
            return HealthResult(
                endpoint=self.config.name,
                label=self.config.label,
                provider=self.config.provider,
                base_url=self.config.base_url,
                optional=self.config.optional,
                ok=False,
                latency_ms=elapsed_ms,
                configured_model=self.config.think_model or self.config.model,
                resolved_model=None,
                available_models=[],
                error=err.to_dict(),
            )

        try:
            proc = self._run_subprocess([binary, "--version"], timeout=eff_timeout)
            elapsed_ms = int((time.monotonic() - start) * 1000)
            if proc.returncode != 0:
                err = EndpointError(
                    endpoint=self.config.name,
                    kind="unavailable",
                    message=(proc.stderr or proc.stdout or f"codex exited with {proc.returncode}").strip()[:240],
                )
                return HealthResult(
                    endpoint=self.config.name,
                    label=self.config.label,
                    provider=self.config.provider,
                    base_url=self.config.base_url,
                    optional=self.config.optional,
                    ok=False,
                    latency_ms=elapsed_ms,
                    configured_model=self.config.think_model or self.config.model,
                    resolved_model=None,
                    available_models=[],
                    error=err.to_dict(),
                )
            models = [m for m in (self.config.think_model, self.config.build_model, self.config.model) if m and m.lower() != "auto"]
            unique_models = list(dict.fromkeys(models))
            resolved = self.config.think_model or self.config.model
            return HealthResult(
                endpoint=self.config.name,
                label=self.config.label,
                provider=self.config.provider,
                base_url=self.config.base_url,
                optional=self.config.optional,
                ok=True,
                latency_ms=elapsed_ms,
                configured_model=self.config.model,
                resolved_model=resolved,
                available_models=unique_models,
                error=None,
            )
        except EndpointError as exc:
            elapsed_ms = int((time.monotonic() - start) * 1000)
            return HealthResult(
                endpoint=self.config.name,
                label=self.config.label,
                provider=self.config.provider,
                base_url=self.config.base_url,
                optional=self.config.optional,
                ok=False,
                latency_ms=elapsed_ms,
                configured_model=self.config.model,
                resolved_model=None,
                available_models=[],
                error=exc.to_dict(),
            )

    def chat(
        self,
        messages: List[Dict[str, str]],
        model_override: Optional[str] = None,
        timeout: Optional[float] = None,
        *,
        mode: str = "think",
        cwd: Optional[Path] = None,
        project_name: Optional[str] = None,
    ) -> ChatResponse:
        binary = self._resolve_binary()
        if not binary:
            raise EndpointError(
                endpoint=self.config.name,
                kind="unavailable",
                message=f"Codex CLI ('{self.config.cli_command or 'codex'}') is not installed.",
            )
        if mode == "build" and not self.config.supports_build:
            raise EndpointError(
                endpoint=self.config.name,
                kind="unsupported_mode",
                message=f"Build mode is disabled for {self.config.label}.",
            )

        eff_timeout = timeout if timeout is not None else self.config.timeout_seconds
        default_model = self.config.build_model if mode == "build" else self.config.think_model
        model = (model_override or default_model or self.config.model or "").strip()
        prompt_text = _messages_to_cli_prompt(messages, mode=mode, project_name=project_name)

        sandbox_mode = "workspace-write" if mode == "build" else "read-only"
        args = [binary, "exec", "--json", "--sandbox", sandbox_mode]
        if model and model.lower() != "auto":
            args.extend(["-m", model])
        if mode == "build" and cwd is not None:
            args.extend(["-C", str(cwd)])
        args.append(prompt_text)

        start = time.monotonic()
        proc = self._run_subprocess(args, timeout=eff_timeout, cwd=cwd if mode == "build" else None)
        elapsed_ms = int((time.monotonic() - start) * 1000)

        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()[:300]
            raise EndpointError(
                endpoint=self.config.name,
                kind="http_error",
                message=f"Codex CLI failed (exit {proc.returncode}): {detail}",
                status_code=proc.returncode,
            )

        reply_text, usage, parsed_model = _extract_json_text(proc.stdout)
        if not reply_text:
            raise EndpointError(
                endpoint=self.config.name,
                kind="invalid_response",
                message="Codex CLI returned an empty response.",
            )

        return ChatResponse(
            endpoint=self.config.name,
            model=parsed_model or model or "codex",
            content=reply_text,
            latency_ms=elapsed_ms,
            raw_usage=usage,
        )


def build_client(config: EndpointConfig) -> Any:
    """Create the appropriate zero-dependency client for an EndpointConfig."""
    if config.provider == "gemini_api":
        return GeminiApiClient(config)
    if config.provider == "agy_cli":
        return AgyCliClient(config)
    if config.provider == "codex_cli":
        return CodexCliClient(config)
    return LocalModelClient(config)
