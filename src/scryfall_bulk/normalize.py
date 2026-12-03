"""Normalização de nomes/texto para busca tolerante a acentos e pontuação."""

from __future__ import annotations

import re
import unicodedata

_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_WS = re.compile(r"\s+")


def strip_accents(text: str) -> str:
    """'Mishra, Eminent One' -> 'mishra eminent one' (sem acentos, minúsculo)."""
    decomposed = unicodedata.normalize("NFKD", text.lower().replace("’", "'"))
    without = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return _WS.sub(" ", _NON_ALNUM.sub(" ", without)).strip()


def norm_name(name: str) -> str:
    """Nome normalizado para chave de busca exata/prefixo."""
    return strip_accents(name)


def norm_text(text: str) -> str:
    """Texto corrido normalizado (busca por palavras)."""
    return strip_accents(text)


def tokens(text: str) -> list[str]:
    return [t for t in strip_accents(text).split(" ") if t]
