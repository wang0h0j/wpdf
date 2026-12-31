"""Layout geometry helpers. Scoring should prefer these over phrase matching."""
from __future__ import annotations

from collections import Counter, defaultdict
from statistics import median
from typing import Any

from .towers import Atom, TowerState

NUMERAL_GLYPHS = set("0123456789零〇一二三四五六七八九十百千两")
OPEN_WRAP = set("（(")
CLOSE_WRAP = set("）)")
OUTLINE_SEPS = set("、．.")
AMOUNT_CHARS = set("0123456789,.-−()%+ ")
DASHES = {"-", "–", "—", "－"}
SENTENCE_END = set("。！？；;")
CLAUSE_END = set("。！？；;：:")
OPENERS = {"（": "）", "(": ")", "《": "》", "“": "”", "「": "」", "『": "』"}


def compact_text(text: str) -> str:
    return "".join(char for char in (text or "") if not char.isspace())


def digit_ratio(text: str) -> float:
    compact = compact_text(text)
    if not compact:
        return 0.0
    return sum(char.isdigit() for char in compact) / len(compact)


def is_short_numeric_token(text: str) -> bool:
    compact = compact_text(text)
    if not compact or len(compact) > 8:
        return False
    stripped = compact.strip("-–—－")
    if stripped.isdigit() and len(stripped) <= 4:
        return True
    return compact.isdigit() or (digit_ratio(compact) >= 0.8 and compact[-1].isdigit())


def is_page_number_text(text: str) -> bool:
    compact = compact_text(text)
    if not compact or len(compact) > 10:
        return False
    stripped = compact.strip("-–—－/")
    return bool(stripped) and stripped.replace("/", "").isdigit()


def is_amount_text(text: str) -> bool:
    compact = compact_text(text).replace("，", ",")
    if compact in DASHES:
        return True
    if not compact or not any(char.isdigit() for char in compact):
        return False
    if any(char not in AMOUNT_CHARS for char in compact):
        return False
    digits = sum(char.isdigit() for char in compact)
    return digits >= 3 or "," in compact or "." in compact


def is_note_text(text: str) -> bool:
    compact = compact_text(text)
    if not compact or len(compact) > 6:
        return False
    if compact.isdigit() and len(compact) <= 2:
        return True
    if compact[:-1].isdigit() and compact[-1].isalpha() and len(compact) <= 3:
        return True
    if "(" in compact and ")" in compact:
        core = compact.replace("(", "").replace(")", "")
        return bool(core) and core[:-1].isdigit() and (core[-1].isdigit() or core[-1].isalpha())
    return False


def outline_level(text: str) -> int | None:
    sample = (text or "").strip()
    if not sample:
        return None
    index = 0
    wrapped = sample[0] in OPEN_WRAP
    if wrapped:
        index = 1
    start = index
    while index < len(sample) and sample[index] in NUMERAL_GLYPHS:
        index += 1
    if index == start:
        return None
    marker = sample[start:index]
    if wrapped:
        if index < len(sample) and sample[index] in CLOSE_WRAP:
            return 2
        return None
    if index >= len(sample) or sample[index] not in OUTLINE_SEPS:
        if index < len(sample) and sample[index] == "." and index + 1 < len(sample) and sample[index + 1].isdigit():
            return 3
        return None
    if sample[index] == "." and index + 1 < len(sample) and sample[index + 1].isdigit():
        return 3
    if all(char in "零〇一二三四五六七八九十百千两" for char in marker):
        return 1
    return 3


def unclosed_markup(text: str) -> bool:
    stack: list[str] = []
    closer_to_opener = {closer: opener for opener, closer in OPENERS.items()}
    for char in text:
        if char in OPENERS:
            stack.append(char)
        elif char in closer_to_opener and stack and stack[-1] == closer_to_opener[char]:
            stack.pop()
    return bool(stack)


def ends_sentence(text: str) -> bool:
    sample = (text or "").strip()
    return bool(sample) and sample[-1] in SENTENCE_END


def font_name(atom: Atom) -> str:
    return str(atom.record.get("font_name") or "")


def is_boldish(atom: Atom) -> bool:
    name = font_name(atom).lower()
    return any(token in name for token in ("bold", "black", "heavy", "medium"))


def word_list(atom: Atom) -> list[dict[str, Any]]:
    return sorted(atom.record.get("words") or [], key=lambda word: float(word.get("x0") or 0))


def word_gaps(atom: Atom) -> list[float]:
    words = word_list(atom)
    return [
        float(right.get("x0") or 0) - float(left.get("x1") or 0)
        for left, right in zip(words, words[1:])
    ]


def max_gap(atom: Atom) -> float:
    gaps = word_gaps(atom)
    return max(gaps) if gaps else 0.0


def line_width(atom: Atom) -> float:
    return float(atom.record["x1"] - atom.record["x0"])


def page_model(state: TowerState, page: int) -> dict[str, Any]:
    models = getattr(state, "page_models", {}) or {}
    return models.get(page) or {
        "content_left": 36.0,
        "content_right": float((state.page_sizes.get(page) or (595.0, 842.0))[0]) - 36.0,
        "median_font": 10.5,
        "top_band": 64.0,
        "bottom_band": float((state.page_sizes.get(page) or (595.0, 842.0))[1]) - 48.0,
        "header_ys": [],
        "footer_ys": [],
    }


def near_content_right(atom: Atom, slack: float = 18.0) -> bool:
    model = page_model_for(atom)
    return float(atom.record["x1"]) >= float(model["content_right"]) - slack


def near_content_left(atom: Atom, slack: float = 16.0) -> bool:
    model = page_model_for(atom)
    return float(atom.record["x0"]) <= float(model["content_left"]) + slack


def page_model_for(atom: Atom) -> dict[str, Any]:
    return atom.record.get("page_model") or {
        "content_left": 36.0,
        "content_right": float(atom.record.get("page_width") or 595.0) - 36.0,
        "median_font": 10.5,
        "top_band": 64.0,
        "bottom_band": float(atom.record.get("page_height") or 842.0) - 48.0,
        "header_ys": [],
        "footer_ys": [],
    }


def is_full_line(atom: Atom) -> bool:
    model = page_model_for(atom)
    content_width = max(1.0, float(model["content_right"]) - float(model["content_left"]))
    return line_width(atom) >= content_width * 0.82 or near_content_right(atom, slack=22.0)


def similar_font(left: Atom, right: Atom, slack: float = 1.1) -> bool:
    return abs(float(left.record["font_size"]) - float(right.record["font_size"])) <= slack


def vertical_gap(previous: Atom, current: Atom) -> float:
    return float(current.record["top"] - previous.record["bottom"])


def is_bullet_line(atom: Atom) -> bool:
    words = word_list(atom)
    if not words:
        return False
    first = words[0]
    name = str(first.get("fontname") or "").lower()
    if any(token in name for token in ("wingding", "symbol", "zapf", "dingbat")):
        return True
    text = str(first.get("text") or "").strip()
    width = float(first.get("x1") or 0) - float(first.get("x0") or 0)
    size = float(first.get("size") or atom.record.get("font_size") or 10.5)
    if len(text) == 1 and width <= size * 1.35 and len(words) >= 2:
        gap = float(words[1].get("x0") or 0) - float(first.get("x1") or 0)
        return gap >= max(6.0, size * 0.45)
    return False


def is_page_index_token(text: str) -> bool:
    compact = compact_text(text).strip("-–—－")
    return compact.isdigit() and 1 <= len(compact) <= 4


def is_toc_line(atom: Atom) -> bool:
    words = word_list(atom)
    if len(words) < 2:
        return False
    if sum(1 for word in words if is_amount_text(str(word.get("text") or ""))) >= 2:
        return False
    first = str(words[0].get("text") or "")
    last = str(words[-1].get("text") or "")
    gap = max_gap(atom)
    if gap < 16:
        return False
    return is_page_index_token(first) or is_page_index_token(last)


def is_right_aligned_short(atom: Atom) -> bool:
    model = page_model_for(atom)
    content_left = float(model["content_left"])
    content_right = float(model["content_right"])
    content_width = max(1.0, content_right - content_left)
    return (
        float(atom.record["x0"]) >= content_left + content_width * 0.40
        and float(atom.record["x1"]) >= content_right - 110.0
        and line_width(atom) <= content_width * 0.58
    )


def y_repeated(top: float, bands: list[float], tolerance: float = 3.2) -> bool:
    return any(abs(top - band) <= tolerance for band in bands)


def attach_layout(state: TowerState) -> None:
    text_atoms = [atom for atom in state.atoms if atom.kind == "text"]
    fonts = [
        float(atom.record["font_size"])
        for atom in text_atoms
        if float(atom.record["top"]) > 70
    ]
    doc_median = float(median(fonts)) if fonts else 10.5

    tops_by_page: dict[int, list[float]] = defaultdict(list)
    bottoms_by_page: dict[int, list[float]] = defaultdict(list)
    for atom in text_atoms:
        page = int(atom.record["page"])
        height = float(atom.record["page_height"] or 1)
        top = float(atom.record["top"])
        if top < max(58.0, height * 0.075):
            tops_by_page[page].append(round(top, 1))
        if top > height * 0.86:
            bottoms_by_page[page].append(round(top, 1))

    def repeated_bands(values_by_page: dict[int, list[float]]) -> list[float]:
        clusters: list[list[float]] = []
        page_hits: list[set[int]] = []
        for page, values in values_by_page.items():
            for value in values:
                placed = False
                for index, cluster in enumerate(clusters):
                    center = sum(cluster) / len(cluster)
                    if abs(value - center) <= 4.0:
                        cluster.append(value)
                        page_hits[index].add(page)
                        placed = True
                        break
                if not placed:
                    clusters.append([value])
                    page_hits.append({page})
        threshold = 2 if state.page_count <= 8 else max(2, int(state.page_count * 0.25))
        return sorted(
            sum(cluster) / len(cluster)
            for cluster, pages in zip(clusters, page_hits)
            if len(pages) >= threshold
        )

    header_ys = repeated_bands(tops_by_page)
    footer_ys = repeated_bands(bottoms_by_page)

    page_models: dict[int, dict[str, Any]] = {}
    for page, (width, height) in state.page_sizes.items():
        page_lines = [
            atom
            for atom in text_atoms
            if int(atom.record["page"]) == page
            and float(atom.record["top"]) > height * 0.10
            and float(atom.record["bottom"]) < height * 0.90
        ]
        lefts = [float(atom.record["x0"]) for atom in page_lines] or [36.0]
        rights = [float(atom.record["x1"]) for atom in page_lines] or [width - 36.0]
        page_fonts = [float(atom.record["font_size"]) for atom in page_lines] or [doc_median]
        page_models[page] = {
            "content_left": min(lefts),
            "content_right": max(rights),
            "median_font": float(median(page_fonts)),
            "doc_median_font": doc_median,
            "top_band": max(58.0, height * 0.09),
            "bottom_band": height * 0.90,
            "header_ys": header_ys,
            "footer_ys": footer_ys,
            "page_width": width,
            "page_height": height,
        }

    state.page_models = page_models
    for atom in state.atoms:
        record = atom.record
        words = word_list(atom)
        names = [str(word.get("fontname") or "") for word in words if word.get("fontname")]
        record["font_name"] = Counter(names).most_common(1)[0][0] if names else ""
        record["width"] = float(record["x1"] - record["x0"])
        record["height"] = float(record["bottom"] - record["top"])
        record["word_count"] = len(words)
        record["max_gap"] = max_gap(atom)
        record["digit_ratio"] = digit_ratio(atom.text)
        record["page_model"] = page_models.get(int(record["page"]), {})
        record["outline_level"] = outline_level(atom.text)
        record["is_bullet"] = is_bullet_line(atom)
        record["is_toc"] = is_toc_line(atom)
