"""Benchmark: resolve todas as cartas das listas em C:\\mtgdecks pelo índice local.

Compara tempo e qualidade da resolução local contra o que custaria chamar a
API do Scryfall (2 req/s em /cards/named).
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

from scryfall_bulk.store import Store

DB = Path.home() / ".cache" / "scryfall-bulk" / "scryfall.sqlite3"
DECKS = Path(r"C:\mtgdecks")

HEADER = re.compile(r"^(Commanders|Creatures|Artifacts|Enchantments|Instants|Sorceries|Planeswalkers|Lands|Sideboard|Maybeboard)\b", re.I)


def card_names_from(path: Path) -> list[str]:
    """Extrai os nomes de carta de uma decklist no formato moxfield."""
    names: list[str] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or HEADER.match(line):
            continue
        # "1 Sol Ring (ONE) 123" -> "Sol Ring"
        m = re.match(r"^(\d+)\s+(.+?)(?:\s+\(([^)]+)\))?(?:\s+\S*)?$", line)
        if not m:
            continue
        names.append(m.group(2).strip())
    return names


def main() -> None:
    store = Store(DB)
    print("STATUS:", json.dumps(store.stats(), ensure_ascii=False, indent=2)[:600])

    files = sorted(DECKS.rglob("*.txt"))
    all_names: list[str] = []
    for f in files:
        all_names.extend(card_names_from(f))
    unique = sorted(set(all_names))
    print(f"\nlistas: {len(files)} | cartas (com repetição): {len(all_names)} | únicas: {len(unique)}")

    t0 = time.perf_counter()
    hits, misses = [], []
    for name in unique:
        t = time.perf_counter()
        res = store.search(name, limit=1)
        dt = (time.perf_counter() - t) * 1000
        if res and res[0]["score"] >= 80:
            hits.append((name, res[0], dt))
        else:
            misses.append((name, res[0]["name"] if res else None, dt))
    total = time.perf_counter() - t0

    print(f"\nresolução local: {len(hits)}/{len(unique)} cartas em {total:.2f}s "
          f"({total / max(1, len(unique)) * 1000:.1f} ms/carta, incl. fuzzy)")
    print(f"não resolvidas com score>=80: {len(misses)}")
    for name, guess, dt in misses[:20]:
        print(f"   - {name!r} -> {guess!r}")

    slowest = sorted(hits, key=lambda h: -h[2])[:5]
    print("\nmais lentas:")
    for name, r, dt in slowest:
        print(f"   {dt:7.1f} ms  {name}")

    # custo equivalente na API
    print(f"\nSe fosse pela API (/cards/named = 2 req/s): "
          f"{len(unique) / 2:.0f}s de espera mínima, "
          f"~{len(unique)} requisições (e risco de 429).")

    # amostra de resultado
    print("\namostra:")
    for name, r, dt in hits[:5]:
        cp = r.get("cheapest_printing") or {}
        print(f"   {name!r} -> {r['name']} | {r['mana_cost']} | "
              f"USD {r.get('price_usd')} | {cp.get('set_code')} | "
              f"cmdr={r['commander_legal']} | {dt:.1f} ms")


if __name__ == "__main__":
    main()
