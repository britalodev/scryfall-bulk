"""Registra (ou remove) o servidor MCP do Scryfall Bulk no opencode.

Uso:
    python scripts/register_opencode.py --url http://mcp-scryfall.britalodev.com/mcp --token SEU_TOKEN
    python scripts/register_opencode.py --remove
    python scripts/register_opencode.py --show
"""

from __future__ import annotations

import argparse
import json
import pathlib
import shutil
import sys

CANDIDATES = [
    pathlib.Path.home() / ".config" / "opencode" / "opencode.json",
    pathlib.Path.home() / ".opencode" / "opencode.json",
]
SERVER_NAME = "scryfall-bulk"


def find_config() -> pathlib.Path | None:
    for path in CANDIDATES:
        if path.exists():
            return path
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", help="URL do endpoint MCP (ex.: http://mcp-scryfall.britalodev.com/mcp)")
    ap.add_argument("--token", help="Token Bearer")
    ap.add_argument("--remove", action="store_true")
    ap.add_argument("--show", action="store_true")
    args = ap.parse_args()

    path = find_config()
    if path is None:
        print("config do opencode não encontrado em:", [str(p) for p in CANDIDATES], file=sys.stderr)
        return 1

    print(f"config: {path}")
    data = json.loads(path.read_text(encoding="utf-8")) if path.stat().st_size else {}

    if args.show:
        servers = data.get("mcp", {}).get("servers", {})
        print(json.dumps(servers.get(SERVER_NAME, "não registrado"), indent=2, ensure_ascii=False))
        return 0

    servers = data.setdefault("mcp", {}).setdefault("servers", {})

    if args.remove:
        if servers.pop(SERVER_NAME, None) is None:
            print("servidor não estava registrado")
            return 0
        print(f"removido '{SERVER_NAME}'")
    else:
        if not args.url or not args.token:
            print("informe --url e --token", file=sys.stderr)
            return 2
        servers[SERVER_NAME] = {
            "type": "remote",
            "url": args.url,
            "headers": {"Authorization": f"Bearer {args.token}"},
            # O padrão do opencode é 5 s de execution timeout. Uma consulta normal
            # é leitura de SQLite (~1 ms), mas a PRIMEIRA chamada pode triggers
            # o revalidate do snapshot (~95 s de download + indexação) quando o
            # índice passa de 26 h. 300 s evita o timeout.
            "timeout": {
                "startup": 60000,
                "catalog": 30000,
                "execution": 300000,
            },
        }
        print(f"registrado '{SERVER_NAME}' -> {args.url}")

    backup = path.with_suffix(path.suffix + ".bak")
    shutil.copy2(path, backup)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"backup em {backup}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
