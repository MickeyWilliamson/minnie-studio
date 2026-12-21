"""HTTP clients for local Ollama and OpenAI-compatible (LM Studio) endpoints."""

from __future__ import annotations

import json
import socket
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .config import EndpointConfig


class EndpointError(RuntimeError):
    """Structured error when a local model endpoint is unavailable, times out, or fails."""

    def __init__(
        self,
        endpoint: str,
        kind: str,
        message: str,
        status_code: Optional[int] = None,
    ) -> None:
        super().__init__(message)
        self.endpoint = endpoint
        self.kind = kind  # "timeout", "unavailable", "http_error", "invalid_response", "no_model"
        self.message = message
        self.status_code = status_code

    def to_dict(self) -> Dict[str, Any]:
        return {
            "endpoint": self.endpoint,
            "kind": self.kind,
            "message": self.message,
            "status_code": self.status_code,
        }


@dataclass(frozen=True)
class HealthResult:
    endpoint: str
    label: str
    provider: str
    base_url: str
    ok: bool
    latency_ms: int
    configured_model: str
    optional: bool = False
    resolved_model: Optional[str] = None
    available_models: List[str] = field(default_factory=list)
    error: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "endpoint": self.endpoint,
            "label": self.label,
            "provider": self.provider,
            "base_url": self.base_url,
            "optional": self.optional,
            "ok": self.ok,
            "latency_ms": self.latency_ms,
            "configured_model": self.configured_model,
            "resolved_model": self.resolved_model,
            "available_models": self.available_models,
            "error": self.error,
        }


@dataclass(frozen=True)
class ChatResponse:
    endpoint: str
    model: str
    content: str
    latency_ms: int
    raw_usage: Optional[Dict[str, Any]] = None


def _request_json(
    endpoint_name: str,
    url: str,
    method: str = "GET",
    payload: Optional[Dict[str, Any]] = None,
    timeout: float = 10.0,
) -> Dict[str, Any]:
    """Perform a loopback HTTP JSON request without using system HTTP proxies."""
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url=url, data=data, headers=headers, method=method)
    # Bypass system proxies so 127.0.0.1 traffic always goes directly to loopback.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    try:
        with opener.open(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        body_snippet = ""
        try:
            body_snippet = exc.read().decode("utf-8", errors="replace").strip()[:300]
        except Exception:
            pass
        detail = f" ({body_snippet})" if body_snippet else ""
        raise EndpointError(
            endpoint=endpoint_name,
            kind="http_error",
            message=f"HTTP {exc.code} from {url}{detail}",
            status_code=exc.code,
        ) from exc
    except urllib.error.URLError as exc:
        reason = exc.reason
        if isinstance(reason, (TimeoutError, socket.timeout)):
            raise EndpointError(
                endpoint=endpoint_name,
                kind="timeout",
                message=f"Timed out after {timeout:.1f}s connecting to {url}",
            ) from exc
        raise EndpointError(
            endpoint=endpoint_name,
            kind="unavailable",
            message=f"Could not reach {url}: {reason}",
        ) from exc
    except (TimeoutError, socket.timeout) as exc:
        raise EndpointError(
            endpoint=endpoint_name,
            kind="timeout",
            message=f"Timed out after {timeout:.1f}s waiting for response from {url}",
        ) from exc
    except OSError as exc:
        raise EndpointError(
            endpoint=endpoint_name,
            kind="unavailable",
            message=f"Network error contacting {url}: {exc}",
        ) from exc

    try:
        parsed = json.loads(body)
    except json.JSONDecodeError as exc:
        raise EndpointError(
            endpoint=endpoint_name,
            kind="invalid_response",
            message=f"Invalid JSON returned by {url}: {exc}",
        ) from exc

    if not isinstance(parsed, dict):
        raise EndpointError(
            endpoint=endpoint_name,
            kind="invalid_response",
            message=f"Expected JSON object from {url}, got {type(parsed).__name__}",
        )
    return parsed


def _pick_model(
    configured: str,
    available: List[str],
    preferred_hint: str = "",
) -> Optional[str]:
    """Select the model to use based on config, available models, and optional hint."""
    if configured and configured.lower() != "auto":
        return configured
    if not available:
        return None
    if preferred_hint:
        hint = preferred_hint.lower()
        for model_id in available:
            if hint in model_id.lower():
                return model_id
    return available[0]


class LocalModelClient:
    """Client for talking to an Ollama or OpenAI-compatible local model endpoint."""

    def __init__(self, config: EndpointConfig) -> None:
        self.config = config

    def list_models(self, timeout: Optional[float] = None) -> List[str]:
        """Return available model identifiers from the endpoint."""
        eff_timeout = timeout if timeout is not None else self.config.health_timeout_seconds
        if self.config.provider == "ollama":
            url = f"{self.config.base_url}/api/tags"
            data = _request_json(self.config.name, url, method="GET", timeout=eff_timeout)
            models = data.get("models", [])
            if not isinstance(models, list):
                return []
            return [str(m["name"]) for m in models if isinstance(m, dict) and m.get("name")]

        # openai_compat (LM Studio)
        url = f"{self.config.base_url}/models"
        data = _request_json(self.config.name, url, method="GET", timeout=eff_timeout)
        models = data.get("data", [])
        if not isinstance(models, list):
            return []
        return [str(m["id"]) for m in models if isinstance(m, dict) and m.get("id")]

    def health_check(self, timeout: Optional[float] = None) -> HealthResult:
        """Check whether the endpoint is reachable and which models are available."""
        start = time.monotonic()
        try:
            available = self.list_models(timeout=timeout)
            resolved = _pick_model(
                self.config.model,
                available,
                preferred_hint=self.config.preferred_model_hint,
            )
            elapsed_ms = int((time.monotonic() - start) * 1000)
            if self.config.model.lower() == "auto" and not resolved:
                no_model_err = EndpointError(
                    endpoint=self.config.name,
                    kind="no_model",
                    message=(
                        f"{self.config.label} at {self.config.base_url} is reachable, "
                        "but no models are currently loaded."
                    ),
                )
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
                    available_models=available,
                    error=no_model_err.to_dict(),
                )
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
                available_models=available,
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

    def resolve_model(self, model_override: Optional[str] = None) -> str:
        """Resolve the target model name, querying the server if configured as 'auto'."""
        requested = (model_override or self.config.model or "").strip()
        if requested and requested.lower() != "auto":
            return requested

        available = self.list_models(timeout=self.config.health_timeout_seconds)
        picked = _pick_model("auto", available, preferred_hint=self.config.preferred_model_hint)
        if not picked:
            raise EndpointError(
                endpoint=self.config.name,
                kind="no_model",
                message=(
                    f"No models reported by {self.config.label} at {self.config.base_url}. "
                    "Load a model or set an explicit model name in config.json."
                ),
            )
        return picked

    def chat(
        self,
        messages: List[Dict[str, str]],
        model_override: Optional[str] = None,
        timeout: Optional[float] = None,
    ) -> ChatResponse:
        """Send chat messages to the endpoint and return the assistant reply."""
        eff_timeout = timeout if timeout is not None else self.config.timeout_seconds
        model = self.resolve_model(model_override=model_override)
        start = time.monotonic()

        if self.config.provider == "ollama":
            url = f"{self.config.base_url}/api/chat"
            payload = {
                "model": model,
                "messages": messages,
                "stream": False,
            }
            data = _request_json(
                self.config.name,
                url,
                method="POST",
                payload=payload,
                timeout=eff_timeout,
            )
            msg = data.get("message")
            if not isinstance(msg, dict) or "content" not in msg:
                raise EndpointError(
                    endpoint=self.config.name,
                    kind="invalid_response",
                    message=f"Ollama response missing message.content: {str(data)[:200]}",
                )
            content = str(msg["content"]).strip()
            elapsed_ms = int((time.monotonic() - start) * 1000)
            usage = {
                k: data[k]
                for k in ("prompt_eval_count", "eval_count", "total_duration")
                if k in data
            } or None
            return ChatResponse(
                endpoint=self.config.name,
                model=str(data.get("model", model)),
                content=content,
                latency_ms=elapsed_ms,
                raw_usage=usage,
            )

        # openai_compat (LM Studio)
        url = f"{self.config.base_url}/chat/completions"
        payload = {
            "model": model,
            "messages": messages,
            "stream": False,
        }
        data = _request_json(
            self.config.name,
            url,
            method="POST",
            payload=payload,
            timeout=eff_timeout,
        )
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise EndpointError(
                endpoint=self.config.name,
                kind="invalid_response",
                message=f"OpenAI-compatible response missing choices: {str(data)[:200]}",
            )
        first = choices[0]
        msg = first.get("message") if isinstance(first, dict) else None
        if not isinstance(msg, dict) or "content" not in msg:
            raise EndpointError(
                endpoint=self.config.name,
                kind="invalid_response",
                message=f"OpenAI-compatible response missing choices[0].message.content: {str(data)[:200]}",
            )
        content = str(msg["content"] or "").strip()
        elapsed_ms = int((time.monotonic() - start) * 1000)
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else None
        return ChatResponse(
            endpoint=self.config.name,
            model=str(data.get("model", model)),
            content=content,
            latency_ms=elapsed_ms,
            raw_usage=usage,
        )
