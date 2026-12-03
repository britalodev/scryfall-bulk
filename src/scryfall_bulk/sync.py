"""Sincroniza os bulk files do Scryfall para um índice SQLite local.

Fluxo:
  1. GET https://api.scryfall.com/bulk-data  -> 1 única chamada na API (limite: 10/s).
  2. Download dos .jsonl.gz em data.scryfall.io (sem limite de taxa).
  3. Streaming do JSONL -> SQLite temporário -> troca atômica.

Regra de ouro do Scryfall: "Se você precisa resolver rapidamente nomes, preços
ou imagens, você precisa usar os bulk data files". É exatamente o que este
módulo faz — 1 chamada de API por dia em vez de N chamadas por carta.
"""

from __future__ import annotations

import contextlib
import gzip
import json
import logging
import os
import sqlite3
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from .config import Settings, settings
from .normalize import norm_name
from .schema import DDL, SCHEMA_VERSION

log = logging.getLogger("scryfall_bulk.sync")

USER_AGENT = "scryfall-bulk-mcp/0.1 (local cache for deckbuilding)"


class SyncBusy(RuntimeError):
    """Outro sync já está rodando (trava de arquivo ocupada)."""


@contextlib.contextmanager
def _sync_lock(lock_path: Path):
    """Trava exclusiva para o sync.

    O sync escreve num ``.tmp`` compartilhado e só depois troca o banco
    atomicamente. Dois syncs simultâneos (o CronJob do cluster e o autosync
    do servidor) escreveriam no mesmo ``.tmp`` e o resultado seria um índice
    corrompido. A trava impede isso: quem não consegue a trava sai sem
    mexer em nada.
    """
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    if not lock_path.exists():
        lock_path.touch()
    fd = os.open(lock_path, os.O_RDWR)
    try:
        try:
            if os.name == "nt":
                import msvcrt

                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise SyncBusy(
                f"outro sync já está em andamento (trava: {lock_path})"
            ) from exc
        yield
    finally:
        with contextlib.suppress(OSError):
            if os.name == "nt":
                import msvcrt

                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_UN)
        with contextlib.suppress(OSError):
            os.close(fd)


@dataclass
class BulkFile:
    type: str
    id: str
    updated_at: str
    download_uri: str
    compressed_size: int
    description: str = ""

    @classmethod
    def from_api(cls, obj: dict[str, Any]) -> "BulkFile":
        return cls(
            type=obj["type"],
            id=obj["id"],
            updated_at=obj.get("updated_at", ""),
            download_uri=obj["jsonl_download_uri"],
            compressed_size=int(obj.get("compressed_size") or 0),
            description=obj.get("description", ""),
        )


# --------------------------------------------------------------------- helpers


def _json(obj: Any) -> str | None:
    if obj is None:
        return None
    if isinstance(obj, str):
        return obj
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _join(values: list[Any] | None) -> str | None:
    """Lista -> CSV ('a,b'); lista vazia -> None."""
    if not values:
        return None
    return ",".join(str(v) for v in values)


def _num(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _price(prices: dict[str, Any] | None, key: str) -> float | None:
    if not prices:
        return None
    return _num(prices.get(key))


def iter_jsonl(path: Path) -> Iterator[dict[str, Any]]:
    """Lê um .jsonl.gz linha a linha, sem carregar o arquivo na memória."""
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                yield json.loads(line)


def fetch_bulk_listing(cfg: Settings) -> list[BulkFile]:
    with httpx.Client(timeout=60, headers={"User-Agent": USER_AGENT}) as client:
        r = client.get(cfg.bulk_api)
        r.raise_for_status()
        payload = r.json()
    return [BulkFile.from_api(obj) for obj in payload.get("data", [])]


def download(url: str, dest: Path, cfg: Settings) -> Path:
    """Baixa para .part e renomeia no fim (download nunca fica pela metade)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    started = time.monotonic()
    with httpx.Client(timeout=cfg.timeout_s, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as client:
        with client.stream("GET", url) as r:
            r.raise_for_status()
            total = int(r.headers.get("content-length") or 0)
            done = 0
            last_pct = -10
            with open(tmp, "wb") as fh:
                for chunk in r.iter_bytes(1 << 20):
                    fh.write(chunk)
                    done += len(chunk)
                    if total:
                        pct = int(100.0 * done / total)
                        if pct >= last_pct + 10:
                            last_pct = pct
                            log.info("  %s ... %d%% (%.0f MB)", dest.name, pct, done / 1048576)
    tmp.replace(dest)
    log.info("  %s baixado em %.1fs (%.1f MB)", dest.name, time.monotonic() - started, dest.stat().st_size / 1048576)
    return dest


# ------------------------------------------------------------------- indexação


def _upsert_card(conn: sqlite3.Connection, obj: dict[str, Any]) -> None:
    oracle_id = obj.get("oracle_id")
    name = obj.get("name")
    if not oracle_id or not name:
        return
    faces = obj.get("card_faces") or []
    face_name = obj.get("face_name")
    if not face_name and len(faces) == 1:
        face_name = faces[0].get("name")
    conn.execute(
        """
        INSERT OR REPLACE INTO card (
            oracle_id, id, name, name_norm, mana_cost, cmc, type_line, oracle_text,
            power, toughness, colors, color_identity, keywords, legalities,
            edhrec_rank, penny_rank, rarity, set_code, collector_number, lang,
            released_at, layout, face_name, image_uri, prices,
            reserved, game_changer
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            oracle_id,
            obj.get("id", ""),
            name,
            norm_name(name),
            obj.get("mana_cost"),
            _num(obj.get("cmc")),
            obj.get("type_line"),
            obj.get("oracle_text"),
            obj.get("power"),
            obj.get("toughness"),
            _join(obj.get("colors")),
            _join(obj.get("color_identity")),
            _join(obj.get("keywords")),
            _json(obj.get("legalities")),
            _int(obj.get("edhrec_rank")),
            _int(obj.get("penny_rank")),
            obj.get("rarity"),
            obj.get("set"),
            obj.get("collector_number"),
            obj.get("lang"),
            obj.get("released_at"),
            obj.get("layout"),
            face_name,
            (obj.get("image_uris") or {}).get("png"),
            _json(obj.get("prices")),
            1 if obj.get("reserved") else 0,
            1 if obj.get("game_changer") else 0,
        ),
    )


def _upsert_printing(conn: sqlite3.Connection, obj: dict[str, Any]) -> None:
    oracle_id = obj.get("oracle_id")
    name = obj.get("name")
    if not oracle_id or not name:
        return
    faces = obj.get("card_faces") or []
    face_name = obj.get("face_name")
    if not face_name and len(faces) == 1:
        face_name = faces[0].get("name")
    conn.execute(
        """
        INSERT OR REPLACE INTO printing (
            id, oracle_id, name, name_norm, lang, set_code, set_name, set_type,
            collector_number, released_at, rarity, promo, foil, nonfoil, digital,
            layout, face_name, mana_cost, cmc, type_line, oracle_text, colors,
            color_identity, power, toughness, legalities, prices, usd, eur,
            image_uri, edhrec_rank, booster
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            obj.get("id", ""),
            oracle_id,
            name,
            norm_name(name),
            obj.get("lang"),
            obj.get("set"),
            obj.get("set_name"),
            obj.get("set_type"),
            obj.get("collector_number"),
            obj.get("released_at"),
            obj.get("rarity"),
            1 if obj.get("promo") else 0,
            1 if obj.get("foil") else 0,
            1 if obj.get("nonfoil") else 0,
            1 if obj.get("digital") else 0,
            obj.get("layout"),
            face_name,
            obj.get("mana_cost"),
            _num(obj.get("cmc")),
            obj.get("type_line"),
            obj.get("oracle_text"),
            _join(obj.get("colors")),
            _join(obj.get("color_identity")),
            obj.get("power"),
            obj.get("toughness"),
            _json(obj.get("legalities")),
            _json(obj.get("prices")),
            _price(obj.get("prices"), "usd"),
            _price(obj.get("prices"), "eur"),
            (obj.get("image_uris") or {}).get("png"),
            _int(obj.get("edhrec_rank")),
            1 if obj.get("booster") else 0,
        ),
    )


def _upsert_translation(conn: sqlite3.Connection, obj: dict[str, Any], langs: tuple[str, ...]) -> None:
    """Grava o nome traduzido (printed_name) de uma impressão não-inglesa.

    No objeto de carta do Scryfall, `name` é sempre o nome em inglês e
    `printed_name` é o nome impresso no idioma da carta. É o `printed_name`
    que carrega "Raivoso Phyrexiano", "Tempestade do Eco", etc.
    """
    lang = obj.get("lang")
    if lang not in langs:
        return
    oracle_id = obj.get("oracle_id")
    if not oracle_id:
        return
    translated = obj.get("printed_name") or obj.get("name")
    if not translated:
        return
    conn.execute(
        """
        INSERT OR REPLACE INTO translation (
            oracle_id, lang, name, name_norm, en_name, printed_name, printed_type_line,
            printed_text, set_code, collector_number
        ) VALUES (?,?,?,?,?,?,?,?,?,?)
        """,
        (
            oracle_id,
            lang,
            translated,
            norm_name(translated),
            obj.get("name"),
            obj.get("printed_name"),
            obj.get("printed_type_line"),
            obj.get("printed_text"),
            obj.get("set"),
            obj.get("collector_number"),
        ),
    )


def _upsert_ruling(conn: sqlite3.Connection, obj: dict[str, Any]) -> None:
    oracle_id = obj.get("oracle_id")
    if not oracle_id:
        return
    conn.execute(
        "INSERT INTO ruling (oracle_id, source, published_at, comment) VALUES (?,?,?,?)",
        (oracle_id, obj.get("source"), obj.get("published_at"), obj.get("comment")),
    )


def _upsert_oracle_tag(conn: sqlite3.Connection, obj: dict[str, Any]) -> None:
    oracle_id = obj.get("oracle_id")
    tag = obj.get("tag")
    if not oracle_id or not tag:
        return
    conn.execute("INSERT OR REPLACE INTO oracle_tag (oracle_id, tag) VALUES (?,?)", (oracle_id, tag))


# ----------------------------------------------------------------------- sync


@dataclass
class SyncResult:
    files: dict[str, str]
    counts: dict[str, int]
    seconds: float
    skipped: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "files": self.files,
            "counts": self.counts,
            "seconds": round(self.seconds, 1),
            "skipped": self.skipped,
        }


def sync(cfg: Settings | None = None, force: bool = False) -> SyncResult:
    """Sincroniza o snapshot (com trava: só um sync por vez)."""
    cfg = cfg or settings()
    cfg.ensure_dirs()
    lock_path = Path(str(cfg.db_path) + ".lock")
    with _sync_lock(lock_path):
        return _sync_unlocked(cfg, force=force)


def _sync_unlocked(cfg: Settings, force: bool = False) -> SyncResult:
    cfg = cfg or settings()
    cfg.ensure_dirs()
    started = time.monotonic()

    listing = fetch_bulk_listing(cfg)
    by_type = {b.type: b for b in listing}

    wanted: list[BulkFile] = []
    for ftype in cfg.files:
        if ftype in by_type:
            wanted.append(by_type[ftype])
        else:
            log.warning("tipo de bulk file desconhecido: %s", ftype)
    if cfg.translations:
        if "all_cards" in by_type:
            wanted.append(by_type["all_cards"])
        else:
            log.warning("all_cards indisponível; traduções %s ignoradas", cfg.translations)

    # Se já temos o snapshot de hoje, não refaz o trabalho.
    stamp = json.loads(_read_meta(cfg.db_path, "snapshot") or "{}")
    if not force and stamp.get("files") and stamp.get("schema_version") == SCHEMA_VERSION:
        unchanged = all(
            stamp["files"].get(b.type) == b.download_uri for b in wanted
        ) and set(stamp["files"]) >= {b.type for b in wanted}
        if unchanged and _db_ok(cfg.db_path):
            log.info("snapshot já atualizado (%s); nada a fazer", stamp.get("synced_at"))
            return SyncResult(files=stamp["files"], counts=stamp.get("counts", {}), seconds=0.0, skipped=True)

    # 1. baixa
    paths: dict[str, Path] = {}
    for bulk in wanted:
        dest = cfg.cache_dir / f"{bulk.type}.jsonl.gz"
        paths[bulk.type] = dest
        if dest.exists() and not force:
            log.info("  %s já está em cache (%s)", bulk.type, dest.name)
            continue
        log.info("baixando %s (%s)", bulk.type, bulk.download_uri)
        download(bulk.download_uri, dest, cfg)

    # 2. indexa em um banco temporário
    tmp_db = cfg.db_path.with_suffix(".sqlite3.tmp")
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(tmp_db) + suffix)
        if p.exists():
            p.unlink()

    conn = sqlite3.connect(tmp_db)
    conn.executescript(DDL)
    counts: dict[str, int] = {}
    files_meta: dict[str, str] = {}

    try:
        for bulk in wanted:
            path = paths[bulk.type]
            log.info("indexando %s ...", bulk.type)
            n = 0
            if bulk.type == "oracle_cards":
                for obj in iter_jsonl(path):
                    _upsert_card(conn, obj)
                    n += 1
            elif bulk.type == "default_cards":
                for obj in iter_jsonl(path):
                    _upsert_printing(conn, obj)
                    n += 1
            elif bulk.type == "all_cards":
                langs = cfg.translations
                for obj in iter_jsonl(path):
                    if obj.get("lang") in langs:
                        _upsert_translation(conn, obj, langs)
                        n += 1
            elif bulk.type == "rulings":
                for obj in iter_jsonl(path):
                    _upsert_ruling(conn, obj)
                    n += 1
            elif bulk.type == "oracle_tags":
                for obj in iter_jsonl(path):
                    _upsert_oracle_tag(conn, obj)
                    n += 1
            else:
                log.warning("tipo sem indexador: %s", bulk.type)
                continue
            counts[bulk.type] = n
            files_meta[bulk.type] = bulk.download_uri
            conn.commit()
            log.info("  %s: %d linhas", bulk.type, n)

        payload = {
            "synced_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "schema_version": SCHEMA_VERSION,
            "files": files_meta,
            "counts": counts,
            "listing": [
                {
                    "type": b.type,
                    "updated_at": b.updated_at,
                    "download_uri": b.download_uri,
                    "compressed_size": b.compressed_size,
                }
                for b in wanted
            ],
        }
        conn.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES ('snapshot', ?)",
            (json.dumps(payload, ensure_ascii=False),),
        )
        conn.commit()
    finally:
        conn.close()

    # 3. troca atômica
    for suffix in ("-wal", "-shm"):
        p = Path(str(cfg.db_path) + suffix)
        if p.exists():
            p.unlink()
    os.replace(tmp_db, cfg.db_path)

    elapsed = time.monotonic() - started
    log.info("snapshot pronto em %.1fs -> %s", elapsed, cfg.db_path)
    return SyncResult(files=files_meta, counts=counts, seconds=elapsed)


def _read_meta(db_path: Path, key: str) -> str | None:
    if not db_path.exists():
        return None
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
            return row[0] if row else None
        finally:
            conn.close()
    except sqlite3.Error:
        return None


def _db_ok(db_path: Path) -> bool:
    meta = _read_meta(db_path, "snapshot")
    if not meta:
        return False
    try:
        payload = json.loads(meta)
    except json.JSONDecodeError:
        return False
    return payload.get("schema_version") == SCHEMA_VERSION


def main() -> None:
    """Entry point do console script ``scryfall-bulk-sync``."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s")
    cfg = settings()
    try:
        result = sync(cfg, force=os.environ.get("SCYFALL_BULK_FORCE", "").strip() in {"1", "true", "yes"})
    except SyncBusy as exc:
        # Outro sync está rodando: não é erro, é só redundância.
        print(json.dumps({"skipped": True, "reason": str(exc)}, ensure_ascii=False, indent=2))
        return
    print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
