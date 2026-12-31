#!/usr/bin/env python3
"""Normalize pdf_extractor structure JSON into a beta wild geometry draft.

This adapter is intentionally conservative:
- text blocks stay text blocks
- extracted tables stay table blocks with table_data
- images become placeholders with bbox only
- line/rect decorations are preserved as optional geometry
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from ..characters import semantic_text
from ..spacing import compose_visual_lines


EDGE_MERGE_TOLERANCE = 1.5
WORD_ASSIGNMENT_TOLERANCE = 0.0


def clean_table_rows(rows: list[list[Any]]) -> list[list[str]]:
    cleaned: list[list[str]] = []
    for row in rows or []:
        cleaned.append(["" if cell is None else str(cell) for cell in row])
    return cleaned


def numeric_text_ratio(text: str) -> float:
    compact = "".join(char for char in text if not char.isspace())
    if not compact:
        return 0.0
    numeric_chars = sum(1 for char in compact if char.isdigit() or char in ",.%-+/()（）")
    return numeric_chars / len(compact)


def is_body_anchor_row(row: list[str]) -> bool:
    non_empty = [cell for cell in row if cell.strip()]
    if len(non_empty) < 3:
        return False
    numeric_like = [
        cell
        for cell in non_empty[1:]
        if any(char.isdigit() for char in cell) and numeric_text_ratio(cell) >= 0.55
    ]
    return len(numeric_like) >= 2


def infer_body_start_row(rows: list[list[str]]) -> int:
    for row_index, row in enumerate(rows):
        if is_body_anchor_row(row):
            return row_index
    return min(1, len(rows))


def merge_text_parts(*parts: str) -> str:
    return "\n".join(part for part in parts if part.strip())


def geometry_row_count(element: dict[str, Any]) -> int:
    bbox = element.get("bbox") or [0, 0, 0, 0]
    _, top, _, bottom = [float(v) for v in bbox]
    y_positions = [top, bottom]
    for geometry in element.get("geometries", []):
        if geometry.get("geom_type") != "line_horizontal":
            continue
        y = float(geometry.get("top", geometry.get("bottom", top)))
        if top - 2 <= y <= bottom + 2:
            y_positions.append(min(max(y, top), bottom))
    return max(0, len(unique_positions(y_positions)) - 1)


def collapse_stacked_header_rows(element: dict[str, Any], rows: list[list[str]]) -> list[list[str]]:
    """Merge layout-split header lines into one semantic header row.

    Some Chinese PDF tables center multi-line headers by emitting each visual
    header line as a separate table_data row, even though the table grid has a
    single physical header band. When the rule geometry says "one header row",
    keep the text as newlines inside cells instead of manufacturing rows.
    """
    if len(rows) <= 2:
        return rows
    body_start = infer_body_start_row(rows)
    if body_start <= 1:
        return rows
    physical_rows = geometry_row_count(element)
    expected_after_collapse = len(rows) - body_start + 1
    if physical_rows != expected_after_collapse:
        return rows

    column_count = max((len(row) for row in rows), default=0)
    padded = [row + [""] * (column_count - len(row)) for row in rows]
    header = [
        merge_text_parts(*(padded[row_index][col_index] for row_index in range(body_start)))
        for col_index in range(column_count)
    ]
    return [header, *padded[body_start:]]


def compress_phantom_columns(rows: list[list[str]]) -> tuple[list[list[str]], list[list[int]]]:
    """Collapse whole-table phantom columns used to center Chinese table headers.

    Some PDF exports encode a centered header as adjacent complementary columns:
    one column carries the header text while the neighbouring column carries body
    values. Treat those pairs as one semantic column. Fully empty columns are
    dropped as layout-only columns.
    """
    column_count = max((len(row) for row in rows), default=0)
    if column_count <= 1:
        return rows, [[index] for index in range(column_count)]

    padded = [row + [""] * (column_count - len(row)) for row in rows]
    body_start = infer_body_start_row(padded)
    header_rows = padded[:body_start]
    body_rows = padded[body_start:]

    def non_empty_count(row_set: list[list[str]], col_index: int) -> int:
        return sum(1 for row in row_set if row[col_index].strip())

    all_non_empty = [non_empty_count(padded, index) for index in range(column_count)]
    header_non_empty = [non_empty_count(header_rows, index) for index in range(column_count)]
    body_non_empty = [non_empty_count(body_rows, index) for index in range(column_count)]

    groups: list[list[int]] = []
    index = 0
    while index < column_count:
        if all_non_empty[index] == 0:
            index += 1
            continue
        if index + 1 < column_count and all_non_empty[index + 1] > 0:
            current_header_only = header_non_empty[index] > 0 and body_non_empty[index] == 0
            current_body_only = header_non_empty[index] == 0 and body_non_empty[index] > 0
            next_header_only = header_non_empty[index + 1] > 0 and body_non_empty[index + 1] == 0
            next_body_only = header_non_empty[index + 1] == 0 and body_non_empty[index + 1] > 0
            if (current_header_only and next_body_only) or (current_body_only and next_header_only):
                groups.append([index, index + 1])
                index += 2
                continue
        groups.append([index])
        index += 1

    if all(len(group) == 1 and group[0] == group_index for group_index, group in enumerate(groups)):
        return rows, groups

    compressed_rows = []
    for row in padded:
        compressed_rows.append([
            merge_text_parts(*(row[col_index] for col_index in group))
            for group in groups
        ])
    return compressed_rows, groups


def infer_table_rows(element: dict[str, Any], rows: list[list[str]]) -> list[dict[str, float]]:
    """Infer physical row heights from table horizontal rules."""
    bbox = element.get("bbox") or [0, 0, 0, 0]
    _, top, _, bottom = [float(v) for v in bbox]
    table_height = max(1.0, bottom - top)
    expected_rows = len(rows)
    if expected_rows == 0:
        return []

    y_positions = [top, bottom]
    for geometry in element.get("geometries", []):
        if geometry.get("geom_type") != "line_horizontal":
            continue
        y = float(geometry.get("top", geometry.get("bottom", top)))
        if top - 2 <= y <= bottom + 2:
            y_positions.append(min(max(y, top), bottom))

    edges = unique_positions(y_positions)
    if len(edges) != expected_rows + 1:
        step = table_height / expected_rows
        edges = [top + step * index for index in range(expected_rows + 1)]

    row_meta: list[dict[str, float]] = []
    for index in range(len(edges) - 1):
        row_top = edges[index]
        row_bottom = edges[index + 1]
        height = max(0.1, row_bottom - row_top)
        row_meta.append({
            "y0": row_top,
            "y1": row_bottom,
            "height": height,
            "ratio": height / table_height,
        })
    return row_meta


def infer_geometry_row_meta(element: dict[str, Any]) -> list[dict[str, float]]:
    """Build physical rows directly from horizontal table rules."""
    bbox = element.get("bbox") or [0, 0, 0, 0]
    _, top, _, bottom = [float(v) for v in bbox]
    table_height = max(1.0, bottom - top)
    y_positions = [top, bottom]

    for geometry in element.get("geometries", []):
        if geometry.get("geom_type") != "line_horizontal":
            if geometry.get("geom_type") == "rect" and geometry.get("stroke"):
                for y in (geometry.get("top"), geometry.get("bottom")):
                    if y is None:
                        continue
                    y_value = float(y)
                    if top - 2 <= y_value <= bottom + 2:
                        y_positions.append(min(max(y_value, top), bottom))
            continue
        y = float(geometry.get("top", geometry.get("bottom", top)))
        if top - 2 <= y <= bottom + 2:
            y_positions.append(min(max(y, top), bottom))

    edges = unique_positions(y_positions)
    if len(edges) <= 1:
        return []

    row_meta: list[dict[str, float]] = []
    for row_top, row_bottom in zip(edges, edges[1:]):
        height = max(0.1, row_bottom - row_top)
        row_meta.append({
            "y0": row_top,
            "y1": row_bottom,
            "height": height,
            "ratio": height / table_height,
        })
    return row_meta


def boundary_has_horizontal_rule(
    element: dict[str, Any],
    boundary_y: float,
    col_left: float,
    col_right: float,
    tolerance: float = EDGE_MERGE_TOLERANCE,
) -> bool:
    required_overlap = max(1.0, (col_right - col_left) * 0.5)
    for geometry in element.get("geometries", []):
        if geometry.get("geom_type") != "line_horizontal":
            if geometry.get("geom_type") == "rect" and geometry.get("stroke"):
                line_left = float(geometry.get("x0", col_left))
                line_right = float(geometry.get("x1", col_right))
                for y_value in (geometry.get("top"), geometry.get("bottom")):
                    if y_value is None or abs(float(y_value) - boundary_y) > tolerance:
                        continue
                    overlap = min(line_right, col_right) - max(line_left, col_left)
                    if overlap >= required_overlap:
                        return True
            continue
        y = float(geometry.get("top", geometry.get("bottom", boundary_y)))
        if abs(y - boundary_y) > tolerance:
            continue
        line_left = float(geometry.get("x0", col_left))
        line_right = float(geometry.get("x1", col_right))
        overlap = min(line_right, col_right) - max(line_left, col_left)
        if overlap >= required_overlap:
            return True
    return False


def nearest_edge_index(columns: list[dict[str, float]], x: float) -> int:
    if not columns:
        return 0
    edges = [columns[0]["x0"]] + [column["x1"] for column in columns]
    return min(range(len(edges)), key=lambda index: abs(edges[index] - x))


def vertical_line_crosses_row(geometry: dict[str, Any], row_top: float, row_bottom: float) -> bool:
    if geometry.get("geom_type") not in {"line_vertical", "virtual_line"}:
        return False
    line_top = float(geometry.get("top", row_top))
    line_bottom = float(geometry.get("bottom", row_bottom))
    row_mid = (row_top + row_bottom) / 2
    return line_top <= row_mid <= line_bottom


def row_segments(
    element: dict[str, Any],
    columns: list[dict[str, float]],
    row: dict[str, float],
) -> list[dict[str, int]]:
    if not columns:
        return []

    bbox = element.get("bbox") or [columns[0]["x0"], 0, columns[-1]["x1"], 0]
    left = float(bbox[0])
    right = float(bbox[2])
    x_positions = [left, right]

    for geometry in element.get("geometries", []):
        if geometry.get("geom_type") == "rect" and geometry.get("stroke"):
            line_top = float(geometry.get("top", row["y0"]))
            line_bottom = float(geometry.get("bottom", row["y1"]))
            row_mid = (row["y0"] + row["y1"]) / 2
            if line_top <= row_mid <= line_bottom:
                for x in (geometry.get("x0"), geometry.get("x1")):
                    if x is None:
                        continue
                    x_value = float(x)
                    if left - 2 <= x_value <= right + 2:
                        x_positions.append(min(max(x_value, left), right))
            continue
        if not vertical_line_crosses_row(geometry, row["y0"], row["y1"]):
            continue
        x = float(geometry.get("x0", geometry.get("x1", left)))
        if left - 2 <= x <= right + 2:
            x_positions.append(min(max(x, left), right))

    active_edges = unique_positions(x_positions)
    segments: list[dict[str, int]] = []
    for left_edge, right_edge in zip(active_edges, active_edges[1:]):
        start = nearest_edge_index(columns, left_edge)
        end = nearest_edge_index(columns, right_edge)
        if end <= start:
            continue
        segments.append({"colIndex": start, "colspan": end - start})
    return segments


def cells_from_row_segments(
    row_index: int,
    padded: list[str],
    segments: list[dict[str, int]],
) -> list[dict[str, Any]]:
    non_empty = [(index, text) for index, text in enumerate(padded) if text.strip()]
    cells: list[dict[str, Any]] = []

    if len(non_empty) == len(padded) and len(segments) < len(non_empty):
        return [
            {
                "text": text,
                "rowIndex": row_index,
                "colIndex": col_index,
                "colspan": 1,
                "rowspan": 1,
            }
            for col_index, text in enumerate(padded)
        ]

    if len(non_empty) == len(segments):
        for segment, (_, text) in zip(segments, non_empty):
            cells.append({
                "text": text,
                "rowIndex": row_index,
                "colIndex": segment["colIndex"],
                "colspan": segment["colspan"],
                "rowspan": 1,
            })
        return cells

    for segment in segments:
        start = segment["colIndex"]
        end = start + segment["colspan"]
        texts = [padded[index] for index in range(start, min(end, len(padded))) if padded[index].strip()]
        cells.append({
            "text": "\n".join(texts),
            "rowIndex": row_index,
            "colIndex": start,
            "colspan": segment["colspan"],
            "rowspan": 1,
        })
    return cells


def words_inside_cell(
    words: list[dict[str, Any]],
    left: float,
    top: float,
    right: float,
    bottom: float,
    tolerance: float = WORD_ASSIGNMENT_TOLERANCE,
) -> list[dict[str, Any]]:
    inside = []
    for word in words:
        try:
            center_x = (float(word["x0"]) + float(word["x1"])) / 2
            center_y = (float(word["top"]) + float(word["bottom"])) / 2
        except (KeyError, TypeError, ValueError):
            continue
        if left - tolerance <= center_x <= right + tolerance and top - tolerance <= center_y <= bottom + tolerance:
            inside.append(word)
    return sorted(inside, key=lambda item: (float(item.get("top", 0)), float(item.get("x0", 0))))


def normalize_color(value: Any) -> list[float] | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        channel = max(0.0, min(1.0, float(value)))
        return [channel, channel, channel]
    if isinstance(value, (list, tuple)):
        if len(value) == 1:
            return normalize_color(value[0])
        if len(value) >= 3:
            try:
                channels = [float(value[index]) for index in range(3)]
            except (TypeError, ValueError):
                return None
            if max(channels) > 1:
                channels = [channel / 255.0 for channel in channels]
            return [max(0.0, min(1.0, channel)) for channel in channels]
    return None


def color_luminance(color: list[float]) -> float:
    return 0.2126 * color[0] + 0.7152 * color[1] + 0.0722 * color[2]


def bbox_overlap_area(a: list[float], b: list[float]) -> float:
    left = max(a[0], b[0])
    top = max(a[1], b[1])
    right = min(a[2], b[2])
    bottom = min(a[3], b[3])
    if right <= left or bottom <= top:
        return 0.0
    return (right - left) * (bottom - top)


def filled_background_rects(element: dict[str, Any]) -> list[dict[str, Any]]:
    rects = []
    for geometry in element.get("geometries", []):
        if geometry.get("geom_type") != "rect" or not geometry.get("fill"):
            continue
        try:
            box = [
                float(geometry["x0"]),
                float(geometry["top"]),
                float(geometry["x1"]),
                float(geometry.get("bottom", geometry["top"])),
            ]
        except (KeyError, TypeError, ValueError):
            continue
        width = max(0.0, box[2] - box[0])
        height = max(0.0, box[3] - box[1])
        if width < 4.0 or height < 4.0:
            continue
        color = normalize_color(geometry.get("non_stroking_color"))
        if not color:
            continue
        # Very dark thin rects are usually borders; very white rects are paper/background.
        if color_luminance(color) >= 0.97:
            continue
        rects.append({"bbox": box, "color": color, "area": width * height})
    return rects


def cell_bbox_from_indices(
    columns: list[dict[str, float]],
    row_meta: list[dict[str, float]],
    cell: dict[str, Any],
) -> list[float] | None:
    col_index = int(cell.get("colIndex", 0) or 0)
    row_index = int(cell.get("rowIndex", 0) or 0)
    colspan = int(cell.get("colspan", 1) or 1)
    rowspan = int(cell.get("rowspan", 1) or 1)
    if col_index < 0 or row_index < 0:
        return None
    if col_index + colspan > len(columns) or row_index + rowspan > len(row_meta):
        return None
    return [
        columns[col_index]["x0"],
        row_meta[row_index]["y0"],
        columns[col_index + colspan - 1]["x1"],
        row_meta[row_index + rowspan - 1]["y1"],
    ]


def apply_cell_backgrounds(
    element: dict[str, Any],
    cells: list[list[dict[str, Any]]],
    columns: list[dict[str, float]],
    row_meta: list[dict[str, float]],
) -> list[list[dict[str, Any]]]:
    background_rects = filled_background_rects(element)
    if not background_rects:
        return cells
    for row in cells:
        for cell in row:
            cell_box = cell_bbox_from_indices(columns, row_meta, cell)
            if not cell_box:
                continue
            cell_area = max(1.0, (cell_box[2] - cell_box[0]) * (cell_box[3] - cell_box[1]))
            best = None
            best_coverage = 0.0
            for rect in background_rects:
                coverage = bbox_overlap_area(cell_box, rect["bbox"]) / cell_area
                if coverage > best_coverage:
                    best = rect
                    best_coverage = coverage
            if best and best_coverage >= 0.45:
                color = best["color"]
                cell["backgroundColor"] = color
                if color_luminance(color) < 0.45:
                    cell["color"] = [1.0, 1.0, 1.0]
    return cells


def words_to_cell_text(words: list[dict[str, Any]]) -> str:
    if not words:
        return ""

    def same_visual_line(left: dict[str, Any], right: dict[str, Any]) -> bool:
        left_top = float(left.get("top", 0))
        left_bottom = float(left.get("bottom", left_top))
        right_top = float(right.get("top", 0))
        right_bottom = float(right.get("bottom", right_top))
        overlap = min(left_bottom, right_bottom) - max(left_top, right_top)
        minimum_height = max(
            0.1,
            min(left_bottom - left_top, right_bottom - right_top),
        )
        return overlap >= minimum_height * 0.5

    lines: list[list[dict[str, Any]]] = []
    for word in words:
        if not lines or not any(same_visual_line(word, member) for member in lines[-1]):
            lines.append([word])
        else:
            lines[-1].append(word)
    # Font metadata is not reliable for mixed Wingdings/CJK runs, so perform
    # code-point normalization only after geometry-aware spacing is complete.
    return semantic_text(compose_visual_lines(lines))


def has_label_text(text: str) -> bool:
    numeric_chars = set("0123456789,.%-+/()（）:：")
    return any(not char.isspace() and char not in numeric_chars for char in text)


def is_numeric_suffix(text: str) -> bool:
    stripped = text.strip()
    if not stripped or not any(char.isdigit() for char in stripped):
        return False
    numeric_chars = set("0123456789,.%-+/()（） ")
    return all(char in numeric_chars for char in stripped)


def label_number_split_index(text: str) -> int | None:
    for index, char in enumerate(text):
        if not char.isdigit():
            continue
        if has_label_text(text[:index]) and is_numeric_suffix(text[index:]):
            return index
    return None


def split_label_number_word(word: dict[str, Any], boundary_x: float) -> tuple[dict[str, Any], dict[str, Any]] | None:
    text = str(word.get("text") or "")
    split_at = label_number_split_index(text)
    if split_at is None:
        return None
    prefix = text[:split_at]
    suffix = text[split_at:]
    if not (float(word.get("x0", 0)) < boundary_x < float(word.get("x1", 0))):
        return None
    left = dict(word)
    right = dict(word)
    left["text"] = prefix
    left["x1"] = boundary_x
    right["text"] = suffix
    right["x0"] = boundary_x
    return left, right


def rows_from_geometry_words(
    element: dict[str, Any],
    columns: list[dict[str, float]],
    row_meta: list[dict[str, float]],
) -> list[list[str]]:
    words = element.get("words") or []
    if not words or not columns or not row_meta:
        return []

    cell_words: list[list[list[dict[str, Any]]]] = [
        [[] for _ in columns]
        for _ in row_meta
    ]

    for word in words:
        try:
            center_x = (float(word["x0"]) + float(word["x1"])) / 2
            center_y = (float(word["top"]) + float(word["bottom"])) / 2
        except (KeyError, TypeError, ValueError):
            continue

        col_index = next(
            (
                index
                for index, column in enumerate(columns)
                if column["x0"] <= center_x < column["x1"]
                or (index == len(columns) - 1 and column["x0"] <= center_x <= column["x1"])
            ),
            None,
        )
        if col_index is None and WORD_ASSIGNMENT_TOLERANCE > 0:
            col_index = next(
                (
                    index
                    for index, column in enumerate(columns)
                    if column["x0"] - WORD_ASSIGNMENT_TOLERANCE
                    <= center_x
                    <= column["x1"] + WORD_ASSIGNMENT_TOLERANCE
                ),
                None,
            )
        row_index = next(
            (
                index
                for index, row in enumerate(row_meta)
                if row["y0"] <= center_y < row["y1"]
                or (index == len(row_meta) - 1 and row["y0"] <= center_y <= row["y1"])
            ),
            None,
        )
        if row_index is None and WORD_ASSIGNMENT_TOLERANCE > 0:
            row_index = next(
                (
                    index
                    for index, row in enumerate(row_meta)
                    if row["y0"] - WORD_ASSIGNMENT_TOLERANCE
                    <= center_y
                    <= row["y1"] + WORD_ASSIGNMENT_TOLERANCE
                ),
                None,
            )
        if row_index is None or col_index is None:
            continue
        if col_index > 0:
            split_words = split_label_number_word(word, columns[col_index]["x0"])
            if split_words:
                left_word, right_word = split_words
                cell_words[row_index][col_index - 1].append(left_word)
                cell_words[row_index][col_index].append(right_word)
                continue
        cell_words[row_index][col_index].append(word)

    return [
        [words_to_cell_text(sorted(words, key=lambda item: (float(item.get("top", 0)), float(item.get("x0", 0))))) for words in row]
        for row in cell_words
    ]


def split_words_on_column_boundaries(
    words: list[dict[str, Any]],
    columns: list[dict[str, float]],
) -> list[dict[str, Any]]:
    if not columns:
        return words
    boundaries = [column["x0"] for column in columns[1:]]
    split_words: list[dict[str, Any]] = []
    for word in words:
        split_pair = None
        for boundary_x in boundaries:
            split_pair = split_label_number_word(word, boundary_x)
            if split_pair:
                break
        if split_pair:
            split_words.extend(split_pair)
        else:
            split_words.append(word)
    return split_words


def vertical_boundary_has_rule(
    element: dict[str, Any],
    boundary_x: float,
    row_top: float,
    row_bottom: float,
    tolerance: float = EDGE_MERGE_TOLERANCE,
) -> bool:
    required_overlap = max(1.0, (row_bottom - row_top) * 0.5)
    for geometry in element.get("geometries", []):
        if geometry.get("geom_type") not in {"line_vertical", "virtual_line"}:
            if geometry.get("geom_type") == "rect" and geometry.get("stroke"):
                line_top = float(geometry.get("top", row_top))
                line_bottom = float(geometry.get("bottom", row_bottom))
                for x_value in (geometry.get("x0"), geometry.get("x1")):
                    if x_value is None or abs(float(x_value) - boundary_x) > tolerance:
                        continue
                    overlap = min(line_bottom, row_bottom) - max(line_top, row_top)
                    if overlap >= required_overlap:
                        return True
            continue
        x = float(geometry.get("x0", geometry.get("x1", boundary_x)))
        if abs(x - boundary_x) > tolerance:
            continue
        line_top = float(geometry.get("top", row_top))
        line_bottom = float(geometry.get("bottom", row_bottom))
        overlap = min(line_bottom, row_bottom) - max(line_top, row_top)
        if overlap >= required_overlap:
            return True
    return False


def geometry_component_cells(
    element: dict[str, Any],
    columns: list[dict[str, float]],
    row_meta: list[dict[str, float]],
) -> list[dict[str, Any]]:
    if not columns or not row_meta:
        return []

    visited: set[tuple[int, int]] = set()
    cells: list[dict[str, Any]] = []
    row_count = len(row_meta)
    col_count = len(columns)

    def neighbours(row_index: int, col_index: int) -> list[tuple[int, int]]:
        row = row_meta[row_index]
        column = columns[col_index]
        result: list[tuple[int, int]] = []
        if col_index > 0 and not vertical_boundary_has_rule(element, column["x0"], row["y0"], row["y1"]):
            result.append((row_index, col_index - 1))
        if col_index + 1 < col_count and not vertical_boundary_has_rule(element, column["x1"], row["y0"], row["y1"]):
            result.append((row_index, col_index + 1))
        if row_index > 0 and not boundary_has_horizontal_rule(element, row_meta[row_index - 1]["y1"], column["x0"], column["x1"]):
            result.append((row_index - 1, col_index))
        if row_index + 1 < row_count and not boundary_has_horizontal_rule(element, row["y1"], column["x0"], column["x1"]):
            result.append((row_index + 1, col_index))
        return result

    for row_index in range(row_count):
        for col_index in range(col_count):
            if (row_index, col_index) in visited:
                continue
            stack = [(row_index, col_index)]
            component: set[tuple[int, int]] = set()
            visited.add((row_index, col_index))
            while stack:
                current = stack.pop()
                component.add(current)
                for neighbour in neighbours(*current):
                    if neighbour in visited:
                        continue
                    visited.add(neighbour)
                    stack.append(neighbour)

            rows = [row for row, _ in component]
            cols = [col for _, col in component]
            row_start, row_end = min(rows), max(rows)
            col_start, col_end = min(cols), max(cols)
            is_rectangle = len(component) == (row_end - row_start + 1) * (col_end - col_start + 1)
            if not is_rectangle:
                for row, col in sorted(component):
                    cells.append({
                        "rowIndex": row,
                        "colIndex": col,
                        "rowspan": 1,
                        "colspan": 1,
                    })
                continue
            cells.append({
                "rowIndex": row_start,
                "colIndex": col_start,
                "rowspan": row_end - row_start + 1,
                "colspan": col_end - col_start + 1,
            })

    return sorted(cells, key=lambda cell: (cell["rowIndex"], cell["colIndex"]))


def rows_and_cells_from_geometry(
    element: dict[str, Any],
    columns: list[dict[str, float]],
    row_meta: list[dict[str, float]],
) -> tuple[list[list[str]], list[list[dict[str, Any]]]]:
    if not columns or not row_meta:
        return [], []
    rows = [["" for _ in columns] for _ in row_meta]
    words = split_words_on_column_boundaries(element.get("words") or [], columns)
    cell_rows: list[list[dict[str, Any]]] = [[] for _ in row_meta]
    for cell in geometry_component_cells(element, columns, row_meta):
        row_index = int(cell["rowIndex"])
        col_index = int(cell["colIndex"])
        rowspan = int(cell.get("rowspan", 1) or 1)
        colspan = int(cell.get("colspan", 1) or 1)
        left = columns[col_index]["x0"]
        right = columns[col_index + colspan - 1]["x1"]
        top = row_meta[row_index]["y0"]
        bottom = row_meta[row_index + rowspan - 1]["y1"]
        cell_words = words_inside_cell(words, left, top, right, bottom)
        text = words_to_cell_text(cell_words)
        rows[row_index][col_index] = text
        cell_rows[row_index].append({
            "text": text,
            "rowIndex": row_index,
            "colIndex": col_index,
            "rowspan": rowspan,
            "colspan": colspan,
        })
    return rows, cell_rows


def compact_continuation_rows(
    element: dict[str, Any],
    rows: list[list[str]],
    row_meta: list[dict[str, float]],
    columns: list[dict[str, float]],
) -> tuple[list[list[str]], list[dict[str, float]]]:
    if not rows or not row_meta or len(rows) != len(row_meta):
        return rows, row_meta

    compact_rows: list[list[str]] = []
    compact_meta: list[dict[str, float]] = []
    table_bbox = element.get("bbox") or [0, 0, 0, 0]
    table_height = max(1.0, float(table_bbox[3]) - float(table_bbox[1]))

    for row, meta in zip(rows, row_meta):
        non_empty = [index for index, text in enumerate(row) if text.strip()]
        if len(non_empty) == 1 and compact_rows:
            col_index = non_empty[0]
            previous = compact_rows[-1]
            previous_non_empty_count = sum(1 for text in previous if text.strip())
            can_merge = (
                col_index < len(previous)
                and previous[col_index].strip()
                and previous_non_empty_count >= 2
                and col_index < len(columns)
            )
            if can_merge:
                boundary_y = compact_meta[-1]["y1"]
                has_rule = boundary_has_horizontal_rule(
                    element,
                    boundary_y,
                    columns[col_index]["x0"],
                    columns[col_index]["x1"],
                )
                if not has_rule:
                    previous[col_index] = f"{previous[col_index]}\n{row[col_index]}"
                    compact_meta[-1]["y1"] = meta["y1"]
                    compact_meta[-1]["height"] = max(0.1, compact_meta[-1]["y1"] - compact_meta[-1]["y0"])
                    compact_meta[-1]["ratio"] = compact_meta[-1]["height"] / table_height
                    continue
        compact_rows.append(row)
        compact_meta.append(dict(meta))

    return compact_rows, compact_meta


def infer_table_cells(
    element: dict[str, Any],
    rows: list[list[str]],
    columns: list[dict[str, float]],
    row_meta: list[dict[str, float]],
) -> list[list[dict[str, Any]]]:
    """Infer simple colspan/rowspan metadata from pdfplumber's blank-cell convention.

    Merged horizontal cells often arrive as ["title", "", "", ""].
    Leading blanks are preserved as standalone cells because they frequently
    represent a genuine empty corner in financial tables.
    """
    spanned_rows: list[list[dict[str, Any]]] = []
    column_count = max((len(row) for row in rows), default=0)
    covered: set[tuple[int, int]] = set()

    for row_index, row in enumerate(rows):
        padded = row + [""] * (column_count - len(row))
        segments = row_segments(element, columns, row_meta[row_index]) if row_index < len(row_meta) else []
        cells = cells_from_row_segments(row_index, padded, segments) if segments else []
        if not cells:
            cells = [
                {
                    "text": text,
                    "rowIndex": row_index,
                    "colIndex": col_index,
                    "colspan": 1,
                    "rowspan": 1,
                }
                for col_index, text in enumerate(padded)
            ]

        finalized_cells: list[dict[str, Any]] = []
        for cell in cells:
            col_index = int(cell["colIndex"])
            colspan = int(cell["colspan"])
            if any((row_index, col) in covered for col in range(col_index, col_index + colspan)):
                continue
            text = str(cell.get("text", ""))
            rowspan = 1
            if text.strip() and columns and row_meta and col_index + colspan <= len(columns):
                col_left = columns[col_index]["x0"]
                col_right = columns[col_index + colspan - 1]["x1"]
                while row_index + rowspan < len(rows):
                    next_row = rows[row_index + rowspan] + [""] * (column_count - len(rows[row_index + rowspan]))
                    span_is_blank = all(next_row[c].strip() == "" for c in range(col_index, col_index + colspan))
                    boundary_y = row_meta[row_index + rowspan - 1]["y1"]
                    has_rule = boundary_has_horizontal_rule(element, boundary_y, col_left, col_right)
                    if not span_is_blank or has_rule:
                        break
                    for c in range(col_index, col_index + colspan):
                        covered.add((row_index + rowspan, c))
                    rowspan += 1

            finalized_cells.append({
                "text": text,
                "rowIndex": row_index,
                "colIndex": col_index,
                "colspan": colspan,
                "rowspan": rowspan,
            })

        spanned_rows.append(finalized_cells)

    return spanned_rows


def unique_positions(values: list[float], tolerance: float = EDGE_MERGE_TOLERANCE) -> list[float]:
    if not values:
        return []

    values = sorted(values)
    groups: list[list[float]] = [[values[0]]]
    for value in values[1:]:
        if abs(value - groups[-1][-1]) <= tolerance:
            groups[-1].append(value)
        else:
            groups.append([value])
    return [sum(group) / len(group) for group in groups]


def infer_table_columns(element: dict[str, Any], rows: list[list[str]]) -> list[dict[str, float]]:
    """Infer physical column widths from table vertical rules.

    The wild renderer uses these widths as proportions, so small coordinate
    noise from pdfplumber does not matter as long as the relative gaps are right.
    """
    bbox = element.get("bbox") or [0, 0, 0, 0]
    left, _, right, _ = [float(v) for v in bbox]
    table_width = max(1.0, right - left)
    expected_columns = max((len(row) for row in rows), default=0)
    if expected_columns == 0:
        return []

    x_positions = [left, right]
    for geometry in element.get("geometries", []):
        geom_type = geometry.get("geom_type")
        if geom_type not in {"line_vertical", "virtual_line"}:
            continue
        x = float(geometry.get("x0", geometry.get("x1", left)))
        if left - 2 <= x <= right + 2:
            x_positions.append(min(max(x, left), right))

    edges = unique_positions(x_positions)
    if len(edges) <= 2 and expected_columns:
        step = table_width / expected_columns
        edges = [left + step * index for index in range(expected_columns + 1)]

    columns: list[dict[str, float]] = []
    for index in range(len(edges) - 1):
        col_left = edges[index]
        col_right = edges[index + 1]
        width = max(0.1, col_right - col_left)
        columns.append({
            "x0": col_left,
            "x1": col_right,
            "width": width,
            "ratio": width / table_width,
        })
    return columns


def infer_geometry_columns(element: dict[str, Any]) -> list[dict[str, float]]:
    """Build physical columns directly from vertical table rules."""
    bbox = element.get("bbox") or [0, 0, 0, 0]
    left, _, right, _ = [float(v) for v in bbox]
    table_width = max(1.0, right - left)
    x_positions = [left, right]

    for geometry in element.get("geometries", []):
        geom_type = geometry.get("geom_type")
        if geom_type not in {"line_vertical", "virtual_line"}:
            if geom_type == "rect" and geometry.get("stroke"):
                for x in (geometry.get("x0"), geometry.get("x1")):
                    if x is None:
                        continue
                    x_value = float(x)
                    if left - 2 <= x_value <= right + 2:
                        x_positions.append(min(max(x_value, left), right))
            continue
        x = float(geometry.get("x0", geometry.get("x1", left)))
        if left - 2 <= x <= right + 2:
            x_positions.append(min(max(x, left), right))

    edges = unique_positions(x_positions)
    if len(edges) <= 1:
        return []

    columns: list[dict[str, float]] = []
    for col_left, col_right in zip(edges, edges[1:]):
        width = max(0.1, col_right - col_left)
        columns.append({
            "x0": col_left,
            "x1": col_right,
            "width": width,
            "ratio": width / table_width,
        })
    return columns


def has_real_table_geometry(element: dict[str, Any]) -> bool:
    for geometry in element.get("geometries", []):
        geom_type = geometry.get("geom_type")
        if geom_type in {"line_horizontal", "line_vertical"} and not geometry.get("is_virtual"):
            return True
    return False


def should_demote_text_only_table(element: dict[str, Any], rows: list[list[str]]) -> bool:
    if element.get("parsing_strategy") != "text_only":
        return False
    if has_real_table_geometry(element):
        return False
    non_empty_cells = sum(1 for row in rows for cell in row if cell.strip())
    if len(rows) <= 3 and non_empty_cells <= 4:
        return True
    return looks_like_outline_text_block(rows)


def looks_like_outline_text_block(rows: list[list[str]]) -> bool:
    """Text-only false positives made from headings/status lines.

    The alignment detector often mistakes article outline text for a borderless
    table when a wrapped heading leaves one or two characters in a second
    column, e.g. "讨论与 | 分析". Keep genuine two-column prose such as
    name-biography rows, where the right column carries substantial content.
    """
    non_blank_rows = [
        [cell.strip() for cell in row if cell.strip()]
        for row in rows
        if any(cell.strip() for cell in row)
    ]
    if not non_blank_rows:
        return True
    if len(non_blank_rows) < 2 or len(non_blank_rows) > 12:
        return False

    two_cell_rows = [row for row in non_blank_rows if len(row) == 2]
    if any(len(row) > 2 for row in non_blank_rows):
        return False
    if any(len(row[1]) > 6 for row in two_cell_rows):
        return False
    if len(two_cell_rows) > max(1, len(non_blank_rows) // 2):
        return False

    joined = "\n".join(" ".join(row) for row in non_blank_rows)
    outline_markers = ["适用", "不适用", "节", "章", "、", "(", ")", "（", "）"]
    return any(marker in joined for marker in outline_markers)


def bbox_area(box: list[Any]) -> float:
    try:
        return max(0.0, float(box[2]) - float(box[0])) * max(0.0, float(box[3]) - float(box[1]))
    except (IndexError, TypeError, ValueError):
        return 0.0


def bbox_intersection_ratio(inner: list[Any], outer: list[Any]) -> float:
    try:
        inner_box = [float(value) for value in inner]
        outer_box = [float(value) for value in outer]
    except (TypeError, ValueError):
        return 0.0
    inner_area = bbox_area(inner_box)
    if inner_area <= 0:
        return 0.0
    overlap = bbox_overlap_area(inner_box, outer_box)
    return overlap / inner_area


def filter_nested_text_only_tables(elements: list[dict[str, Any]]) -> list[dict[str, Any]]:
    table_boxes = [
        element.get("bbox")
        for element in elements
        if element.get("type") == "tableBlock" and element.get("bbox")
        and element.get("strategy") != "text_only"
    ]
    if not table_boxes:
        return elements

    filtered = []
    for element in elements:
        is_text_only_duplicate = (
            element.get("demotedFrom") == "textOnlyTable"
            or (element.get("type") == "tableBlock" and element.get("strategy") == "text_only")
        )
        if not is_text_only_duplicate:
            filtered.append(element)
            continue
        box = element.get("bbox")
        if box and any(bbox_intersection_ratio(box, table_box) >= 0.95 for table_box in table_boxes):
            continue
        filtered.append(element)
    return filtered


def normalize_element(page_number: int, element: dict[str, Any], element_index: int) -> dict[str, Any] | None:
    bbox = element.get("bbox")
    if not bbox:
        return None

    element_type = element.get("type")
    base = {
        "id": f"p{page_number}-w{element_index}",
        "sourceType": element_type,
        "bbox": bbox,
    }

    if element_type == "text_block":
        return {
            **base,
            "type": "textBlock",
            "text": element.get("text", ""),
            "words": element.get("words", []),
        }

    if element_type == "table":
        parsing_strategy = element.get("parsing_strategy", "")
        if parsing_strategy != "lattice":
            return {
                **base,
                "type": "textBlock",
                "text": element.get("text", ""),
                "words": element.get("words", []),
                "demotedFrom": f"{parsing_strategy or 'unknown'}Table",
            }

        raw_rows = clean_table_rows(element.get("table_data") or [])
        geometry_driven = not raw_rows
        geometry_cells: list[list[dict[str, Any]]] | None = None
        if geometry_driven:
            columns = infer_geometry_columns(element)
            row_meta = infer_geometry_row_meta(element)
            rows, geometry_cells = rows_and_cells_from_geometry(element, columns, row_meta)
            column_mapping = [[index] for index in range(len(columns))]
        else:
            rows, column_mapping = compress_phantom_columns(raw_rows)
            rows = collapse_stacked_header_rows(element, rows)
            columns = infer_table_columns(element, rows)
            row_meta = infer_table_rows(element, rows)

        has_phantom_column_mapping = any(
            len(group) != 1 or group[0] != group_index
            for group_index, group in enumerate(column_mapping)
        )
        if should_demote_text_only_table(element, rows):
            return {
                **base,
                "type": "textBlock",
                "text": element.get("text", ""),
                "words": element.get("words", []),
                "demotedFrom": "textOnlyTable",
            }
        if not geometry_driven and element.get("parsing_strategy") == "lattice" and columns and row_meta:
            geometry_rows = rows_from_geometry_words(element, columns, row_meta)
            if (
                not has_phantom_column_mapping
                and geometry_rows
                and len(geometry_rows[0]) != max((len(row) for row in rows), default=0)
            ):
                rows = geometry_rows
        if element.get("parsing_strategy") == "lattice" and columns and row_meta and geometry_cells is None:
            rows, row_meta = compact_continuation_rows(element, rows, row_meta, columns)
        inferred_cells = geometry_cells or infer_table_cells(element, rows, columns, row_meta)
        return {
            **base,
            "type": "tableBlock",
            "strategy": element.get("parsing_strategy", ""),
            "tableExtraction": element.get("tableExtraction", "pdfplumber_table_data"),
            "text": element.get("text", ""),
            "rows": rows,
            "columnMapping": column_mapping,
            "cells": apply_cell_backgrounds(
                element,
                inferred_cells,
                columns,
                row_meta,
            ),
            "columns": columns,
            "rowsMeta": row_meta,
            "words": element.get("words", []),
            "geometries": element.get("geometries", []),
        }

    if element_type == "image":
        image_type = "imageBlock" if element.get("assetPath") else "imagePlaceholder"
        return {
            **base,
            "type": image_type,
            "assetPath": element.get("assetPath"),
            "assetKind": element.get("assetKind"),
        }

    if element_type in {"line", "rect"}:
        return {
            **base,
            "type": "decoration",
            "geomType": element.get("geom_type", element_type),
            "width": element.get("width"),
            "height": element.get("height"),
            "linewidth": element.get("linewidth"),
            "stroke": element.get("stroke"),
            "fill": element.get("fill"),
        }

    return {
        **base,
        "type": "unknown",
        "raw": element,
    }


def adapt_structure_map(data: dict[str, Any]) -> dict[str, Any]:
    pages = []
    for page_index, page in enumerate(data.get("pages", [])):
        elements = []
        page_number = page.get("page_number", page_index + 1)
        for element_index, element in enumerate(page.get("elements", []), start=1):
            normalized = normalize_element(page_number, element, element_index)
            if normalized:
                elements.append(normalized)
        elements = filter_nested_text_only_tables(elements)

        pages.append({
            "pageIndex": page_index,
            "pageNumber": page_number,
            "width": page.get("dimensions", [None, None])[0],
            "height": page.get("dimensions", [None, None])[1],
            "orientation": page.get("orientation"),
            "elements": elements,
        })

    totals: dict[str, int] = {}
    for page in pages:
        for element in page["elements"]:
            totals[element["type"]] = totals.get(element["type"], 0) + 1

    return {
        "schema": "pdf-html-bijection.wild-geometry.v1",
        "source": "pdf_extractor.structure_map",
        "pdfPath": data.get("pdf_path"),
        "pageCount": len(pages),
        "totals": totals,
        "pages": pages,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Normalize pdf_extractor JSON into beta wild geometry JSON.")
    parser.add_argument("input_json", type=Path, help="Path to pdf_extractor structure JSON")
    parser.add_argument("-o", "--output", type=Path, default=None, help="Output wild geometry JSON path")
    args = parser.parse_args()

    input_path = args.input_json.resolve()
    if not input_path.is_file():
        raise SystemExit(f"Input JSON not found: {input_path}")

    output_path = args.output.resolve() if args.output else input_path.with_name(f"{input_path.stem}.wild.json")

    data = json.loads(input_path.read_text(encoding="utf-8"))
    wild = adapt_structure_map(data)
    output_path.write_text(json.dumps(wild, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
