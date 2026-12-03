"""Audita uma decklist usando só o índice local do Scryfall (zero chamadas à API).

É o passo "filtro por USD" do /mtg: corta candidatos, checa legalidade em
Commander e aponta as cartas que ainda precisam de preço na LigaMagic.

Uso:
    python scripts/deck_audit.py "C:\\mtgdecks\\Mishra-Eminent-One-Commander10\\Mishra-Eminent-One-Commander10.txt"
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from scryfall_bulk.store import Store

DB = Path.home() / ".cache" / "scryfall-bulk" / "scryfall.sqlite3"
BASIC_LANDS = {
    "plains", "island", "swamp", "mountain", "forest",
    "waste", "exile",
}


def parse_deck(path: Path) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    """-> (comandante, [(qtd, nome)])"""
    commander: list[tuple[int, str]] = []
    main: list[tuple[int, str]] = []
    section = None
    for raw in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = raw.strip()
        if not line:
            continue
        low = line.lower()
        if low in {"commander", "deck", "sideboard", "maybeboard"}:
            section = low
            continue
        m = re.match(r"^(\d+)\s+(.+?)(?:\s+\([^)]*\))?\s*$", line)
        if not m:
            continue
        qty, name = int(m.group(1)), m.group(2).strip()
        if section == "commander":
            commander.append((qty, name))
        elif section in {"deck", "sideboard", None}:
            main.append((qty, name))
    return commander, main


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    path = Path(sys.argv[1])
    store = Store(DB)
    commander, main_cards = parse_deck(path)

    print(f"decklist: {path}")
    print(f"cartas: {sum(q for q, _ in main_cards)} | comandante: {len(commander)}\n")

    total_usd = 0.0
    total_usd_cmd = 0.0
    problems: list[str] = []
    rows: list[tuple[str, str, float | None, str | None, bool]] = []

    for qty, name in commander:
        res = store.search(name, limit=1)
        if not res:
            problems.append(f"comandante não encontrado: {name}")
            continue
        c = res[0]
        usd = c.get("price_usd")
        total_usd_cmd += (usd or 0) * qty
        rows.append((name, c["name"], usd, (c.get("cheapest_printing") or {}).get("set_code"), c["commander_legal"]))
        if not c["commander_legal"]:
            problems.append(f"comandante NÃO é legal em Commander: {name}")

    for qty, name in main_cards:
        if name.lower() in BASIC_LANDS:
            continue
        res = store.search(name, limit=1)
        if not res:
            problems.append(f"carta não encontrada: {name}")
            rows.append((name, "?", None, None, False))
            continue
        c = res[0]
        if c["name"].lower() != name.lower():
            rows.append((name, c["name"], c.get("price_usd"), (c.get("cheapest_printing") or {}).get("set_code"), c["commander_legal"]))
        else:
            rows.append((name, c["name"], c.get("price_usd"), (c.get("cheapest_printing") or {}).get("set_code"), c["commander_legal"]))
        usd = c.get("price_usd")
        total_usd += (usd or 0) * qty
        if not c["commander_legal"]:
            problems.append(f"não legal em Commander: {c['name']}")
        if usd is None:
            problems.append(f"sem preço USD no Scryfall: {c['name']}")

    print(f"{'nome na lista':38} {'resolvida':30} {'USD':>8}  {'edição':6} cmdr")
    print("-" * 96)
    for orig, real, usd, set_code, legal in rows:
        mark = "" if real.lower() == orig.lower() else "  <- resolvida"
        flag = "ok" if legal else "NAO"
        print(f"{orig[:37]:38} {real[:29]:30} {('' if usd is None else f'{usd:.2f}'):>8}  "
              f"{(set_code or '-'):6} {flag}{mark}")

    print("-" * 96)
    print(f"total USD (não-comandantes, c/ terrenos básicos fora): US$ {total_usd:.2f}")
    print(f"total USD (comandante):                            US$ {total_usd_cmd:.2f}")
    if problems:
        print("\npendências:")
        for p in problems:
            print(f"  - {p}")
    else:
        print("\nnenhum problema de legalidade ou cobertura.")


if __name__ == "__main__":
    main()
