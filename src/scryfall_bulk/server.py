"""Servidor MCP: bulk data do Scryfall (sem chamadas ao site).

Transporte: stdio (roda como processo local do opencode/Claude Desktop) ou
http (streamable HTTP, para rodar no homelab atrás do Ingress do cluster).
Dados: índice SQLite local, revalidado no máximo uma vez por dia.

Tools:
  scryfall_search_cards   busca por nome (EN ou PT) com preço USD e formatos
  scryfall_get_card       ficha completa: mana, tipo, texto Oracle, legalidades, impressões
  scryfall_rulings        rulings oficiais da carta
  scryfall_bulk_status    idade do snapshot e cobertura dos dados
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from typing import Any

from fastmcp import FastMCP
from fastmcp.server.auth.providers.jwt import StaticTokenVerifier
from starlette.responses import JSONResponse

from .config import Settings, settings as default_settings
from .store import Store
from .sync import sync

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    stream=sys.stderr,
)
log = logging.getLogger("scryfall_bulk")

INSTRUCTIONS = """
Dados de cartas do Magic: The Gathering vindos dos bulk files oficiais do
Scryfall (snapshot local, atualizado no máximo 1x/dia). Nenhuma chamada ao
site do Scryfall é feita em tempo de consulta.

Use `scryfall_search_cards` para localizar cartas pelo nome — aceita nome em
inglês OU em português (tradução oficial vem no `all_cards`). Devolve preço em
USD (moeda do Scryfall), formatos legais e se a carta é legal em Commander.

Use `scryfall_get_card` para a ficha completa: custo de mana, tipo, texto
Oracle, identidade de cor, legalidades por formato, todas as impressões com
preço e link da imagem.

Use `scryfall_rulings` antes de afirmar uma interação ou combo: são as rulings
oficiais da Wizards.

IMPORTANTE: os preços do Scryfall são em USD e a documentação avisa que ficam
"perigosamente desatualizados" após 24h. Use-os como filtro grossero
(ordenar candidatos por preço) e confirme o valor final na LigaMagic.
""".strip()

def _auth() -> StaticTokenVerifier | None:
    """Token Bearer do endpoint HTTP (no stdio não há rede, logo não há token)."""
    cfg = default_settings()
    token = cfg.mcp_token
    if not token:
        return None
    return StaticTokenVerifier(
        tokens={token: {"client_id": "scryfall-bulk", "scopes": ["scryfall:use"]}},
        required_scopes=["scryfall:use"],
    )


mcp = FastMCP(
    name="scryfall-bulk",
    instructions=INSTRUCTIONS,
    auth=_auth(),
)

_state: dict[str, Any] = {"store": None, "lock": threading.Lock()}

def _store(cfg: Settings) -> Store:
    store = _state.get("store")
    if store is None:
        with _state["lock"]:
            store = _state.get("store")
            if store is None:
                store = Store(cfg.db_path)
                _state["store"] = store
    return store


def _ensure_snapshot(cfg: Settings) -> Store:
    """Garante um snapshot utilizável; revalida se estiver velho (1x/dia)."""
    store = _store(cfg)
    if not store.exists():
        log.info("sem índice local; baixando snapshot do Scryfall (1x)...")
        sync(cfg)
        store.invalidate()
        return store
    snap = store.snapshot()
    age = snap.get("age_hours")
    stale = age is None or age > cfg.max_age_h
    if stale and cfg.autosync:
        log.info("snapshot com %s h; revalidando...", age)
        try:
            sync(cfg)
            store.invalidate()
        except Exception as exc:  # noqa: BLE001 - rede pode falhar; serve o cache velho
            log.warning("revalidação falhou (%s); usando cache existente", exc)
    return store


# ---------------------------------------------------------------------- tools
@mcp.tool
def scryfall_search_cards(query: str, limit: int = 10) -> list[dict[str, Any]]:
    """Busca cartas por nome no índice local do Scryfall (sem chamar o site).

    Args:
        query: Nome da carta, em inglês ou português. Ex.: "Mishra, Eminent One",
            "Mishra eminente", "Scar", "Sol Ring".
        limit: Máximo de resultados (padrão 10).

    Returns:
        Lista de cartas com nome, mana, tipos, preço USD, formatos legais e
        impressão mais barata. `formats` inclui "commander" quando a carta é
        legal em Commander.
    """
    cfg = default_settings()
    store = _ensure_snapshot(cfg)
    results = store.search(query, limit=limit)
    if not results:
        return []
    return results


@mcp.tool
def scryfall_get_card(name: str, edition: str | None = None) -> dict[str, Any] | None:
    """Ficha completa de uma carta a partir do índice local do Scryfall.

    Args:
        name: Nome da carta em inglês ou português.
        edition: Sigla da edição para filtrar as impressões. Ex.: "one", "dsk".

    Returns:
        Mana, tipo, texto Oracle, identidade de cor, legalidades por formato,
        preços USD/EUR, traduções do nome e a lista de impressões. None se a
        carta não existir.
    """
    cfg = default_settings()
    store = _ensure_snapshot(cfg)
    return store.card_detail(name, edition=edition)


@mcp.tool
def scryfall_rulings(name: str, limit: int = 20) -> list[dict[str, Any]]:
    """Rulings oficiais de uma carta (para conferir regra antes de afirmar combo).

    Args:
        name: Nome da carta em inglês ou português.
        limit: Máximo de rulings (padrão 20).

    Returns:
        Lista de rulings com fonte, data e texto.
    """
    cfg = default_settings()
    store = _ensure_snapshot(cfg)
    return store.rulings(name, limit=limit)


@mcp.tool
def scryfall_bulk_status() -> dict[str, Any]:
    """Estado do snapshot local: idade, cobertura e origem dos dados."""
    cfg = default_settings()
    store = _ensure_snapshot(cfg)
    snap = store.stats()
    snap["db_path"] = str(cfg.db_path)
    snap["source"] = "https://scryfall.com/docs/api/bulk-data"
    snap["note"] = (
        "Preços em USD, atualizados 1x/dia pelo Scryfall. "
        "Use como filtro; confirme o valor final na LigaMagic."
    )
    return snap


# ---------------------------------------------------------------------- main
@mcp.custom_route("/healthz", methods=["GET"])
async def healthz(request) -> JSONResponse:
    """Health check do servidor — sem autenticação (usado pelos probes do k8s)."""
    cfg = default_settings()
    store = _state.get("store")
    snap: dict[str, Any] = {"rows": None}
    if store is not None:
        snap = store.stats()
    else:
        # Abre o índice (read-only) para o healthz mostrar a cobertura real.
        try:
            snap = _store(cfg).stats()
        except Exception:  # noqa: BLE001 - o healthz nunca deve derrubar o pod
            pass
    return JSONResponse(
        {
            "status": "ok",
            "service": "scryfall-bulk",
            "db_path": str(cfg.db_path),
            "snapshot": snap,
        }
    )


def main() -> None:
    cfg = default_settings()
    cfg.ensure_dirs()
    if cfg.mcp_transport == "stdio":
        mcp.run(transport="stdio")
        return
    if not cfg.mcp_token:
        log.warning(
            "MCP_TOKEN não configurado: o endpoint HTTP fica ABERTO (sem token). "
            "Defina MCP_TOKEN antes de expor o servidor."
        )
    log.info(
        "scryfall-bulk no ar | path=%s | hosts=%s | db=%s",
        cfg.mcp_path,
        cfg.allowed_hosts,
        cfg.db_path,
    )
    mcp.run(
        transport="http",
        host=cfg.mcp_host,
        port=cfg.mcp_port,
        path=cfg.mcp_path,
        allowed_hosts=cfg.allowed_hosts,
        allowed_origins=cfg.allowed_hosts,
        log_level=os.environ.get("LOG_LEVEL", "info").lower(),
    )


if __name__ == "__main__":
    main()
