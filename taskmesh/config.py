"""Settings, read from the environment or a .env file next to the project."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ROLES = {"admin", "client"}


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Identity:
    name: str
    role: str  # "admin" sees everything; "client" sees only its own jobs


@dataclass(frozen=True)
class Settings:
    db_path: Path = ROOT / "data" / "taskmesh.db"
    api_keys: dict[str, Identity] = field(default_factory=dict)
    provider: str = "ollama"  # "ollama" or "openai" (any compatible API, e.g. Hugging Face)
    llm_url: str = "http://127.0.0.1:11434"
    llm_token: str = ""
    builder_model: str = "hf.co/Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF:Q4_K_M"
    tester_model: str = "hf.co/ibm-granite/granite-3.3-2b-instruct-GGUF:Q4_K_M"
    llm_timeout: float = 600
    llm_concurrency: int = 1
    max_output_tokens: int = 900
    tokens_per_credit: int = 100
    workers: int = 2
    lease_seconds: float = 60
    max_attempts: int = 3
    node_binary: str = "node"
    sandbox_timeout: float = 60


def _read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip()
    return values


def parse_keys(raw: str) -> dict[str, Identity]:
    """Parse "name:role:key,name:role:key"."""
    keys: dict[str, Identity] = {}
    for item in filter(None, (part.strip() for part in raw.split(","))):
        try:
            name, role, key = item.split(":")
        except ValueError:
            raise ConfigError("TASKMESH_API_KEYS entries must look like name:role:key") from None
        if role not in ROLES:
            raise ConfigError(f"Unknown role {role!r} for {name!r}; use admin or client")
        if len(key) < 24:
            raise ConfigError(f"The API key for {name!r} is too short; use at least 24 characters")
        if key in keys:
            raise ConfigError("Two identities share the same API key")
        keys[key] = Identity(name, role)
    if not any(identity.role == "admin" for identity in keys.values()):
        raise ConfigError("No admin API key is set. Run: python -m taskmesh init")
    return keys


def load() -> Settings:
    env = {**_read_env_file(ROOT / ".env"), **os.environ}
    base = Settings()

    def get(name, default, cast=str):
        raw = env.get(f"TASKMESH_{name}", "")
        try:
            return cast(raw) if raw != "" else default
        except ValueError:
            raise ConfigError(f"TASKMESH_{name} has an invalid value") from None

    provider = get("PROVIDER", base.provider)
    if provider not in {"ollama", "openai"}:
        raise ConfigError("TASKMESH_PROVIDER must be ollama or openai")
    settings = Settings(
        db_path=Path(get("DB", str(base.db_path))),
        api_keys=parse_keys(env.get("TASKMESH_API_KEYS", "")),
        provider=provider,
        llm_url=get("LLM_URL", base.llm_url).rstrip("/"),
        llm_token=env.get("TASKMESH_LLM_TOKEN") or env.get("HF_TOKEN", ""),
        builder_model=get("BUILDER_MODEL", base.builder_model),
        tester_model=get("TESTER_MODEL", base.tester_model),
        llm_timeout=get("LLM_TIMEOUT", base.llm_timeout, float),
        llm_concurrency=get("LLM_CONCURRENCY", base.llm_concurrency, int),
        max_output_tokens=get("MAX_OUTPUT_TOKENS", base.max_output_tokens, int),
        workers=get("WORKERS", base.workers, int),
        max_attempts=get("MAX_ATTEMPTS", base.max_attempts, int),
        node_binary=get("NODE", base.node_binary),
        sandbox_timeout=get("SANDBOX_TIMEOUT", base.sandbox_timeout, float),
    )
    for name in ("workers", "llm_concurrency", "max_attempts", "max_output_tokens"):
        if getattr(settings, name) < 1:
            raise ConfigError(f"TASKMESH_{name.upper()} must be at least 1")
    return settings
