"""Testes da normalização e da busca (sem rede; exigem o índice local)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from scryfall_bulk.normalize import norm_name, strip_accents
from scryfall_bulk.store import Store

DB = Path(os.environ.get("SCYFALL_BULK_DB", Path.home() / ".cache" / "scryfall-bulk" / "scryfall.sqlite3"))

pytestmark = pytest.mark.skipif(
    not DB.exists(), reason=f"sem índice local em {DB} (rode scryfall-bulk-sync)"
)


@pytest.fixture(scope="module")
def store():
    s = Store(DB)
    yield s
    s.close()


def test_norm_name():
    assert norm_name("Mishra, Eminent One") == "mishra eminent one"
    assert norm_name("Urza's Saga") == "urza s saga"
    assert norm_name("Tempestade do Eco") == "tempestade do eco"
    assert strip_accents("Raivoso Phyrexiano") == "raivoso phyrexiano"


def test_busca_exata(store):
    res = store.search("Sol Ring", limit=1)
    assert res and res[0]["name"] == "Sol Ring"
    assert res[0]["score"] == 100.0


def test_busca_ignora_caixa_e_acentos(store):
    res = store.search("SOL RING", limit=1)
    assert res and res[0]["name"] == "Sol Ring"


def test_busca_traducao(store):
    res = store.search("Ursos Cinzentos", limit=1)
    assert res and res[0]["name"] == "Grizzly Bears"
    assert res[0]["matched_lang"] == "pt"


def test_busca_fuzzy(store):
    res = store.search("Soll Rimg", limit=1)
    assert res and res[0]["name"] == "Sol Ring"


def test_preco_mais_barato(store):
    detail = store.card_detail("Scar")
    assert detail is not None
    cheapest = detail["cheapest_printing"]
    assert cheapest["usd"] is not None
    assert cheapest["set_code"]


def test_legalidade_commander(store):
    detail = store.card_detail("Mishra, Eminent One")
    assert detail["commander_legal"] is True
    assert "commander" in detail["formats"]


def test_ficha_desconhecida(store):
    assert store.card_detail("Carta Que Nao Existe Zzz") is None
