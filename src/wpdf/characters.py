"""Semantic Unicode normalization that leaves source geometry untouched."""
from __future__ import annotations

from typing import Any


PUA_TO_UNICODE = str.maketrans({
    "\uf052": "☑",
    "\uf0a3": "□",
    "\uf06c": "•",
    "\uf0b7": "•",
})


def semantic_text(value: Any) -> str:
    """Decode known PDF-font private-use glyphs for semantic outputs."""
    return "" if value is None else str(value).translate(PUA_TO_UNICODE)
