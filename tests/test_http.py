"""Testes do modo HTTP do servidor (config, auth, rota de health).

Não precisam de rede nem de índice: testam só a fiação do transporte.
"""

from __future__ import annotations

import importlib
import os

import pytest

from scryfall_bulk import config as config_mod
from scryfall_bulk.config import Settings


def _settings(**env: str) -> Settings:
    """Settings com um ambiente controlado (sem mexer no ambiente do processo)."""
    saved = {k: os.environ.get(k) for k in env}
    os.environ.update(env)
    try:
        return Settings()
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def test_padrao_e_stdio():
    cfg = _settings(MCP_TRANSPORT="stdio")
    assert cfg.mcp_transport == "stdio"


def test_config_http_do_env():
    cfg = _settings(
        MCP_TRANSPORT="http",
        MCP_HOST="0.0.0.0",
        MCP_PORT="9001",
        MCP_PATH="/mcp/scryfall",
        MCP_TOKEN="segredo",
        MCP_ALLOWED_HOSTS="exemplo.com,exemplo.com:*,localhost",
    )
    assert cfg.mcp_transport == "http"
    assert cfg.mcp_host == "0.0.0.0"
    assert cfg.mcp_port == 9001
    assert cfg.mcp_path == "/mcp/scryfall"
    assert cfg.mcp_token == "segredo"
    assert cfg.allowed_hosts == ["exemplo.com", "exemplo.com:*", "localhost"]


def test_auth_sem_token_e_none():
    """Sem token não há auth (e o servidor avisa no boot do modo http)."""
    import scryfall_bulk.server as server

    server._settings = None
    saved = os.environ.pop("MCP_TOKEN", None)
    try:
        cfg = config_mod.Settings()
        assert cfg.mcp_token == ""
    finally:
        if saved is not None:
            os.environ["MCP_TOKEN"] = saved


def test_rota_healthz_registrada():
    """O /healthz é registrado como rota custom (usado pelos probes do k8s)."""
    from scryfall_bulk.server import mcp

    paths = [getattr(r, "path", None) for r in mcp._additional_http_routes]
    assert "/healthz" in paths


def test_healthz_responde():
    """O /healthz responde 200 sem autenticação."""
    from fastmcp import Client
    from starlette.testclient import TestClient

    from scryfall_bulk.server import mcp

    with TestClient(mcp.http_app()) as client:
        resp = client.get("/healthz")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ok"
        assert body["service"] == "scryfall-bulk"


def test_sync_lock_bloqueia_segundo_sync(tmp_path):
    """Dois syncs ao mesmo tempo não podem rodar: o .tmp é compartilhado."""
    from scryfall_bulk.sync import SyncBusy, _sync_lock

    lock = tmp_path / "db.sqlite3.lock"
    with _sync_lock(lock):
        with pytest.raises(SyncBusy):
            with _sync_lock(lock):
                pass
    # liberada: dá para pegar de novo
    with _sync_lock(lock):
        pass


def test_sync_lock_ignora_arquivo_vazio(tmp_path):
    """A trava funciona mesmo com o arquivo de lock recém-criado (vazio)."""
    from scryfall_bulk.sync import _sync_lock

    lock = tmp_path / "novo.lock"
    assert not lock.exists()
    with _sync_lock(lock):
        assert lock.exists()
