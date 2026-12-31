"""Geometry-aware spacing for CJK, Latin, and numeric word fragments."""
from __future__ import annotations

import re
from typing import Any


LATIN_CHARS = frozenset("-_&.,:/()[]{}'’+%")
NUMERIC_CHARS = frozenset("0123456789,.%-+()（）/%")
OPENING_PUNCTUATION = frozenset("([{（【《“‘")
CLOSING_PUNCTUATION = frozenset(",.;:!?%)]}，。；：！？％）】》”’")
TIGHT_PUNCTUATION = frozenset("-_—–/\\'’")
NUMERIC_TOKEN_RE = re.compile(
    r"^[（(]?[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?%?[）)]?$"
)


def compact_text(value: Any) -> str:
    return "".join(char for char in str(value or "") if not char.isspace())


def is_numeric_fragment(value: Any) -> bool:
    text = compact_text(value)
    return bool(text) and any(char.isdigit() for char in text) and all(
        char in NUMERIC_CHARS for char in text
    )


def is_complete_numeric_token(value: Any) -> bool:
    return bool(NUMERIC_TOKEN_RE.fullmatch(compact_text(value)))


def is_latin_fragment(value: Any) -> bool:
    text = compact_text(value)
    return bool(text) and all(
        char.isascii() and (char.isalnum() or char in LATIN_CHARS)
        for char in text
    )


def average_char_width(word: dict[str, Any]) -> float:
    text = compact_text(word.get("text", ""))
    if not text:
        return 5.0
    width = max(0.0, float(word.get("x1", 0)) - float(word.get("x0", 0)))
    return width / len(text) if width else 5.0


def word_separator(
    left: dict[str, Any],
    right: dict[str, Any],
    *,
    gap: float | None = None,
    left_char_width: float | None = None,
) -> str:
    """Return either tight adjacency or a semantic word-space."""
    left_text = compact_text(left.get("text", ""))
    right_text = compact_text(right.get("text", ""))
    if not left_text or not right_text:
        return ""

    actual_gap = (
        float(right.get("x0", 0)) - float(left.get("x1", 0))
        if gap is None
        else float(gap)
    )
    left_width = left_char_width or average_char_width(left)
    right_width = average_char_width(right)
    local_width = max(0.1, min(left_width, right_width))

    if (
        is_numeric_fragment(left_text)
        and is_numeric_fragment(right_text)
        and is_complete_numeric_token(left_text + right_text)
    ):
        return "" if actual_gap <= max(1.0, local_width * 0.65) else " "

    if left_text[-1] in OPENING_PUNCTUATION:
        return "" if actual_gap <= max(1.0, local_width * 0.5) else " "
    if right_text[0] in CLOSING_PUNCTUATION:
        return "" if actual_gap <= max(1.0, local_width * 0.5) else " "
    if left_text[-1] in TIGHT_PUNCTUATION or right_text[0] in TIGHT_PUNCTUATION:
        return "" if actual_gap <= max(1.0, local_width * 0.35) else " "

    if is_latin_fragment(left_text) and is_latin_fragment(right_text):
        return "" if actual_gap <= max(1.0, local_width * 0.22) else " "

    return "" if actual_gap < local_width * 0.5 else " "


def compose_visual_line(words: list[dict[str, Any]]) -> str:
    ordered = sorted(words, key=lambda item: float(item.get("x0", 0)))
    if not ordered:
        return ""
    parts = [str(ordered[0].get("text", ""))]
    for left, right in zip(ordered, ordered[1:]):
        parts.append(word_separator(left, right))
        parts.append(str(right.get("text", "")))
    return "".join(parts)


def compose_visual_lines(lines: list[list[dict[str, Any]]]) -> str:
    """Compose lines, undoing line wraps only for a complete numeric token."""
    rendered = [compose_visual_line(line) for line in lines if line]
    if len(rendered) > 1 and all(is_numeric_fragment(line) for line in rendered):
        joined = "".join(compact_text(line) for line in rendered)
        if is_complete_numeric_token(joined):
            return joined
    return "\n".join(rendered)
