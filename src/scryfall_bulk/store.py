"""Consultas ao índice local dos bulk data do Scryfall."""

from __future__ import annotations

import difflib
import json
import sqlite3
import time
from pathlib import Path
from typing import Any

from .normalize import norm_name, strip_accents
from .schema import SCHEMA_VERSION


def _loads(raw: str | None) -> Any:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def _price(prices: dict[str, Any] | None, key: str) -> float | None:
    if not prices:
        return None
    value = prices.get(key)
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


class Store:
    """Leitura do índice SQLite. Sem rede, sem estado."""

    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)
        self._conn: sqlite3.Connection | None = None
        self._names_cache: dict[str, str] | None = None
        self._query_cache: dict[tuple[str, int, str | None], list[dict[str, Any]]] = {}

    # -------------------------------------------------------------- infra
    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            if not self.db_path.exists():
                raise FileNotFoundError(
                    f"índice Scryfall não encontrado em {self.db_path}. Rode: scryfall-bulk-sync"
                )
            conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            self._conn = conn
        return self._conn

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def exists(self) -> bool:
        return self.db_path.exists()

    # ---------------------------------------------------------- snapshot
    def snapshot(self) -> dict[str, Any]:
        row = self.conn.execute("SELECT value FROM meta WHERE key = 'snapshot'").fetchone()
        payload = _loads(row["value"]) if row else None
        if payload is None:
            return {"synced_at": None, "age_hours": None, "files": {}, "counts": {}}
        synced_at = payload.get("synced_at")
        age_hours = None
        if synced_at:
            try:
                ts = time.mktime(time.strptime(synced_at, "%Y-%m-%dT%H:%M:%S"))
                age_hours = round((time.time() - ts) / 3600.0, 2)
            except ValueError:
                age_hours = None
        return {
            "synced_at": synced_at,
            "age_hours": age_hours,
            "schema_version": payload.get("schema_version"),
            "files": payload.get("files", {}),
            "counts": payload.get("counts", {}),
            "listing": payload.get("listing", []),
        }

    def stats(self) -> dict[str, Any]:
        snap = self.snapshot()
        counts = {}
        for table in ("card", "printing", "translation", "ruling", "oracle_tag"):
            try:
                counts[table] = self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            except sqlite3.Error:
                counts[table] = 0
        snap["rows"] = counts
        return snap

    # ------------------------------------------------------------ busca
    def _exact_map(self) -> dict[str, str]:
        """Mapa nome normalizado -> oracle_id (39k entradas, carregado 1x)."""
        if self._names_cache is None:
            self._names_cache = {
                r["name_norm"]: r["oracle_id"]
                for r in self.conn.execute("SELECT name_norm, oracle_id FROM card")
            }
        return self._names_cache

    def invalidate(self) -> None:
        self._names_cache = None
        self._query_cache.clear()

    def _resolve_oracle_id(self, query: str) -> str | None:
        q = norm_name(query)
        row = self.conn.execute(
            "SELECT oracle_id FROM card WHERE name_norm = ? LIMIT 1", (q,)
        ).fetchone()
        if row:
            return row["oracle_id"]
        row = self.conn.execute(
            "SELECT oracle_id FROM translation WHERE name_norm = ? LIMIT 1", (q,)
        ).fetchone()
        if row:
            return row["oracle_id"]
        row = self.conn.execute(
            "SELECT oracle_id FROM printing WHERE name_norm = ? LIMIT 1", (q,)
        ).fetchone()
        return row["oracle_id"] if row else None

    def search(self, query: str, limit: int = 10, lang: str | None = None) -> list[dict[str, Any]]:
        """Busca por nome (inglês ou traduzido) com ranqueamento por relevância.

        Estratégia (do mais forte ao mais fraco), interrompida assim que há
        resultados bons: exato EN -> exato traduzido -> prefixo -> todos os
        tokens como prefixo -> contém -> distância de edição (difícil e lento,
        só quando nada mais funcionou).
        """
        q = norm_name(query)
        if not q:
            return []
        limit = max(1, min(int(limit), 50))
        cache_key = (q, limit, lang)
        cached = self._query_cache.get(cache_key)
        if cached is not None:
            return cached

        scored: dict[str, tuple[float, str]] = {}
        match_lang: dict[str, str] = {}

        def add(oracle_id: str, score: float, label: str, lang: str | None = None) -> None:
            prev = scored.get(oracle_id)
            if prev is None or score > prev[0]:
                scored[oracle_id] = (score, label)
                if lang:
                    match_lang[oracle_id] = lang

        # 1. nome exato em inglês (O(1), mapa em memória)
        exact = self._exact_map().get(q)
        if exact:
            add(exact, 100.0, q)

        # 2. nome exato traduzido ("Tempestade do Eco" -> "Echo Storm")
        for r in self.conn.execute(
            "SELECT oracle_id, name, lang FROM translation WHERE name_norm = ?", (q,)
        ):
            add(r["oracle_id"], 95.0, r["name"], r["lang"])

        # 3. prefixo (range scan no índice: `LIKE 'x%'` não usa índice porque a
        #    collation é BINARY e o LIKE do SQLite é case-insensitive)
        if len(scored) < limit:
            for r in self.conn.execute(
                "SELECT oracle_id, name FROM card WHERE name_norm >= ? AND name_norm < ? LIMIT 50",
                (q, q + "\uffff"),
            ):
                add(r["oracle_id"], 80.0, r["name"])

        # 4. todos os tokens como prefixo (ex.: "eminent mishra" -> "Mishra, Eminent One")
        parts = [p for p in q.split(" ") if p]
        if len(parts) > 1 and len(scored) < limit:
            clause = " AND ".join(["(name_norm >= ? AND name_norm < ?)"] * len(parts))
            params: list[Any] = []
            for p in parts:
                params.extend([p, p + "\uffff"])
            for r in self.conn.execute(
                f"SELECT oracle_id, name FROM card WHERE {clause} LIMIT 50", params
            ):
                add(r["oracle_id"], 70.0, r["name"])

        # 5. contém (varredura; só quando ainda falta resultado)
        if len(scored) < limit:
            for r in self.conn.execute(
                "SELECT oracle_id, name FROM card WHERE name_norm LIKE ? LIMIT 50", ("%" + q + "%",)
            ):
                add(r["oracle_id"], 50.0, r["name"])
            for r in self.conn.execute(
                "SELECT oracle_id, name, lang FROM translation WHERE name_norm LIKE ? LIMIT 50",
                ("%" + q + "%",),
            ):
                add(r["oracle_id"], 45.0, r["name"], r["lang"])

        # 6. distância de edição — cara (O(n) sobre 39k nomes), último recurso
        if not scored:
            names = list(self._exact_map().keys())
            for close in difflib.get_close_matches(q, names, n=limit, cutoff=0.78):
                oid = self._exact_map().get(close)
                if oid:
                    add(oid, 30.0, close)

        # Monta a ficha só dos melhores candidatos: construir para todos os
        # prefixos casados ("divine" -> centenas de cartas) é o gargalo.
        ordered = sorted(scored.items(), key=lambda kv: (-kv[1][0], kv[1][1]))[:limit]
        results = []
        for oid, (score, label) in ordered:
            summary = self.card_summary(oid, score)
            if summary is None:
                continue
            summary["matched_name"] = label
            if oid in match_lang:
                summary["matched_lang"] = match_lang[oid]
            results.append(summary)
        if lang:
            results = [r for r in results if r.get("lang") == lang or r.get("matched_lang") == lang]
        results.sort(key=lambda r: (-r["score"], r.get("name", "")))
        results = results[:limit]
        self._query_cache[cache_key] = results
        return results

    # --------------------------------------------------------- ficha
    def card_summary(self, oracle_id: str, score: float = 0.0) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM card WHERE oracle_id = ?", (oracle_id,)).fetchone()
        if row is None:
            return None
        legalities = _loads(row["legalities"]) or {}
        prices = _loads(row["prices"]) or {}
        cheapest = self.cheapest_printing(oracle_id)
        return {
            "oracle_id": oracle_id,
            "name": row["name"],
            "score": score,
            "mana_cost": row["mana_cost"],
            "cmc": row["cmc"],
            "type_line": row["type_line"],
            "color_identity": (row["color_identity"] or "").split(",") if row["color_identity"] else [],
            "set_code": row["set_code"],
            "rarity": row["rarity"],
            "lang": row["lang"],
            "released_at": row["released_at"],
            "formats": sorted(k for k, v in legalities.items() if v == "legal"),
            "commander_legal": legalities.get("commander") == "legal",
            "usosd": _price(prices, "usd"),
            "price_usd": cheapest.get("usd") if cheapest else None,
            "price_usd_foil": cheapest.get("usd_foil") if cheapest else None,
            "price_eur": cheapest.get("eur") if cheapest else None,
            "cheapest_printing": cheapest,
            "edition_count": self.conn.execute(
                "SELECT COUNT(*) FROM printing WHERE oracle_id = ?", (oracle_id,)
            ).fetchone()[0],
            "image_uri": row["image_uri"],
            "scryfall_uri": f"https://scryfall.com/card/{oracle_id[:8]}",
        }

    def cheapest_printing(
        self, oracle_id: str, include_promo: bool = False, currency: str = "usd"
    ) -> dict[str, Any] | None:
        """Impressão mais barata (USD/EUR) de uma carta, com a edição de origem."""
        col = "usd" if currency == "usd" else "eur"
        sql = f"SELECT * FROM printing WHERE oracle_id = ? AND {col} IS NOT NULL"
        params: list[Any] = [oracle_id]
        if not include_promo:
            sql += " AND promo = 0"
        sql += f" ORDER BY {col} ASC LIMIT 1"
        r = self.conn.execute(sql, params).fetchone()
        if r is None:
            return None
        prices = _loads(r["prices"]) or {}
        return {
            "usd": r["usd"],
            "usd_foil": _price(prices, "usd_foil"),
            "eur": r["eur"],
            "eur_foil": _price(prices, "eur_foil"),
            "set_code": r["set_code"],
            "set_name": r["set_name"],
            "collector_number": r["collector_number"],
            "rarity": r["rarity"],
            "promo": bool(r["promo"]),
            "id": r["id"],
            "lang": r["lang"],
        }

    def printings(self, oracle_id: str, limit: int = 25) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM printing WHERE oracle_id = ? ORDER BY released_at DESC, set_code LIMIT ?",
            (oracle_id, limit),
        ).fetchall()
        out = []
        for r in rows:
            prices = _loads(r["prices"]) or {}
            legalities = _loads(r["legalities"]) or {}
            out.append(
                {
                    "id": r["id"],
                    "name": r["name"],
                    "set_code": r["set_code"],
                    "set_name": r["set_name"],
                    "set_type": r["set_type"],
                    "collector_number": r["collector_number"],
                    "released_at": r["released_at"],
                    "rarity": r["rarity"],
                    "lang": r["lang"],
                    "promo": bool(r["promo"]),
                    "usd": _price(prices, "usd"),
                    "usd_foil": _price(prices, "usd_foil"),
                    "eur": _price(prices, "eur"),
                    "eur_foil": _price(prices, "eur_foil"),
                    "commander_legal": legalities.get("commander") == "legal",
                    "image_uri": r["image_uri"],
                    "scryfall_uri": f"https://scryfall.com/card/{r['id'][:8]}",
                }
            )
        return out

    def card_detail(self, query: str, edition: str | None = None) -> dict[str, Any] | None:
        """Ficha completa de uma carta: jogo, legalidades, preços e impressões."""
        oracle_id = self._resolve_oracle_id(query)
        if oracle_id is None:
            return None
        row = self.conn.execute("SELECT * FROM card WHERE oracle_id = ?", (oracle_id,)).fetchone()
        if row is None:
            return None
        legalities = _loads(row["legalities"]) or {}
        prices = _loads(row["prices"]) or {}
        translations = [
            {"lang": t["lang"], "name": t["name"], "en_name": t["en_name"], "set_code": t["set_code"]}
            for t in self.conn.execute(
                "SELECT lang, name, en_name, set_code FROM translation WHERE oracle_id = ?", (oracle_id,)
            )
        ]
        detail = {
            "oracle_id": oracle_id,
            "name": row["name"],
            "mana_cost": row["mana_cost"],
            "cmc": row["cmc"],
            "type_line": row["type_line"],
            "oracle_text": row["oracle_text"],
            "power": row["power"],
            "toughness": row["toughness"],
            "colors": (row["colors"] or "").split(",") if row["colors"] else [],
            "color_identity": (row["color_identity"] or "").split(",") if row["color_identity"] else [],
            "keywords": (row["keywords"] or "").split(",") if row["keywords"] else [],
            "formats": sorted(k for k, v in legalities.items() if v == "legal"),
            "legalities": legalities,
            "commander_legal": legalities.get("commander") == "legal",
            "edhrec_rank": row["edhrec_rank"],
            "penny_rank": row["penny_rank"],
            "rarity": row["rarity"],
            "set_code": row["set_code"],
            "collector_number": row["collector_number"],
            "lang": row["lang"],
            "released_at": row["released_at"],
            "layout": row["layout"],
            "face_name": row["face_name"],
            "image_uri": row["image_uri"],
            "scryfall_uri": f"https://scryfall.com/card/{oracle_id[:8]}",
            "translations": translations,
            "price_usd": _price(prices, "usd"),
            "price_usd_foil": _price(prices, "usd_foil"),
            "price_eur": _price(prices, "eur"),
            "price_tix": _price(prices, "tix"),
            "cheapest_printing": self.cheapest_printing(oracle_id),
            "printings": self.printings(oracle_id),
        }
        if edition:
            wanted = edition.strip().lower()
            detail["printings"] = [
                p for p in detail["printings"] if (p["set_code"] or "").lower() == wanted
            ] or detail["printings"]
            detail["requested_edition"] = edition
        return detail

    def rulings(self, query: str, limit: int = 20) -> list[dict[str, Any]]:
        oracle_id = self._resolve_oracle_id(query)
        if oracle_id is None:
            return []
        rows = self.conn.execute(
            "SELECT source, published_at, comment FROM ruling WHERE oracle_id = ? "
            "ORDER BY published_at DESC LIMIT ?",
            (oracle_id, limit),
        ).fetchall()
        return [dict(r) for r in rows]

    def tags(self, query: str, limit: int = 20) -> list[str]:
        oracle_id = self._resolve_oracle_id(query)
        if oracle_id is None:
            return []
        return [
            r["tag"]
            for r in self.conn.execute(
                "SELECT tag FROM oracle_tag WHERE oracle_id = ? LIMIT ?", (oracle_id, limit)
            )
        ]

    def translations_index(self, lang: str = "pt", limit: int = 200) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT t.name AS pt_name, c.name AS en_name, c.oracle_id FROM translation t "
            "JOIN card c ON c.oracle_id = t.oracle_id WHERE t.lang = ? LIMIT ?",
            (lang, limit),
        ).fetchall()
        return [dict(r) for r in rows]
