"""Configuração do cache local dos bulk data do Scryfall."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

BULK_API = "https://api.scryfall.com/bulk-data"
DATA_HOST = "https://data.scryfall.io"

#: Tipos de bulk file que o Scryfall publica.
BULK_TYPES = (
    "oracle_cards",
    "default_cards",
    "all_cards",
    "rulings",
    "art_tags",
    "oracle_tags",
)

#: Idiomas extraídos do ``all_cards`` (traduções de nome de carta).
DEFAULT_TRANSLATION_LANGS = ("pt",)


def _env_bool(key: str, default: bool) -> bool:
    raw = os.environ.get(key)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on", "s", "sim"}


def _env_list(key: str, default: tuple[str, ...]) -> tuple[str, ...]:
    raw = os.environ.get(key)
    if not raw:
        return default
    return tuple(part.strip() for part in raw.split(",") if part.strip())


@dataclass
class Settings:
    """Onde ficam os dados e o que baixar."""

    home: Path = field(
        default_factory=lambda: Path(
            os.environ.get("SCYFALL_BULK_HOME", Path.home() / ".cache" / "scryfall-bulk")
        )
    )
    bulk_api: str = field(default_factory=lambda: os.environ.get("SCYFALL_BULK_API", BULK_API))

    #: Tipos de bulk file baixados e indexados.
    files: tuple[str, ...] = field(
        default_factory=lambda: _env_list("SCYFALL_BULK_FILES", ("oracle_cards", "default_cards", "rulings"))
    )

    #: Extrai traduções de nome (pt) do ``all_cards`` — arquivo grande (390 MB).
    translations: tuple[str, ...] = field(
        default_factory=lambda: _env_list("SCYFALL_BULK_TRANSLATIONS", DEFAULT_TRANSLATION_LANGS)
    )

    #: Sobe o servidor MCP e revalida o snapshot se estiver velho.
    autosync: bool = field(default_factory=lambda: _env_bool("SCYFALL_BULK_AUTOSYNC", True))

    #: Idade máxima do snapshot antes de revalidar (horas).
    max_age_h: int = field(default_factory=lambda: int(os.environ.get("SCYFALL_BULK_MAX_AGE_H", "26")))

    timeout_s: float = field(default_factory=lambda: float(os.environ.get("SCYFALL_BULK_TIMEOUT_S", "600")))

    # ------------------------------------------------------------------ MCP
    #: "stdio" (processo local do cliente) ou "http" (streamable HTTP).
    mcp_transport: str = field(default_factory=lambda: os.environ.get("MCP_TRANSPORT", "stdio"))
    mcp_host: str = field(default_factory=lambda: os.environ.get("MCP_HOST", "127.0.0.1"))
    mcp_port: int = field(default_factory=lambda: int(os.environ.get("MCP_PORT", "8000")))
    mcp_path: str = field(default_factory=lambda: os.environ.get("MCP_PATH", "/mcp"))
    #: Token Bearer do endpoint HTTP (ignorado no transporte stdio).
    mcp_token: str = field(default_factory=lambda: os.environ.get("MCP_TOKEN", ""))
    #: Hosts aceitos no header Host (proteção contra DNS rebinding).
    mcp_allowed_hosts: str = field(
        default_factory=lambda: os.environ.get(
            "MCP_ALLOWED_HOSTS",
            "localhost,localhost:*,127.0.0.1,127.0.0.1:*",
        )
    )

    @property
    def allowed_hosts(self) -> list[str]:
        return [h.strip() for h in self.mcp_allowed_hosts.split(",") if h.strip()]

    @property
    def db_path(self) -> Path:
        return Path(os.environ.get("SCYFALL_BULK_DB", self.home / "scryfall.sqlite3"))

    @property
    def cache_dir(self) -> Path:
        return self.home / "cache"

    def ensure_dirs(self) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)


_settings: Settings | None = None


def settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings
