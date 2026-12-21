"""Configuration loading and loopback-only validation."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Optional
from urllib.parse import urlparse


LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
TAILSCALE_DNS_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+\.ts\.net$")


class ConfigError(ValueError):
    """Raised when configuration is invalid or violates loopback-only policy."""


def ensure_loopback_url(url: str, label: str = "endpoint") -> str:
    """Validate that a URL points strictly to a loopback HTTP address."""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise ConfigError(f"{label} URL must use http or https: {url!r}")
    if parsed.hostname not in LOOPBACK_HOSTS:
        raise ConfigError(
            f"{label} must stay on loopback (127.0.0.1 / localhost), got host {parsed.hostname!r}"
        )
    return url.rstrip("/")


def ensure_endpoint_url(
    url: str,
    label: str = "endpoint",
    *,
    allow_tailscale_https: bool = False,
) -> str:
    """Validate endpoint URL: loopback always allowed; private *.ts.net HTTPS only if opted in."""
    parsed = urlparse(url)
    if parsed.hostname in LOOPBACK_HOSTS:
        return ensure_loopback_url(url, label=label)

    if allow_tailscale_https:
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "https":
            raise ConfigError(
                f"{label} Tailscale URL must use https:// (got {parsed.scheme!r}): {url!r}"
            )
        if not TAILSCALE_DNS_RE.match(host):
            raise ConfigError(
                f"{label} with allow_tailscale_https must be a private *.ts.net hostname, got {host!r}"
            )
        return url.rstrip("/")

    return ensure_loopback_url(url, label=label)


def ensure_loopback_host(host: str) -> str:
    """Validate that a server bind host is strictly loopback."""
    if host not in LOOPBACK_HOSTS:
        raise ConfigError(
            f"Server host must stay on loopback (127.0.0.1 / localhost), got {host!r}"
        )
    return host


@dataclass(frozen=True)
class EndpointConfig:
    name: str
    label: str
    provider: str  # "ollama" or "openai_compat"
    base_url: str
    model: str
    optional: bool = False
    timeout_seconds: float = 60.0
    health_timeout_seconds: float = 5.0
    preferred_model_hint: str = ""
    system_prompt: str = ""


@dataclass(frozen=True)
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8787


@dataclass(frozen=True)
class ObsidianConfig:
    vault_path: Optional[Path] = None
    minnie_subdir: str = "Minnie"


@dataclass(frozen=True)
class AppConfig:
    base_dir: Path
    data_dir: Path
    default_target: str
    history_limit: int
    server: ServerConfig
    endpoints: Dict[str, EndpointConfig] = field(default_factory=dict)
    db_path: Optional[Path] = None
    obsidian: ObsidianConfig = field(default_factory=ObsidianConfig)

    def resolved_db_path(self) -> Path:
        if self.db_path is not None:
            return self.db_path
        return self.data_dir.parent / "minnie.db"

    def get_endpoint(self, name: str) -> EndpointConfig:
        key = name.strip().lower()
        if key not in self.endpoints:
            valid = ", ".join(sorted(self.endpoints.keys()))
            raise ConfigError(f"Unknown endpoint {name!r}. Valid endpoints: {valid}")
        return self.endpoints[key]


def load_config(config_path: str | Path | None = None) -> AppConfig:
    """Load config.json from disk and enforce loopback-only settings."""
    if config_path is None:
        base_dir = Path(__file__).resolve().parent.parent
        path = base_dir / "config.json"
    else:
        path = Path(config_path).resolve()
        base_dir = path.parent

    if not path.exists():
        raise ConfigError(f"Configuration file not found: {path}")

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"Invalid JSON in {path}: {exc}") from exc

    raw_endpoints = raw.get("endpoints", {})
    if not isinstance(raw_endpoints, dict) or not raw_endpoints:
        raise ConfigError("Configuration must define at least one endpoint under 'endpoints'.")

    endpoints: Dict[str, EndpointConfig] = {}
    for raw_name, ep in raw_endpoints.items():
        name = str(raw_name).strip().lower()
        provider = str(ep.get("provider", "")).strip().lower()
        if provider not in {"ollama", "openai_compat"}:
            raise ConfigError(
                f"Endpoint {name!r} has unsupported provider {provider!r} "
                "(expected 'ollama' or 'openai_compat')."
            )
        allow_ts = bool(ep.get("allow_tailscale_https", False))
        base_url = ensure_endpoint_url(
            str(ep.get("base_url", "")),
            label=f"endpoint '{name}'",
            allow_tailscale_https=allow_ts,
        )
        timeout_seconds = float(ep.get("timeout_seconds", 60.0))
        health_timeout_seconds = float(ep.get("health_timeout_seconds", 5.0))
        if timeout_seconds <= 0 or health_timeout_seconds <= 0:
            raise ConfigError(f"Endpoint {name!r} timeouts must be positive numbers.")

        endpoints[name] = EndpointConfig(
            name=name,
            label=str(ep.get("label", name)),
            provider=provider,
            base_url=base_url,
            model=str(ep.get("model", "auto")),
            optional=bool(ep.get("optional", False)),
            timeout_seconds=timeout_seconds,
            health_timeout_seconds=health_timeout_seconds,
            preferred_model_hint=str(ep.get("preferred_model_hint", "")),
            system_prompt=str(ep.get("system_prompt", "")),
        )

    raw_server = raw.get("server", {})
    server = ServerConfig(
        host=ensure_loopback_host(str(raw_server.get("host", "127.0.0.1"))),
        port=int(raw_server.get("port", 8787)),
    )

    default_target = str(raw.get("default_target", next(iter(endpoints)))).strip().lower()
    if default_target not in endpoints:
        raise ConfigError(f"default_target {default_target!r} is not in endpoints.")

    raw_data_dir = Path(str(raw.get("data_dir", "data/conversations")))
    data_dir = raw_data_dir if raw_data_dir.is_absolute() else (base_dir / raw_data_dir)

    raw_db_path = raw.get("db_path")
    if raw_db_path:
        p = Path(str(raw_db_path))
        db_path = p if p.is_absolute() else (base_dir / p)
    else:
        db_path = data_dir.parent / "minnie.db"

    raw_obs = raw.get("obsidian", {})
    raw_vault = str(raw_obs.get("vault_path", "") or "").strip() if isinstance(raw_obs, dict) else ""
    vault_path: Optional[Path] = None
    if raw_vault:
        vp = Path(raw_vault)
        vault_path = vp if vp.is_absolute() else (base_dir / vp)
    minnie_subdir = (
        str(raw_obs.get("minnie_subdir", "Minnie") or "Minnie").strip()
        if isinstance(raw_obs, dict)
        else "Minnie"
    )
    if not minnie_subdir or ".." in Path(minnie_subdir).parts or Path(minnie_subdir).is_absolute():
        raise ConfigError(
            f"obsidian.minnie_subdir must be a safe relative folder name, got {minnie_subdir!r}"
        )

    history_limit = int(raw.get("history_limit", 12))
    if history_limit < 0:
        raise ConfigError("history_limit must be >= 0.")

    return AppConfig(
        base_dir=base_dir,
        data_dir=data_dir,
        db_path=db_path,
        default_target=default_target,
        history_limit=history_limit,
        server=server,
        endpoints=endpoints,
        obsidian=ObsidianConfig(vault_path=vault_path, minnie_subdir=minnie_subdir),
    )
