"""Schema do índice local (SQLite) construído a partir dos bulk files."""

from __future__ import annotations

SCHEMA_VERSION = 4

DDL = """
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

-- Uma linha por carta distinta (oracle_id). Dados de jogo + a impressão
-- "reconhecível" escolhida pelo Scryfall (a mais atual).
CREATE TABLE IF NOT EXISTS card (
    oracle_id        TEXT PRIMARY KEY,
    id               TEXT NOT NULL,
    name             TEXT NOT NULL,
    name_norm        TEXT NOT NULL,
    mana_cost        TEXT,
    cmc              REAL,
    type_line        TEXT,
    oracle_text      TEXT,
    power            TEXT,
    toughness        TEXT,
    colors           TEXT,
    color_identity   TEXT,
    keywords         TEXT,
    legalities       TEXT,
    edhrec_rank      INTEGER,
    penny_rank       INTEGER,
    rarity           TEXT,
    set_code         TEXT,
    collector_number TEXT,
    lang             TEXT,
    released_at      TEXT,
    layout           TEXT,
    face_name        TEXT,
    image_uri        TEXT,
    prices           TEXT,
    reserved         INTEGER DEFAULT 0,
    game_changer     INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_card_name ON card(name_norm);
CREATE INDEX IF NOT EXISTS idx_card_edhrec ON card(edhrec_rank);

-- Uma linha por impressão (paper printing) de uma carta.
CREATE TABLE IF NOT EXISTS printing (
    id               TEXT PRIMARY KEY,
    oracle_id        TEXT NOT NULL,
    name             TEXT NOT NULL,
    name_norm        TEXT NOT NULL,
    lang             TEXT,
    set_code         TEXT,
    set_name         TEXT,
    set_type         TEXT,
    collector_number TEXT,
    released_at      TEXT,
    rarity           TEXT,
    promo            INTEGER DEFAULT 0,
    foil             INTEGER DEFAULT 1,
    nonfoil          INTEGER DEFAULT 1,
    digital          INTEGER DEFAULT 0,
    layout           TEXT,
    face_name        TEXT,
    mana_cost        TEXT,
    cmc              REAL,
    type_line        TEXT,
    oracle_text      TEXT,
    colors           TEXT,
    color_identity   TEXT,
    power            TEXT,
    toughness        TEXT,
    legalities       TEXT,
    prices           TEXT,
    usd              REAL,
    eur              REAL,
    image_uri        TEXT,
    edhrec_rank      INTEGER,
    booster          INTEGER
);
CREATE INDEX IF NOT EXISTS idx_printing_oracle ON printing(oracle_id);
CREATE INDEX IF NOT EXISTS idx_printing_name ON printing(name_norm);
CREATE INDEX IF NOT EXISTS idx_printing_set ON printing(set_code);
CREATE INDEX IF NOT EXISTS idx_printing_usd ON printing(usd);
CREATE INDEX IF NOT EXISTS idx_printing_oracle_usd ON printing(oracle_id, usd);

-- Traduções: nome impresso em outro idioma, ligado ao oracle_id.
-- `name` = nome traduzido (printed_name); `en_name` = nome em inglês.
CREATE TABLE IF NOT EXISTS translation (
    oracle_id        TEXT NOT NULL,
    lang             TEXT NOT NULL,
    name             TEXT NOT NULL,
    name_norm        TEXT NOT NULL,
    en_name          TEXT,
    printed_name     TEXT,
    printed_type_line TEXT,
    printed_text     TEXT,
    set_code         TEXT,
    collector_number TEXT,
    PRIMARY KEY (oracle_id, lang, name)
);
CREATE INDEX IF NOT EXISTS idx_translation_name ON translation(name_norm);
CREATE INDEX IF NOT EXISTS idx_translation_lang ON translation(lang);

-- Rulings oficiais (para conferir regra antes de afirmar interação).
CREATE TABLE IF NOT EXISTS ruling (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    oracle_id    TEXT NOT NULL,
    source       TEXT,
    published_at TEXT,
    comment      TEXT
);
CREATE INDEX IF NOT EXISTS idx_ruling_oracle ON ruling(oracle_id);

-- Tags do Tagger (flavor/fun tags) — opcional.
CREATE TABLE IF NOT EXISTS oracle_tag (
    oracle_id TEXT NOT NULL,
    tag       TEXT NOT NULL,
    PRIMARY KEY (oracle_id, tag)
);
"""
