"""Scoring programs that re-rank the high-dimensional towers."""
from __future__ import annotations

from typing import Any

from .geometry import (
    attach_layout,
    digit_ratio,
    ends_sentence,
    is_amount_text,
    is_boldish,
    is_bullet_line,
    is_full_line,
    is_note_text,
    is_right_aligned_short,
    is_page_number_text,
    is_short_numeric_token,
    is_toc_line,
    line_width,
    near_content_left,
    near_content_right,
    outline_level,
    page_model_for,
    similar_font,
    unclosed_markup,
    vertical_gap,
    word_list,
    y_repeated,
)
from .towers import Atom, TowerState


def page_atoms(state: TowerState, page: int) -> list[Atom]:
    atoms = [atom for atom in state.atoms if atom.record["page"] == page]
    return sorted(atoms, key=lambda atom: (atom.record["top"], atom.record["x0"], atom.record["extract_index"]))


def heading_level(atom_or_text: Atom | str) -> int | None:
    if isinstance(atom_or_text, Atom):
        stored = atom_or_text.record.get("outline_level")
        if stored:
            return int(stored)
        return outline_level(atom_or_text.text)
    return outline_level(atom_or_text)


def typographic_heading_level(atom: Atom) -> int | None:
    model = page_model_for(atom)
    size = float(atom.record["font_size"])
    median_font = float(model.get("median_font") or model.get("doc_median_font") or 10.5)
    if size >= median_font * 1.28 or size >= median_font + 2.4:
        if size >= median_font * 1.7 or size >= median_font + 6:
            return 1
        return 2
    if is_boldish(atom) and size >= median_font + 0.6 and not is_full_line(atom):
        return 2
    return None


def looks_like_heading(atom: Atom) -> bool:
    if atom.kind != "text" or projected_flow(atom) != "body":
        return False
    if atom.record.get("is_toc") or atom.record.get("is_bullet"):
        return False
    if typographic_heading_level(atom) is not None:
        return True
    level = heading_level(atom)
    if level is None:
        sample = atom.text.strip()
        return bool(sample) and sample[-1] in "：:" and not is_full_line(atom) and line_width(atom) < 220
    return True


def continuation_of_full_line(previous: Atom | None, atom: Atom) -> bool:
    if previous is None or previous.kind != "text" or atom.kind != "text":
        return False
    if previous.record["page"] != atom.record["page"]:
        return False
    if not similar_font(previous, atom, slack=1.2):
        return False
    gap = vertical_gap(previous, atom)
    font = max(float(atom.record["font_size"]), 8.0)
    if not (-1.0 <= gap <= max(font * 1.55, font + 8.0)):
        return False
    return (
        is_full_line(previous)
        and line_width(previous) >= 280
        and float(atom.record["x0"]) <= float(previous.record["x0"]) + 10
    )


def score_running_matter(state: TowerState) -> None:
    attach_layout(state)
    first_ids = {}
    title_tops: dict[int, float] = {}
    for page in state.page_sizes:
        lines = [atom for atom in page_atoms(state, page) if atom.kind == "text"]
        if lines:
            first_ids[page] = lines[0].id
        large = [
            atom for atom in lines
            if float(atom.record["font_size"]) >= float(page_model_for(atom).get("median_font") or 10.5) + 1.4
        ]
        if large:
            title_tops[page] = min(float(atom.record["top"]) for atom in large)

    for atom in state.text_atoms():
        model = page_model_for(atom)
        top = float(atom.record["top"])
        bottom = float(atom.record["bottom"])
        height = float(atom.record["page_height"] or 1)
        size = float(atom.record["font_size"])
        median_font = float(model.get("median_font") or 10.5)
        width = line_width(atom)
        page_width = float(atom.record["page_width"] or 1)
        page = int(atom.record["page"])
        in_top = top <= max(float(model.get("top_band") or 64), height * 0.12)
        in_bottom = top >= float(model.get("bottom_band") or height * 0.90) or bottom >= height * 0.94
        repeated_header = y_repeated(top, list(model.get("header_ys") or []), tolerance=4.5)
        repeated_footer = y_repeated(top, list(model.get("footer_ys") or []), tolerance=6.0)
        words = word_list(atom)
        last_numeric = bool(words) and is_short_numeric_token(str(words[-1].get("text") or ""))
        first_numeric = bool(words) and is_short_numeric_token(str(words[0].get("text") or ""))
        large_gap = float(atom.record.get("max_gap") or 0) >= 28
        narrow = width <= page_width * 0.18
        first_on_page = first_ids.get(page) == atom.id
        above_title = page in title_tops and top < title_tops[page] - 4

        if (in_bottom or repeated_footer) and narrow and is_page_number_text(atom.text):
            atom.add_score("page_number", 3.2, "bottom-narrow-numeric")
            atom.work["flow_scores"]["margin"] += 3.0
            continue

        header_signal = (
            (repeated_header and top < height * 0.10 and (size <= median_font * 1.02 or (last_numeric and large_gap) or (first_numeric and large_gap)))
            or (in_top and size <= median_font * 0.92 and width >= page_width * 0.42)
            or (in_top and last_numeric and large_gap)
            or (in_top and first_numeric and large_gap)
            or (first_on_page and above_title and width >= page_width * 0.55 and large_gap)
            or (in_bottom and repeated_footer and size <= median_font)
        )
        title_like = size >= median_font * 1.25
        if header_signal and not title_like:
            atom.add_score("running_header", 2.6, "margin-band-or-repeat-y")
            atom.work["flow_scores"]["margin"] += 2.4


def heading_truncated(atom: Atom) -> bool:
    if unclosed_markup(atom.text):
        return True
    if not looks_like_heading(atom) and heading_level(atom) is None and typographic_heading_level(atom) is None:
        return False
    return is_full_line(atom) or near_content_right(atom, slack=24.0)


def wrap_gap_ok(previous: Atom, current: Atom) -> bool:
    gap = vertical_gap(previous, current)
    font = max(float(current.record["font_size"]), float(previous.record["font_size"]), 8.0)
    return -1.0 <= gap <= max(font * 1.55, font + 8.0)


def horizontally_related(previous: Atom, current: Atom) -> bool:
    overlap = min(float(current.record["x1"]), float(previous.record["x1"])) - max(
        float(current.record["x0"]), float(previous.record["x0"])
    )
    if overlap > 12:
        return True
    return abs(float(current.record["x0"]) - float(previous.record["x0"])) <= 16


def score_roles(state: TowerState) -> None:
    attach_layout(state)
    first_page_texts = [atom for atom in page_atoms(state, 1) if atom.kind == "text"]
    first_sizes = [
        float(atom.record["font_size"])
        for atom in first_page_texts
        if projected_flow(atom) == "body"
    ]
    max_first = max(first_sizes) if first_sizes else 0.0
    body_median = float((state.page_models.get(1) or {}).get("doc_median_font") or 10.5)

    for atom in first_page_texts:
        if projected_flow(atom) != "body":
            continue
        size = float(atom.record["font_size"])
        if size >= max_first - 1.6 and size >= body_median + 1.0:
            atom.add_score("title", 3.4, "first-page-large-type")

    numbered_run = 0
    previous: Atom | None = None
    for atom in state.text_atoms():
        if projected_flow(atom) != "body":
            previous = atom
            numbered_run = 0
            continue
        level = heading_level(atom)
        type_level = typographic_heading_level(atom)
        if (
            previous is not None
            and previous.record["page"] == atom.record["page"]
            and level is not None
            and level >= 3
            and (heading_level(previous) or 0) >= 3
            and abs(float(atom.record["x0"]) - float(previous.record["x0"])) <= 8
            and not is_full_line(atom)
            and ends_sentence(atom.text)
        ):
            numbered_run += 1
        elif level is not None and level >= 3 and ends_sentence(atom.text) and not is_full_line(atom):
            numbered_run = 1
        else:
            numbered_run = 0

        if type_level is not None and not atom.record.get("is_toc") and projected_role(atom) != "title":
            axis = "heading" if type_level == 1 else "subheading"
            atom.add_score(axis, 2.9, f"type-size-l{type_level}")
            atom.work["heading_level_scores"][type_level] += 2.9
        elif (
            looks_like_heading(atom)
            and numbered_run < 3
            and projected_role(atom) != "title"
            and not (
                continuation_of_full_line(previous, atom)
                and previous is not None
                and not ends_sentence(previous.text)
                and ((heading_level(atom) or 0) >= 3 or heading_level(atom) is None)
            )
        ):
            use_level = level or 1
            axis = "heading" if use_level == 1 else "subheading"
            atom.add_score(axis, 2.7, f"outline-or-short-label-l{use_level}")
            atom.work["heading_level_scores"][use_level] += 2.7
        previous = atom

    for page in sorted(state.page_sizes):
        lines = [atom for atom in page_atoms(state, page) if atom.kind == "text" and projected_flow(atom) == "body"]
        for atom, nxt in zip(lines, lines[1:]):
            if (heading_level(atom) or 0) < 3 or not is_full_line(atom):
                continue
            if projected_role(atom) not in {"heading", "subheading"}:
                continue
            if float(nxt.record["x0"]) > float(atom.record["x0"]) + 10 and similar_font(atom, nxt):
                atom.work["role_scores"]["heading"] = 0.0
                atom.work["role_scores"]["subheading"] = 0.0
                atom.work["heading_level_scores"] = {1: 0.0, 2: 0.0, 3: 0.0}
                atom.add_score("body", 1.2, "numbered-paragraph-wrap")


def mark_wrap(previous: Atom, current: Atom, reason: str) -> None:
    current.work["wrap_score"] += 2.5
    current.work["continued_from"] = previous.id
    prev_level = heading_level(previous) or typographic_heading_level(previous)
    heading_continue = (
        projected_role(previous) in {"heading", "subheading", "title"} or prev_level is not None
    ) and (
        projected_role(previous) == "title"
        or float(current.record["x0"]) + 4 < float(previous.record["x0"])
        or abs(float(current.record["x0"]) - float(previous.record["x0"])) <= 12
        or line_width(current) <= max(80.0, line_width(previous) * 0.45)
    ) and not looks_like_heading(current)
    if heading_continue:
        level = prev_level or projected_heading_level(previous) or 2
        axis = "title" if projected_role(previous) == "title" else ("heading" if level == 1 else "subheading")
        current.add_score(axis, 2.6, reason)
        if axis != "title":
            current.work["heading_level_scores"][level] += 2.6
    else:
        current.add_score("body", 1.8, reason)
    current.work["reasons"].append({"axis": "wrap", "delta": 2.5, "reason": f"{reason}:{previous.id}"})


def can_wrap(previous: Atom, current: Atom) -> bool:
    if previous.kind != "text" or current.kind != "text":
        return False
    if projected_flow(previous) != "body" or projected_flow(current) != "body":
        return False
    if current.record.get("is_bullet"):
        return False
    if previous.record.get("is_bullet") and not (is_full_line(previous) and near_content_left(current, slack=24)):
        return False
    if current.record.get("is_toc") or previous.record.get("is_toc"):
        return False
    if is_right_aligned_short(previous) and is_right_aligned_short(current):
        return False
    if not similar_font(previous, current, slack=1.2):
        return False
    if projected_role(previous) == "title" and projected_role(current) == "title":
        return True
    if looks_like_heading(current) and not heading_truncated(previous):
        previous_is_heading = projected_role(previous) in {"heading", "subheading", "title"} or looks_like_heading(previous)
        wrap_onto_body = (
            not previous_is_heading
            and is_full_line(previous)
            and not ends_sentence(previous.text)
            and not previous.text.strip().endswith(("：", ":"))
        )
        if not wrap_onto_body:
            return False
    if ends_sentence(previous.text) and not unclosed_markup(previous.text):
        return False
    if (projected_role(previous) in {"heading", "subheading"} or looks_like_heading(previous)) and (
        heading_truncated(previous) or is_full_line(previous)
    ):
        if looks_like_heading(current) or current.record.get("is_bullet") or heading_level(current) is not None:
            return False
        model = page_model_for(previous)
        content_left = float(model.get("content_left") or 0)
        content_width = max(1.0, float(model.get("content_right") or 0) - content_left)
        indented_heading = float(previous.record["x0"]) > content_left + 12
        outdent = float(current.record["x0"]) + 6 < float(previous.record["x0"])
        same_left = abs(float(current.record["x0"]) - float(previous.record["x0"])) <= 12
        leftover = line_width(current) <= content_width * 0.42
        if indented_heading:
            return similar_font(previous, current) and (outdent or leftover)
        return similar_font(previous, current) and (same_left or outdent or leftover)
    if looks_like_heading(previous) and not heading_truncated(previous):
        return False
    if is_full_line(previous) and (
        near_content_left(current, slack=22) or float(current.record["x0"]) + 2 < float(previous.record["x0"])
    ):
        return True
    prev_open = not ends_sentence(previous.text)
    return prev_open and horizontally_related(previous, current)


def score_wraps(state: TowerState) -> None:
    for page in sorted(state.page_sizes):
        previous: Atom | None = None
        for atom in page_atoms(state, page):
            if atom.kind != "text" or projected_flow(atom) != "body":
                previous = atom if atom.kind == "text" else previous
                continue
            if previous is None or previous.kind != "text":
                previous = atom
                continue
            if wrap_gap_ok(previous, atom) and can_wrap(previous, atom):
                mark_wrap(previous, atom, "wrapped-continuation")
            previous = atom


def score_cross_page(state: TowerState) -> None:
    pages = sorted(state.page_sizes)
    for previous_page, current_page in zip(pages, pages[1:]):
        previous_body = [
            atom for atom in page_atoms(state, previous_page)
            if atom.kind in {"text", "table"} and projected_flow(atom) == "body"
        ]
        current_body = [
            atom for atom in page_atoms(state, current_page)
            if atom.kind in {"text", "table"} and projected_flow(atom) == "body"
        ]
        if not previous_body or not current_body:
            continue
        previous = previous_body[-1]
        current = current_body[0]
        if previous.kind == "table" and current.kind == "table":
            same_table = (
                previous.record.get("continued_to")
                and previous.record.get("continued_to") == current.record.get("semantic_table_id")
            ) or (
                previous.record.get("semantic_table_id")
                and previous.record.get("semantic_table_id") == current.record.get("continued_from")
            ) or (
                previous.record.get("semantic_table_id")
                and previous.record.get("semantic_table_id") == current.record.get("semantic_table_id")
                and previous.record.get("continued_to")
            )
            if same_table or current.record.get("continued_from"):
                current.work["continued_from"] = previous.id
                current.work["reasons"].append({"axis": "table-continue", "delta": 2.0, "reason": previous.id})
            continue
        if previous.kind == "text" and current.kind == "text" and can_wrap(previous, current):
            mark_wrap(previous, current, "cross-page-continuation")


def assign_blocks(state: TowerState) -> None:
    block_index = 0
    previous: Atom | None = None
    ordered = sorted(
        state.atoms,
        key=lambda atom: (atom.record["page"], atom.record["top"], atom.record["x0"], atom.record["extract_index"]),
    )
    for atom in ordered:
        role = projected_role(atom)
        flow = projected_flow(atom)
        if atom.kind == "table" or flow != "body":
            continued = atom.work.get("continued_from")
            source = next((item for item in state.atoms if item.id == continued), None) if continued else None
            if atom.kind == "table" and source is not None and source.work.get("block_id"):
                atom.work["block_id"] = source.work["block_id"]
            else:
                block_index += 1
                atom.work["block_id"] = f"b{block_index}"
            previous = atom
            continue
        continued = atom.work.get("continued_from")
        source = next((item for item in state.atoms if item.id == continued), None) if continued else None
        if role in {"title", "heading", "subheading"}:
            if source is not None and source.work.get("block_id") and atom.work.get("wrap_score", 0) >= 2.0:
                atom.work["block_id"] = source.work["block_id"]
            elif (
                previous is not None
                and previous.work.get("block_id")
                and atom.work.get("wrap_score", 0) >= 2.0
                and projected_role(previous) in {"title", "heading", "subheading"}
            ):
                atom.work["block_id"] = previous.work["block_id"]
            else:
                block_index += 1
                atom.work["block_id"] = f"b{block_index}"
            previous = atom
            continue
        if (
            source is not None
            and source.work.get("block_id")
            and atom.work.get("wrap_score", 0) >= 2.0
            and projected_role(source) == "body"
        ):
            atom.work["block_id"] = source.work["block_id"]
        elif (
            previous is not None
            and previous.work.get("block_id")
            and atom.work.get("wrap_score", 0) >= 2.0
            and projected_role(previous) in {"body", "heading", "subheading"}
        ):
            atom.work["block_id"] = previous.work["block_id"]
        elif (
            previous is not None
            and previous.work.get("block_id")
            and projected_role(previous) == "title"
            and similar_font(atom, previous, slack=1.0)
            and abs(vertical_gap(previous, atom)) <= max(float(previous.record["font_size"]) * 1.8, 22)
        ):
            atom.work["block_id"] = previous.work["block_id"]
            atom.work["role_scores"]["title"] = max(atom.work["role_scores"]["title"], 2.2)
        else:
            block_index += 1
            atom.work["block_id"] = f"b{block_index}"
        previous = atom


def order_reading(state: TowerState) -> None:
    ordered = sorted(
        state.atoms,
        key=lambda atom: (
            atom.record["page"],
            0 if projected_flow(atom) == "margin" else 1,
            atom.record["top"],
            atom.record["x0"],
            atom.record["extract_index"],
        ),
    )
    for index, atom in enumerate(ordered, start=1):
        atom.work["reading_index"] = index


def projected_role(atom: Atom) -> str:
    scores = atom.work.get("role_scores") or {}
    if atom.kind == "table":
        return "table"
    priority = {
        "page_number": 6,
        "running_header": 5,
        "title": 4,
        "heading": 3,
        "subheading": 2,
        "body": 1,
    }
    return max(scores, key=lambda axis: (scores[axis], priority.get(axis, 0)))


def projected_flow(atom: Atom) -> str:
    if atom.work.get("consumed"):
        return "consumed"
    role = projected_role(atom)
    if role in {"running_header", "page_number"}:
        return "margin"
    flow_scores = atom.work.get("flow_scores") or {}
    return "margin" if flow_scores.get("margin", 0) > flow_scores.get("body", 0) else "body"


def projected_heading_level(atom: Atom) -> int | None:
    role = projected_role(atom)
    if role == "title":
        return 1
    if role not in {"heading", "subheading"}:
        return None
    scores = atom.work.get("heading_level_scores") or {}
    level = max(scores, key=lambda item: scores[item])
    return int(level) if scores[level] > 0 else (1 if role == "heading" else 2)


def project_reading(state: TowerState) -> None:
    for atom in state.atoms:
        atom.reading = {
            "page": atom.record["page"],
            "flow": projected_flow(atom),
            "role": projected_role(atom),
            "heading_level": projected_heading_level(atom),
            "block_id": atom.work.get("block_id") or atom.id,
            "reading_index": atom.work.get("reading_index") or atom.record["extract_index"],
            "wrap_score": atom.work.get("wrap_score", 0.0),
            "continued_from": atom.work.get("continued_from") or atom.record.get("continued_from"),
        }


def word_text(word: dict[str, Any]) -> str:
    return str(word.get("text") or "").strip()


def is_numeric_word(word: dict[str, Any]) -> bool:
    text = word_text(word).replace(" ", "")
    if not text:
        return False
    if is_amount_text(text) or is_note_text(text) or is_short_numeric_token(text):
        return True
    return digit_ratio(text) >= 0.7 and len(text) <= 18 and not any("\u4e00" <= char <= "\u9fff" for char in text)


def cluster_anchors(values: list[float], tolerance: float = 12.0) -> list[float]:
    if not values:
        return []
    values = sorted(values)
    groups: list[list[float]] = [[values[0]]]
    for value in values[1:]:
        if abs(value - (sum(groups[-1]) / len(groups[-1]))) <= tolerance:
            groups[-1].append(value)
        else:
            groups.append([value])
    return [sum(group) / len(group) for group in groups]


def line_anchors(atom: Atom) -> list[float]:
    anchors = []
    for word in atom.record.get("words") or []:
        if is_numeric_word(word):
            anchors.append(float(word.get("x1") or word.get("x0") or 0))
        else:
            anchors.append(float(word.get("x0") or 0))
    return anchors


def is_note_word(word: dict[str, Any]) -> bool:
    return is_note_text(word_text(word))


def is_amount_word(word: dict[str, Any]) -> bool:
    return is_amount_text(word_text(word))


def project_header_to_columns(atom: Atom, columns: list[float]) -> list[str]:
    cells = [""] * len(columns)
    for word in sorted(atom.record.get("words") or [], key=lambda item: float(item.get("x0") or 0)):
        anchor = (float(word.get("x0") or 0) + float(word.get("x1") or 0)) / 2
        index = min(range(len(columns)), key=lambda item: abs(columns[item] - anchor))
        text = word_text(word)
        cells[index] = f"{cells[index]} {text}".strip() if cells[index] else text
    return cells


def project_line_to_columns(atom: Atom, columns: list[float], tolerance: float = 18.0) -> list[str]:
    if not has_amount(atom):
        return project_header_to_columns(atom, columns)
    cells = [""] * len(columns)
    words = sorted(atom.record.get("words") or [], key=lambda item: float(item.get("x0") or 0))
    label_words = []
    rest = []
    seen_value = False
    for word in words:
        if not seen_value and not is_amount_word(word) and not is_note_word(word):
            label_words.append(word)
        else:
            seen_value = True
            rest.append(word)
    if label_words:
        cells[0] = "".join(word_text(word) for word in label_words)
    for word in rest:
        anchor = float(word.get("x1") or word.get("x0") or 0)
        index = min(range(len(columns)), key=lambda item: abs(columns[item] - anchor))
        if index == 0 and len(columns) > 1:
            index = min(range(1, len(columns)), key=lambda item: abs(columns[item] - anchor))
        text = word_text(word)
        cells[index] = f"{cells[index]} {text}".strip() if cells[index] else text
    return cells


def has_amount(atom: Atom) -> bool:
    if is_amount_text(atom.text):
        return True
    return any(is_amount_word(word) for word in (atom.record.get("words") or []))


def spans_columns(atom: Atom) -> bool:
    words = word_list(atom)
    if len(words) < 2:
        return False
    span = float(words[-1].get("x1") or 0) - float(words[0].get("x0") or 0)
    model = page_model_for(atom)
    content_width = max(1.0, float(model.get("content_right") or 0) - float(model.get("content_left") or 0))
    return span >= content_width * 0.55 and float(atom.record.get("max_gap") or 0) >= 16


def is_section_label(atom: Atom) -> bool:
    model = page_model_for(atom)
    content_width = max(1.0, float(model.get("content_right") or 0) - float(model.get("content_left") or 0))
    return (
        not has_amount(atom)
        and line_width(atom) <= content_width * 0.28
        and near_content_left(atom, slack=18)
        and int(atom.record.get("word_count") or 0) <= 2
        and not atom.record.get("is_toc")
    )


def label_fragment(atom: Atom) -> bool:
    if atom.kind != "text" or projected_flow(atom) != "body":
        return False
    if looks_like_heading(atom) or atom.record.get("is_bullet") or is_section_label(atom):
        return False
    if is_header_line(atom):
        return False
    return (
        not has_amount(atom)
        and len(atom.text.strip()) >= 2
        and not spans_columns(atom)
        and near_content_left(atom, slack=28)
    )


def aligned_candidate(atom: Atom) -> bool:
    if atom.kind != "text" or projected_flow(atom) != "body":
        return False
    if looks_like_heading(atom) or atom.record.get("is_bullet") or atom.record.get("is_toc"):
        return False
    words = atom.record.get("words") or []
    if len(words) < 2:
        return False
    numeric = sum(1 for word in words if is_numeric_word(word))
    return has_amount(atom) and numeric >= 1 and (len(words) >= 3 or numeric >= 2) and float(atom.record.get("max_gap") or 0) >= 12


def group_aligned_lines(lines: list[Atom]) -> list[list[Atom]]:
    groups: list[list[Atom]] = []
    current: list[Atom] = []
    for atom in lines:
        if not current:
            current = [atom]
            continue
        gap = float(atom.record["top"] - current[-1].record["bottom"])
        if -1.0 <= gap <= 22.0:
            current.append(atom)
        else:
            if len(current) >= 4:
                groups.append(current)
            current = [atom]
    if len(current) >= 4:
        groups.append(current)
    return groups


def aligned_columns(group: list[Atom]) -> list[float]:
    anchors = [anchor for atom in group for anchor in line_anchors(atom)]
    return cluster_anchors(anchors, tolerance=14.0)


def aligned_quality(group: list[Atom], columns: list[float]) -> float:
    if len(columns) < 3:
        return 0.0
    hits = []
    for atom in group:
        row = project_line_to_columns(atom, columns)
        hits.append(sum(1 for cell in row if cell) / max(1, min(len(columns), len(atom.record.get("words") or []))))
    return sum(hits) / len(hits)


def cells_from_rows(rows: list[list[str]]) -> list[list[dict[str, Any]]]:
    cells = []
    for row_index, row in enumerate(rows):
        cells.append([
            {"text": cell, "rowIndex": row_index, "colIndex": col_index, "rowspan": 1, "colspan": 1}
            for col_index, cell in enumerate(row)
        ])
    return cells


def is_header_line(atom: Atom) -> bool:
    if looks_like_heading(atom) or is_section_label(atom) or has_amount(atom):
        return False
    if spans_columns(atom) or (len(atom.record.get("words") or []) >= 3 and float(atom.record.get("max_gap") or 0) >= 18):
        return True
    words = atom.record.get("words") or []
    return len(words) >= 2 and float(atom.record.get("max_gap") or 0) >= 18 and not near_content_left(atom, slack=40)


def collect_header_lines(page_lines: list[Atom], first: Atom) -> list[Atom]:
    if first not in page_lines:
        return []
    index = page_lines.index(first)
    headers: list[Atom] = []
    cursor = index - 1
    while cursor >= 0 and len(headers) < 3:
        atom = page_lines[cursor]
        gap = float((headers[0] if headers else first).record["top"] - atom.record["bottom"])
        if gap > 24:
            break
        if is_section_label(atom):
            cursor -= 1
            continue
        if is_header_line(atom) or (len(atom.record.get("words") or []) >= 3 and not has_amount(atom) and spans_columns(atom)):
            headers.insert(0, atom)
            cursor -= 1
            continue
        break
    return headers


def stitch_label_fragments(page_lines: list[Atom], group: list[Atom]) -> tuple[list[Atom], dict[str, str]]:
    prefixes: dict[str, str] = {}
    consumed_extra: list[Atom] = []
    if not group or group[0] not in page_lines:
        return consumed_extra, prefixes
    start = page_lines.index(group[0])
    end = page_lines.index(group[-1])
    pending: list[Atom] = []
    for atom in page_lines[max(0, start - 3):start]:
        if label_fragment(atom):
            pending.append(atom)
        elif not is_section_label(atom) and not is_header_line(atom):
            pending = []
    for atom in page_lines[start:end + 1]:
        if atom in group:
            if pending:
                prefixes[atom.id] = "".join(item.text.strip() for item in pending)
                consumed_extra.extend(pending)
                pending = []
            continue
        if label_fragment(atom):
            pending.append(atom)
    return consumed_extra, prefixes


def score_aligned_tables(state: TowerState) -> None:
    generated: list[Atom] = []
    for page in sorted(state.page_sizes):
        page_lines = [
            atom
            for atom in page_atoms(state, page)
            if atom.kind == "text" and projected_flow(atom) == "body"
        ]
        candidates = [atom for atom in page_lines if aligned_candidate(atom)]
        for group_index, group in enumerate(group_aligned_lines(candidates), start=1):
            headers = collect_header_lines(page_lines, group[0])
            extras, prefixes = stitch_label_fragments(page_lines, group)
            data_rows = list(group)
            group = headers + group
            columns = aligned_columns(data_rows)
            quality = aligned_quality(data_rows, columns)
            numeric_words = [
                word
                for atom in group
                for word in (atom.record.get("words") or [])
                if is_numeric_word(word)
            ]
            word_count = sum(len(atom.record.get("words") or []) for atom in group)
            numeric_ratio = len(numeric_words) / max(1, word_count)
            if len(columns) < 3 or quality < 0.72 or numeric_ratio < 0.30:
                continue
            rows = []
            for atom in group:
                row = project_line_to_columns(atom, columns)
                prefix = prefixes.get(atom.id)
                if prefix:
                    row[0] = f"{prefix}{row[0]}"
                rows.append(row)
            if sum(1 for row in rows if sum(1 for cell in row if cell) >= 3) < 3:
                continue
            keep = [index for index in range(len(columns)) if any(row[index] for row in rows)]
            if len(keep) >= 3:
                rows = [[row[index] for index in keep] for row in rows]
            first = group[0]
            table = Atom(
                id=f"aligned-p{page}-{group_index}",
                kind="table",
                text="\n".join(atom.text for atom in group),
                record={
                    "page": page,
                    "extract_index": first.record["extract_index"],
                    "x0": min(float(atom.record["x0"]) for atom in group),
                    "top": float(first.record["top"]),
                    "x1": max(float(atom.record["x1"]) for atom in group),
                    "bottom": float(group[-1].record["bottom"]),
                    "font_size": first.record["font_size"],
                    "page_width": first.record["page_width"],
                    "page_height": first.record["page_height"],
                    "words": [],
                    "cells": cells_from_rows(rows),
                    "semantic_table_id": f"aligned-p{page}-{group_index}",
                    "continued_from": None,
                    "continued_to": None,
                    "part_index": 1,
                    "part_count": 1,
                    "generated": True,
                    "table_kind": "aligned",
                    "source_ids": [atom.id for atom in group],
                    "page_model": first.record.get("page_model") or {},
                },
            )
            table.work = {
                "role_scores": {"title": 0.0, "heading": 0.0, "subheading": 0.0, "body": 1.0, "running_header": 0.0, "page_number": 0.0},
                "flow_scores": {"body": 1.0, "margin": 0.0},
                "heading_level_scores": {1: 0.0, 2: 0.0, 3: 0.0},
                "wrap_score": 0.0,
                "block_id": None,
                "column": 0,
                "continued_from": None,
                "consumed": False,
                "reasons": [{"axis": "aligned-table", "delta": quality, "reason": f"columns:{len(columns)}"}],
            }
            for atom in group + extras:
                atom.work["consumed"] = True
                atom.work["reasons"].append({"axis": "consumed", "delta": 1.0, "reason": table.id})
            generated.append(table)
    state.atoms.extend(generated)


PROGRAMS = (
    ("running_matter", score_running_matter),
    ("roles", score_roles),
    ("aligned_tables", score_aligned_tables),
    ("wraps", score_wraps),
    ("cross_page", score_cross_page),
    ("blocks", assign_blocks),
    ("order", order_reading),
)
