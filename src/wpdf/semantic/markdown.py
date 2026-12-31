#!/usr/bin/env python3
"""Merge semantic text and table JSON into an editable Markdown document."""
from __future__ import annotations

import argparse
import html
import json
from pathlib import Path
from statistics import median
from typing import Any


def clean_text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def join_inline_lines(text: str) -> str:
    lines = [line.strip() for line in clean_text(text).splitlines() if line.strip()]
    if not lines:
        return ""
    merged = lines[0]
    for line in lines[1:]:
        if merged and line and merged[-1].isascii() and line[0].isascii():
            merged += " " + line
        else:
            merged += line
    return merged


def source_page(source: dict[str, Any]) -> int:
    try:
        return int(source.get("page") or 0)
    except (TypeError, ValueError):
        return 0


def source_top(source: dict[str, Any]) -> float:
    bbox = source.get("bbox") or [0, 0, 0, 0]
    try:
        return float(bbox[1])
    except (IndexError, TypeError, ValueError):
        return 0.0


def bbox_top(element: dict[str, Any]) -> float:
    return float((element.get("bbox") or [0, 0, 0, 0])[1])


def bbox_bottom(element: dict[str, Any]) -> float:
    return float((element.get("bbox") or [0, 0, 0, 0])[3])


def is_page_number(element: dict[str, Any], page: dict[str, Any]) -> bool:
    text = clean_text(element.get("text"))
    bbox = element.get("bbox") or [0, 0, 0, 0]
    page_height = float(page.get("height") or 0)
    return text.isdigit() and page_height > 0 and float(bbox[1]) > page_height * 0.88


def is_aligned_candidate_line(element: dict[str, Any], page: dict[str, Any]) -> bool:
    if element.get("type") != "textBlock":
        return False
    if is_page_number(element, page):
        return False
    if bbox_top(element) < 65:
        return False
    words = element.get("words") or []
    return len(words) >= 3 and bool(clean_text(element.get("text")))


def word_positions(line: dict[str, Any]) -> list[float]:
    return [float(word["x0"]) for word in sorted(line.get("words") or [], key=lambda item: float(item.get("x0", 0)))]


def cluster_positions(values: list[float], tolerance: float = 8.0) -> list[float]:
    if not values:
        return []
    values = sorted(values)
    groups: list[list[float]] = [[values[0]]]
    for value in values[1:]:
        if abs(value - median(groups[-1])) <= tolerance:
            groups[-1].append(value)
        else:
            groups.append([value])
    return [median(group) for group in groups]


def line_column_hit_count(line: dict[str, Any], columns: list[float], tolerance: float = 12.0) -> int:
    hits = set()
    for x in word_positions(line):
        nearest = min(range(len(columns)), key=lambda index: abs(columns[index] - x))
        if abs(columns[nearest] - x) <= tolerance:
            hits.add(nearest)
    return len(hits)


def stable_columns(lines: list[dict[str, Any]]) -> list[float]:
    count_buckets: dict[int, list[dict[str, Any]]] = {}
    for line in lines:
        count_buckets.setdefault(len(line.get("words") or []), []).append(line)
    body_lines = max(count_buckets.values(), key=len)
    tolerance = 14.0 if len(body_lines[0].get("words") or []) >= 8 else 8.0
    return cluster_positions([x for line in body_lines for x in word_positions(line)], tolerance=tolerance)


def group_candidate_lines(lines: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    if not lines:
        return []
    groups: list[list[dict[str, Any]]] = []
    current = [lines[0]]
    for line in lines[1:]:
        gap = bbox_top(line) - bbox_bottom(current[-1])
        if -1.0 <= gap <= 32.0:
            current.append(line)
        else:
            if len(current) >= 3:
                groups.append(current)
            current = [line]
    if len(current) >= 3:
        groups.append(current)
    return groups


def candidate_quality(group: list[dict[str, Any]], columns: list[float]) -> float:
    if len(columns) < 3:
        return 0.0
    ratios = []
    for line in group:
        hits = line_column_hit_count(line, columns)
        ratios.append(hits / max(1, min(len(columns), len(line.get("words") or []))))
    return sum(ratios) / len(ratios)


def projected_quality(group: list[dict[str, Any]], columns: list[float]) -> float:
    if len(columns) < 3:
        return 0.0
    ratios = []
    for line in group:
        row = project_line_to_columns(line, columns)
        non_empty = sum(1 for cell in row if cell)
        ratios.append(non_empty / max(1, min(len(columns), len(line.get("words") or []))))
    return sum(ratios) / len(ratios)


def word_has_digit(word: dict[str, Any]) -> bool:
    return any(char.isdigit() for char in clean_text(word.get("text")))


def numeric_word_ratio(group: list[dict[str, Any]]) -> float:
    words = [word for line in group for word in (line.get("words") or [])]
    if not words:
        return 0.0
    return sum(1 for word in words if word_has_digit(word)) / len(words)


def projection_merge_loss(group: list[dict[str, Any]], columns: list[float]) -> float:
    word_count = sum(len(line.get("words") or []) for line in group)
    if word_count == 0:
        return 1.0
    projected_count = 0
    for line in group:
        row = project_line_to_columns(line, columns)
        projected_count += sum(1 for cell in row if cell)
    return max(0.0, (word_count - projected_count) / word_count)


def choose_aligned_columns(
    group: list[dict[str, Any]],
    tolerances: tuple[float, ...],
    min_projected_quality: float,
) -> list[float]:
    best_columns: list[float] = []
    best_score: tuple[float, float, float] | None = None
    max_word_count = max((len(line.get("words") or []) for line in group), default=0)
    numeric_ratio = numeric_word_ratio(group)
    numeric_bonus = 0.05 if numeric_ratio >= 0.50 else 0.0
    for tolerance in tolerances:
        columns = cluster_positions([x for line in group for x in word_positions(line)], tolerance=tolerance)
        if len(columns) < max_word_count:
            continue
        projected = projected_quality(group, columns)
        if projected + numeric_bonus < min_projected_quality:
            continue
        loss = projection_merge_loss(group, columns)
        score = (projected + numeric_bonus, -loss, -len(columns))
        if best_score is None or score > best_score:
            best_columns = columns
            best_score = score
    return best_columns


def wide_aligned_columns(group: list[dict[str, Any]], width: float, body_width: float) -> list[float]:
    word_counts = [len(line.get("words") or []) for line in group]
    if not (len(group) >= 3 and width >= 300 and width / body_width >= 0.85):
        return []
    if min(word_counts) < 3:
        return []

    return choose_aligned_columns(
        group,
        tolerances=(8.0, 10.0, 12.0, 14.0, 18.0, 24.0, 28.0, 34.0, 40.0),
        min_projected_quality=0.95,
    )


def dense_wide_aligned_columns(group: list[dict[str, Any]]) -> list[float]:
    return choose_aligned_columns(
        group,
        tolerances=(8.0, 10.0, 12.0, 14.0, 18.0, 22.0, 28.0, 34.0, 40.0, 46.0, 52.0),
        min_projected_quality=0.85,
    )


def candidate_bbox(lines: list[dict[str, Any]]) -> list[float]:
    return [
        min(float((line.get("bbox") or [0, 0, 0, 0])[0]) for line in lines),
        min(float((line.get("bbox") or [0, 0, 0, 0])[1]) for line in lines),
        max(float((line.get("bbox") or [0, 0, 0, 0])[2]) for line in lines),
        max(float((line.get("bbox") or [0, 0, 0, 0])[3]) for line in lines),
    ]


def page_body_width(page: dict[str, Any]) -> float:
    boxes = [
        element.get("bbox")
        for element in page.get("elements", [])
        if element.get("type") == "textBlock"
        and not is_page_number(element, page)
        and bbox_top(element) >= 65
        and clean_text(element.get("text"))
    ]
    if not boxes:
        return float(page.get("width") or 0)
    return max(float(box[2]) for box in boxes if box) - min(float(box[0]) for box in boxes if box)


def project_line_to_columns(line: dict[str, Any], columns: list[float]) -> list[str]:
    cells: list[list[str]] = [[] for _ in columns]
    if not columns:
        return []
    for word in sorted(line.get("words") or [], key=lambda item: float(item.get("x0", 0))):
        x = float(word.get("x0", 0))
        column_index = min(range(len(columns)), key=lambda index: abs(columns[index] - x))
        cells[column_index].append(clean_text(word.get("text")))
    return [join_inline_lines(" ".join(parts)) for parts in cells]


def markdown_table_escape(text: str) -> str:
    return clean_text(text).replace("|", "\\|")


def aligned_markdown_table(candidate: dict[str, Any]) -> str:
    rows = candidate["rows"]
    if not rows:
        return ""
    header = rows[0]
    body = rows[1:]
    parts = [
        f"<!-- aligned-table: {candidate['id']}; source: {','.join(candidate['sourceElementIds'])} -->",
        "",
        "| " + " | ".join(markdown_table_escape(cell) for cell in header) + " |",
        "| " + " | ".join("---" for _ in header) + " |",
    ]
    for row in body:
        parts.append("| " + " | ".join(markdown_table_escape(cell) for cell in row) + " |")
    return "\n".join(parts)


def aligned_html_table(candidate: dict[str, Any]) -> str:
    rows = candidate.get("rows") or []
    if not rows:
        return ""
    parts = [
        f"<!-- aligned-table: {candidate['id']}; "
        f"source: {','.join(candidate.get('sourceElementIds', []))} -->",
        "",
        "<table>",
    ]
    for row_index, row in enumerate(rows):
        tag = "th" if row_index == 0 else "td"
        cells = "".join(
            f"<{tag}>{html.escape(join_inline_lines(clean_text(cell)))}</{tag}>"
            for cell in row
        )
        parts.append(f"  <tr>{cells}</tr>")
    parts.append("</table>")
    return "\n".join(parts)


def find_header_line(page_lines: list[dict[str, Any]], group: list[dict[str, Any]], columns: list[float]) -> dict[str, Any] | None:
    group_top = bbox_top(group[0])
    group_box = candidate_bbox(group)
    group_width = max(1.0, group_box[2] - group_box[0])
    candidates = [
        line
        for line in page_lines
        if line not in group
        and len(line.get("words") or []) >= 3
        and 0 <= group_top - bbox_bottom(line) <= 50
        and (
            line_column_hit_count(line, columns) >= max(2, min(len(columns), len(line.get("words") or [])) - 1)
            or (
                len(line.get("words") or []) == len(columns)
                and (float((line.get("bbox") or [0, 0, 0, 0])[2]) - float((line.get("bbox") or [0, 0, 0, 0])[0])) / group_width >= 0.75
            )
        )
    ]
    if not candidates:
        return None
    return max(candidates, key=bbox_top)


def find_header_lines(page_lines: list[dict[str, Any]], group: list[dict[str, Any]], columns: list[float]) -> list[dict[str, Any]]:
    group_top = bbox_top(group[0])
    candidates = [
        line
        for line in page_lines
        if line not in group
        and len(line.get("words") or []) >= 2
        and 0 <= group_top - bbox_bottom(line) <= 40
    ]
    if not candidates:
        return []
    candidates.sort(key=bbox_top)
    selected = []
    for line in candidates:
        row = project_line_to_columns(line, columns)
        non_empty = sum(1 for cell in row if cell)
        coverage = (
            float((line.get("bbox") or [0, 0, 0, 0])[2])
            - float((line.get("bbox") or [0, 0, 0, 0])[0])
        ) / max(1.0, candidate_bbox(group)[2] - candidate_bbox(group)[0])
        if non_empty >= max(2, len(columns) - 1) or (len(line.get("words") or []) == len(columns) and coverage >= 0.75):
            selected.append(line)
    exact_headers = [line for line in selected if len(line.get("words") or []) == len(columns)]
    if exact_headers:
        return [exact_headers[-1]]
    dense_headers = [line for line in selected if len(columns) > 6 and len(line.get("words") or []) >= len(columns) - 1]
    if dense_headers:
        return [dense_headers[-1]]
    return selected[-3:]


def combine_header_rows(header_rows: list[list[str]]) -> list[str]:
    if not header_rows:
        return []
    column_count = max(len(row) for row in header_rows)
    padded = [row + [""] * (column_count - len(row)) for row in header_rows]
    return [
        join_inline_lines("\n".join(row[col_index] for row in padded if row[col_index]))
        for col_index in range(column_count)
    ]


def find_group_lines(page_lines: list[dict[str, Any]], header: dict[str, Any] | None, group: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not header:
        return []
    return [
        line
        for line in page_lines
        if line not in group
        and line is not header
        and bbox_bottom(header) <= bbox_top(line) <= bbox_top(group[0])
        and 1 <= len(line.get("words") or []) <= 2
    ]


def find_vertical_continuations(
    page_lines: list[dict[str, Any]],
    previous_line: dict[str, Any],
    current_line: dict[str, Any],
    columns: list[float],
    excluded_ids: set[str],
) -> list[tuple[int, dict[str, Any]]]:
    continuations: list[tuple[int, dict[str, Any]]] = []
    for line in page_lines:
        if (
            str(line.get("id")) in excluded_ids
            or line is previous_line
            or line is current_line
            or not (1 <= len(line.get("words") or []) <= 2)
            or not (bbox_bottom(previous_line) <= bbox_top(line) <= bbox_top(current_line))
        ):
            continue
        projected = project_line_to_columns(line, columns)
        non_empty_indices = [index for index, cell in enumerate(projected) if cell]
        if len(non_empty_indices) == 1:
            continuations.append((non_empty_indices[0], line))
    return continuations


def merge_cell_lines(upper: str, lower: str) -> str:
    if not upper:
        return lower
    if not lower:
        return upper
    return join_inline_lines(f"{upper}\n{lower}")


def project_lines_with_vertical_continuations(
    page_lines: list[dict[str, Any]],
    table_lines: list[dict[str, Any]],
    columns: list[float],
    excluded_ids: set[str] | None = None,
) -> tuple[list[list[str]], list[str], list[str]]:
    rows: list[list[str]] = []
    source_ids: list[str] = []
    skip_source_ids: list[str] = []
    consumed_ids = set(excluded_ids or set())
    previous_line: dict[str, Any] | None = None
    for line in table_lines:
        row = project_line_to_columns(line, columns)
        if previous_line is not None:
            continuations = find_vertical_continuations(page_lines, previous_line, line, columns, consumed_ids)
            for column_index, continuation in continuations:
                row[column_index] = merge_cell_lines(clean_text(continuation.get("text")), row[column_index])
                source_ids.append(str(continuation.get("id")))
                skip_source_ids.append(str(continuation.get("id")))
                consumed_ids.add(str(continuation.get("id")))
        rows.append(row)
        source_ids.append(str(line.get("id")))
        skip_source_ids.append(str(line.get("id")))
        consumed_ids.add(str(line.get("id")))
        previous_line = line
    return rows, source_ids, skip_source_ids


def build_aligned_table_candidates(
    wild: dict[str, Any],
    excluded_source_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    excluded_source_ids = excluded_source_ids or set()
    candidates = []
    for page in wild.get("pages", []):
        page_number = int(page.get("pageNumber") or 0)
        page_lines = sorted(
            [
                element
                for element in page.get("elements", [])
                if element.get("type") == "textBlock"
                and not is_page_number(element, page)
                and bbox_top(element) >= 65
                and clean_text(element.get("text"))
                and str(element.get("id")) not in excluded_source_ids
            ],
            key=bbox_top,
        )
        candidate_lines = [line for line in page_lines if is_aligned_candidate_line(line, page)]
        for group in group_candidate_lines(candidate_lines):
            columns = stable_columns(group)
            quality = candidate_quality(group, columns)
            box = candidate_bbox(group)
            width = box[2] - box[0]
            body_width = max(1.0, page_body_width(page))
            word_counts = [len(line.get("words") or []) for line in group]
            if len(group) >= 5 and max(word_counts) >= 10 and width >= 300 and width / body_width >= 0.65:
                wide_columns = dense_wide_aligned_columns(group)
                if (
                    wide_columns
                    and len(group[1].get("words") or []) >= 8
                    and min(len(line.get("words") or []) for line in group[2:]) >= 8
                ):
                    candidate_id = f"aligned-table-{page_number}-{len(candidates) + 1}"
                    header_lines = group[:2]
                    body_lines = group[2:]
                    rows = [combine_header_rows([project_line_to_columns(line, wide_columns) for line in header_lines])]
                    source_ids = [str(line.get("id")) for line in header_lines]
                    skip_source_ids = [str(line.get("id")) for line in header_lines]
                    body_rows, body_source_ids, body_skip_source_ids = project_lines_with_vertical_continuations(
                        page_lines,
                        body_lines,
                        wide_columns,
                        excluded_ids=set(source_ids),
                    )
                    rows.extend(body_rows)
                    source_ids.extend(body_source_ids)
                    skip_source_ids.extend(body_skip_source_ids)
                    if (
                        len(rows[0]) >= 2
                        and not rows[0][-1]
                        and any(row[-1] and not row[-2] for row in rows[1:])
                        and all((not row[-1]) or (row[-1] == "-" and not row[-2]) for row in rows[1:])
                    ):
                        for row in rows:
                            if row[-1] and not row[-2]:
                                row[-2] = row[-1]
                            row.pop()
                    candidates.append({
                        "kind": "alignedTable",
                        "id": candidate_id,
                        "page": page_number,
                        "top": bbox_top(group[1]),
                        "sourceElementIds": source_ids,
                        "skipSourceElementIds": skip_source_ids,
                        "rows": rows,
                        "markdown": aligned_markdown_table({
                            "id": candidate_id,
                            "sourceElementIds": source_ids,
                            "rows": rows,
                        }),
                    })
                    continue
            wide_low_columns = wide_aligned_columns(group, width, body_width)
            if (
                wide_low_columns
                and len(wide_low_columns) < len(columns)
                and quality >= 0.85
            ):
                columns = wide_low_columns
                quality = projected_quality(group, columns)
            header_lines = find_header_lines(page_lines, group, columns)
            row_count_ok = (
                len(group) >= 4
                or (len(group) >= 3 and len(header_lines) >= 1)
                or (len(group) >= 3 and width / body_width >= 0.85 and quality >= 0.95)
            )
            if not (row_count_ok and quality >= 0.95 and width >= 300 and width / body_width >= 0.65):
                if not (0.85 <= quality < 0.95):
                    continue
                if not wide_low_columns or len(wide_low_columns) >= len(columns):
                    continue
                candidate_id = f"aligned-table-{page_number}-{len(candidates) + 1}"
                rows, source_ids, skip_source_ids = project_lines_with_vertical_continuations(
                    page_lines,
                    group,
                    wide_low_columns,
                )
                candidates.append({
                    "kind": "alignedTable",
                    "id": candidate_id,
                    "page": page_number,
                    "top": bbox_top(group[0]),
                    "sourceElementIds": source_ids,
                    "skipSourceElementIds": skip_source_ids,
                    "rows": rows,
                    "markdown": aligned_markdown_table({
                        "id": candidate_id,
                        "sourceElementIds": source_ids,
                        "rows": rows,
                    }),
                })
                continue

            header = header_lines[-1] if header_lines else find_header_line(page_lines, group, columns)
            table_lines = []
            source_ids = []
            skip_source_ids = []
            if header_lines:
                table_lines.extend(header_lines)
            else:
                table_lines.append(group[0])
                group = group[1:]

            group_lines = find_group_lines(page_lines, header, group)
            rows = [combine_header_rows([project_line_to_columns(line, columns) for line in table_lines])]
            for line in table_lines:
                source_ids.append(str(line.get("id")))
                skip_source_ids.append(str(line.get("id")))
            for group_line in group_lines:
                rows.append([clean_text(group_line.get("text")), *([""] * (len(columns) - 1))])
                source_ids.append(str(group_line.get("id")))
                skip_source_ids.append(str(group_line.get("id")))
            excluded_continuation_ids = set(source_ids)
            previous_line = table_lines[0]
            for line in group:
                row = project_line_to_columns(line, columns)
                continuations = find_vertical_continuations(page_lines, previous_line, line, columns, excluded_continuation_ids)
                if continuations:
                    for column_index, continuation in continuations:
                        continuation_text = clean_text(continuation.get("text"))
                        row[column_index] = merge_cell_lines(continuation_text, row[column_index])
                        source_ids.append(str(continuation.get("id")))
                        skip_source_ids.append(str(continuation.get("id")))
                        excluded_continuation_ids.add(str(continuation.get("id")))
                rows.append(row)
                source_ids.append(str(line.get("id")))
                skip_source_ids.append(str(line.get("id")))
                excluded_continuation_ids.add(str(line.get("id")))
                previous_line = line

            if len(rows) < 3:
                continue
            candidates.append({
                "kind": "alignedTable",
                "id": f"aligned-table-{page_number}-{len(candidates) + 1}",
                "page": page_number,
                "top": bbox_top(table_lines[0]),
                "sourceElementIds": source_ids,
                "skipSourceElementIds": skip_source_ids,
                "rows": rows,
                "markdown": aligned_markdown_table({
                    "id": f"aligned-table-{page_number}-{len(candidates) + 1}",
                    "sourceElementIds": source_ids,
                    "rows": rows,
                }),
            })
    return candidates


def markdown_for_text(block: dict[str, Any]) -> str:
    role = str(block.get("role") or "paragraph")
    text = clean_text(block.get("text"))
    if not text:
        return ""
    if role == "runningHeader":
        return ""
    if role == "tocEntry":
        toc = block.get("toc") or {}
        level = max(1, int(toc.get("level") or 1))
        indent = "  " * (level - 1)
        return (
            f"{indent}{clean_text(toc.get('label') or text)}"
            f" …… {clean_text(toc.get('pageLabel'))}"
        )
    if role == "metadata":
        return text
    if role == "title":
        return f"# {text}"
    if role == "heading":
        return f"## {text}"
    if role == "subheading":
        return f"### {text}"
    return text


def source_line_ids(block: dict[str, Any]) -> list[str]:
    source = block.get("source") or {}
    element_ids = [str(element_id) for element_id in source.get("elementIds", []) if element_id]
    lines = block.get("lines") or []
    if len(element_ids) == len(lines):
        return element_ids
    if source.get("elementId") and len(lines) == 1:
        return [str(source.get("elementId"))]
    return []


def markdown_for_text_with_skips(block: dict[str, Any], skip_source_ids: set[str]) -> str:
    ids = block_source_ids(block)
    skipped = ids & skip_source_ids
    if not skipped:
        return markdown_for_text(block)
    if ids and ids <= skip_source_ids:
        return ""

    line_ids = source_line_ids(block)
    lines = block.get("lines") or []
    if not line_ids or len(line_ids) != len(lines):
        # If source ids cannot be mapped one-to-one to visual lines, keep the
        # original text block instead of dropping content by inference.
        return markdown_for_text(block)

    kept_lines = [
        clean_text(line.get("text"))
        for line_id, line in zip(line_ids, lines)
        if line_id not in skip_source_ids and clean_text(line.get("text"))
    ]
    if not kept_lines:
        return ""
    filtered = dict(block)
    filtered["text"] = "".join(kept_lines)
    return markdown_for_text(filtered)


def table_cell_to_html(cell: dict[str, Any], tag: str) -> str:
    attrs = []
    colspan = int(cell.get("colspan", 1) or 1)
    rowspan = int(cell.get("rowspan", 1) or 1)
    if colspan > 1:
        attrs.append(f'colspan="{colspan}"')
    if rowspan > 1:
        attrs.append(f'rowspan="{rowspan}"')
    text = html.escape(join_inline_lines(clean_text(cell.get("text"))))
    attr_text = f" {' '.join(attrs)}" if attrs else ""
    return f"<{tag}{attr_text}>{text}</{tag}>"


def is_header_row(row: list[dict[str, Any]], row_index: int, row_count: int) -> bool:
    texts = [clean_text(cell.get("text")) for cell in row]
    has_number = any(any(char.isdigit() for char in text) for text in texts)
    if row_index == 0:
        return not (row_count == 1 and has_number)
    return not has_number and row_index <= 1


def markdown_for_table(table: dict[str, Any]) -> str:
    rows = table.get("cells") or []
    if not rows:
        return ""
    comment_parts = [
        f"table: {table.get('id')}",
        f"semanticTableId: {table.get('semanticTableId') or table.get('id')}",
        f"part: {table.get('partIndex', 1)}/{table.get('partCount', 1)}",
    ]
    if table.get("continuedFrom"):
        comment_parts.append(f"continuedFrom: {table.get('continuedFrom')}")
    if table.get("continuedTo"):
        comment_parts.append(f"continuedTo: {table.get('continuedTo')}")
    parts = ["<!-- " + "; ".join(comment_parts) + " -->", "", "<table>"]
    for row_index, row in enumerate(rows):
        tag = "th" if is_header_row(row, row_index, len(rows)) else "td"
        cells = "".join(table_cell_to_html(cell, tag) for cell in row)
        parts.append(f"  <tr>{cells}</tr>")
    parts.append("</table>")
    return "\n".join(parts)


def semantic_table_comment(table: dict[str, Any]) -> str:
    comment_parts = [
        f"table: {table.get('id')}",
        f"semanticTableId: {table.get('semanticTableId') or table.get('id')}",
        f"part: {table.get('partIndex', 1)}/{table.get('partCount', 1)}",
    ]
    if table.get("continuedFrom"):
        comment_parts.append(f"continuedFrom: {table.get('continuedFrom')}")
    if table.get("continuedTo"):
        comment_parts.append(f"continuedTo: {table.get('continuedTo')}")
    return "<!-- " + "; ".join(comment_parts) + " -->"


def semantic_table_grid(table: dict[str, Any]) -> list[list[str]]:
    cell_rows = table.get("cells") or []
    column_count = len(table.get("columns") or [])
    row_count = len(cell_rows)
    for row in cell_rows:
        for cell in row:
            column_count = max(
                column_count,
                int(cell.get("colIndex", 0) or 0)
                + max(1, int(cell.get("colspan", 1) or 1)),
            )
            row_count = max(
                row_count,
                int(cell.get("rowIndex", 0) or 0)
                + max(1, int(cell.get("rowspan", 1) or 1)),
            )
    if row_count <= 0 or column_count <= 0:
        return []
    grid = [["" for _ in range(column_count)] for _ in range(row_count)]
    for row in cell_rows:
        for cell in row:
            row_index = int(cell.get("rowIndex", 0) or 0)
            col_index = int(cell.get("colIndex", 0) or 0)
            if row_index < row_count and col_index < column_count:
                grid[row_index][col_index] = join_inline_lines(clean_text(cell.get("text")))
    return grid


def markdown_pipe_rows(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    column_count = max(len(row) for row in rows)
    padded = [row + [""] * (column_count - len(row)) for row in rows]
    parts = [
        "| " + " | ".join(markdown_table_escape(cell) for cell in padded[0]) + " |",
        "| " + " | ".join("---" for _ in range(column_count)) + " |",
    ]
    parts.extend(
        "| " + " | ".join(markdown_table_escape(cell) for cell in row) + " |"
        for row in padded[1:]
    )
    return "\n".join(parts)


def markdown_pipe_for_table(table: dict[str, Any]) -> str:
    rendered = markdown_pipe_rows(semantic_table_grid(table))
    if not rendered:
        return ""
    return f"{semantic_table_comment(table)}\n\n{rendered}"


def render_semantic_table(table: dict[str, Any], table_format: str) -> str:
    if table_format == "markdown":
        return markdown_pipe_for_table(table)
    return markdown_for_table(table)


def render_aligned_table(table: dict[str, Any], table_format: str) -> str:
    if table_format == "html":
        return aligned_html_table(table)
    return table.get("markdown") or aligned_markdown_table(table)


def block_source_ids(block: dict[str, Any]) -> set[str]:
    source = block.get("source") or {}
    ids = {str(source.get("elementId"))} if source.get("elementId") else set()
    ids.update(str(element_id) for element_id in source.get("elementIds", []) if element_id)
    return ids


def collect_items(
    text_doc: dict[str, Any],
    table_doc: dict[str, Any],
    aligned_tables: list[dict[str, Any]] | None = None,
    table_format: str = "mixed",
) -> list[dict[str, Any]]:
    if table_format not in {"mixed", "html", "markdown"}:
        raise ValueError(f"不支持的表格输出格式：{table_format}")
    items = []
    aligned_tables = aligned_tables or []
    aligned_source_ids = {
        source_id
        for table in aligned_tables
        for source_id in table.get("skipSourceElementIds", table.get("sourceElementIds", []))
    }
    for block in text_doc.get("blocks", []):
        source = block.get("source") or {}
        markdown = markdown_for_text_with_skips(block, aligned_source_ids)
        items.append({
            "kind": "text",
            "page": source_page(source),
            "top": source_top(source),
            "id": block.get("id") or source.get("elementId") or "",
            "markdown": markdown,
        })
    for table in table_doc.get("tables", []):
        source = table.get("source") or {}
        items.append({
            "kind": "table",
            "page": source_page(source),
            "top": source_top(source),
            "id": table.get("id") or source.get("elementId") or "",
            "markdown": render_semantic_table(table, table_format),
        })
    for table in aligned_tables:
        items.append({
            "kind": "alignedTable",
            "page": int(table.get("page") or 0),
            "top": float(table.get("top") or 0),
            "id": table.get("id") or "",
            "markdown": render_aligned_table(table, table_format),
        })
    return sorted(items, key=lambda item: (item["page"], item["top"], 0 if item["kind"] == "text" else 1, str(item["id"])))


def write_markdown(items: list[dict[str, Any]], output_path: Path, title: str) -> None:
    parts = [f"<!-- Semantic Markdown extracted from {title} -->", ""]
    current_page = None
    for item in items:
        markdown = clean_text(item.get("markdown"))
        if not markdown:
            continue
        if item["page"] != current_page:
            current_page = item["page"]
            parts.extend([f"<!-- page {current_page} -->", ""])
        parts.extend([markdown, ""])
    output_path.write_text("\n".join(parts).rstrip() + "\n", encoding="utf-8")


def default_tables_path(text_path: Path) -> Path:
    return text_path.with_name(text_path.name.replace(".wild.text.semantic.json", ".wild.tables.semantic.json"))


def main() -> int:
    parser = argparse.ArgumentParser(description="Merge wild semantic text and tables into Markdown.")
    parser.add_argument("text_json", type=Path)
    parser.add_argument("--tables-json", type=Path, default=None)
    parser.add_argument("--wild-json", type=Path, default=None, help="Optional wild JSON for MD-only aligned text table detection.")
    parser.add_argument("--md", type=Path, default=None)
    parser.add_argument(
        "--table-format",
        choices=("mixed", "html", "markdown"),
        default="mixed",
        help="Markdown 文档中的表格序列化方式，默认 lattice 用 HTML、aligned 用 pipe table。",
    )
    args = parser.parse_args()

    text_path = args.text_json.resolve()
    tables_path = args.tables_json.resolve() if args.tables_json else default_tables_path(text_path).resolve()
    output_path = args.md.resolve() if args.md else text_path.with_name(text_path.name.replace(".wild.text.semantic.json", ".wild.semantic.md"))

    text_doc = json.loads(text_path.read_text(encoding="utf-8"))
    table_doc = json.loads(tables_path.read_text(encoding="utf-8"))
    aligned_tables = []
    if args.wild_json:
        wild = json.loads(args.wild_json.resolve().read_text(encoding="utf-8"))
        toc_source_ids = {
            source_id
            for block in text_doc.get("blocks", [])
            if block.get("claimedBy") == "toc"
            for source_id in block_source_ids(block)
        }
        aligned_tables = build_aligned_table_candidates(wild, toc_source_ids)
        print(f"Detected {len(aligned_tables)} aligned text tables")
    write_markdown(
        collect_items(text_doc, table_doc, aligned_tables, args.table_format),
        output_path,
        Path(text_doc.get("source") or text_path).name,
    )
    print(f"Wrote {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
