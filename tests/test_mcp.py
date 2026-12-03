"""Testes do servidor MCP (in-process) contra o índice local real.

Requer um snapshot válido. Se não houver, os testes são pulados.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
import pytest_asyncio
from fastmcp import Client

from scryfall_bulk.server import mcp

DB = Path(os.environ.get("SCYFALL_BULK_DB", Path.home() / ".cache" / "scryfall-bulk" / "scryfall.sqlite3"))

pytestmark = pytest.mark.skipif(
    not DB.exists(), reason=f"sem índice local em {DB} (rode scryfall-bulk-sync)"
)


@pytest_asyncio.fixture
async def client():
    async with Client(mcp) as c:
        yield c


async def test_busca_por_nome_ingles(client):
    result = await client.call_tool("scryfall_search_cards", {"query": "Mishra, Eminent One"})
    data = result.structured_content["result"]
    assert data
    assert data[0]["name"] == "Mishra, Eminent One"
    assert data[0]["commander_legal"] is True
    assert data[0]["price_usd"] is not None


async def test_busca_por_nome_portugues(client):
    result = await client.call_tool("scryfall_search_cards", {"query": "Tempestade do Eco"})
    data = result.structured_content["result"]
    assert data
    assert data[0]["name"] == "Echo Storm"
    assert data[0]["matched_lang"] == "pt"


async def test_ficha_completa(client):
    result = await client.call_tool("scryfall_get_card", {"name": "Scar"})
    data = result.structured_content["result"]
    assert data["name"] == "Scar"
    assert data["mana_cost"] == "{B/R}"
    assert data["commander_legal"] is True
    assert data["printings"]
    assert data["oracle_text"]


async def test_rulings(client):
    result = await client.call_tool("scryfall_rulings", {"name": "Sol Ring"})
    data = result.structured_content["result"]
    assert isinstance(data, list)


async def test_status(client):
    result = await client.call_tool("scryfall_bulk_status", {})
    data = result.structured_content
    if "result" in data:
        data = data["result"]
    assert data["synced_at"]
    assert data["rows"]["card"] > 30000
