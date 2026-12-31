#!/usr/bin/env python3
"""Render wild table semantics as visual HTML tables.

This is separate from wild_tables_to_md.py on purpose: that script exports
semantic table content, while this one tests whether semantic tables can be
styled back toward the original PDF appearance.
"""
from __future__ import annotations

import argparse
import html
import json
from collections import Counter
from pathlib import Path
from typing import Any


def bbox_size(bbox: list[float]) -> tuple[float, float]:
    return max(0.0, bbox[2] - bbox[0]), max(0.0, bbox[3] - bbox[1])


def clean_text(value: Any) -> str:
    return "" if value is None else str(value)


def cell_text_to_html(text: str) -> str:
    rendered = []
    for char in text:
        if char == "\n":
            rendered.append("<br>")
        elif char == "☑":
            rendered.append(
                '<span class="checkbox-glyph checked" role="img" aria-label="已勾选">'
                '<span class="checkbox-source">☑</span></span>'
            )
        elif char == "□":
            rendered.append(
                '<span class="checkbox-glyph unchecked" role="img" aria-label="未勾选">'
                '<span class="checkbox-source">□</span></span>'
            )
        else:
            rendered.append(html.escape(char))
    return "".join(rendered)


def normalize_rgb_color(value: Any) -> tuple[float, float, float] | None:
    if not isinstance(value, (list, tuple)) or len(value) < 3:
        return None
    try:
        parts = [float(value[index]) for index in range(3)]
    except (TypeError, ValueError):
        return None
    if max(parts) > 1:
        parts = [part / 255.0 for part in parts]
    return tuple(max(0.0, min(1.0, part)) for part in parts)  # type: ignore[return-value]


def html_color(value: Any) -> str:
    r, g, b = normalize_rgb_color(value) or (0.0, 0.0, 0.0)
    return f"rgb({round(r * 255)}, {round(g * 255)}, {round(b * 255)})"


def html_font_family(fontname: str) -> str:
    source_font = fontname.lower()
    if "simhei" in source_font or "hei" in source_font:
        return "'STHeiti', 'Heiti SC', 'SimHei', sans-serif"
    if "kaiti" in source_font or "kai" in source_font:
        return "'Kaiti SC', STKaiti, KaiTi, serif"
    if "simsun" in source_font or "song" in source_font:
        return "'Songti SC', STSong, SimSun, serif"
    return "'Songti SC', STSong, SimSun, serif"


def cell_style_attr(cell: dict[str, Any]) -> str:
    styles = []
    if cell.get("backgroundColor"):
        styles.append(f"background-color:{html_color(cell['backgroundColor'])}")
    if cell.get("color"):
        styles.append(f"color:{html_color(cell['color'])}")
    return f' style="{";".join(styles)}"' if styles else ""


def rows_to_cells(rows: list[list[Any]]) -> list[list[dict[str, Any]]]:
    return [
        [
            {
                "text": clean_text(cell),
                "rowIndex": row_index,
                "colIndex": col_index,
                "colspan": 1,
                "rowspan": 1,
            }
            for col_index, cell in enumerate(row)
        ]
        for row_index, row in enumerate(rows)
    ]


def get_table_column_count(rows: list[list[dict[str, Any]]]) -> int:
    return max((sum(int(cell.get("colspan", 1) or 1) for cell in row) for row in rows), default=1)


def get_column_widths(table: dict[str, Any], total_width: float, rows: list[list[dict[str, Any]]]) -> list[float]:
    column_count = get_table_column_count(rows)
    columns = table.get("columns") or []
    if len(columns) == column_count:
        widths = [float(column.get("width") or 0) for column in columns]
        width_sum = sum(widths)
        if width_sum > 0:
            return [total_width * width / width_sum for width in widths]
    return [total_width / column_count for _ in range(column_count)]


def get_row_heights(table: dict[str, Any], total_height: float, rows: list[list[dict[str, Any]]]) -> list[float]:
    row_count = max(1, len(rows))
    row_meta = table.get("rowsMeta") or []
    if len(row_meta) == row_count:
        heights = [float(row.get("height") or 0) for row in row_meta]
        height_sum = sum(heights)
        if height_sum > 0:
            return [total_height * height / height_sum for height in heights]
    return [total_height / row_count for _ in range(row_count)]


def get_table_font_size(table: dict[str, Any]) -> float:
    sizes = [
        float(word.get("size") or word["bottom"] - word["top"])
        for word in table.get("words", [])
        if "top" in word and "bottom" in word and word["bottom"] > word["top"]
    ]
    if not sizes:
        return 9.5
    sizes.sort()
    return max(7.0, min(12.0, sizes[len(sizes) // 2]))


def get_table_font_family(table: dict[str, Any]) -> str:
    fontnames = [str(word.get("fontname") or "") for word in table.get("words", []) if word.get("fontname")]
    if not fontnames:
        return "'Songti SC', STSong, SimSun, serif"
    lowered = [fontname.lower() for fontname in fontnames]
    has_times = any("times" in fontname for fontname in lowered)
    has_song = any("simsun" in fontname or "song" in fontname for fontname in lowered)
    if has_times and has_song:
        return "'Times New Roman', Times, SimSun, 'Songti SC', STSong, serif"
    dominant_font = Counter(fontnames).most_common(1)[0][0]
    return html_font_family(dominant_font)


def get_table_color(table: dict[str, Any]) -> str:
    colors = [
        tuple(word.get("nonStrokingColor"))
        for word in table.get("words", [])
        if isinstance(word.get("nonStrokingColor"), list)
    ]
    if not colors:
        return "rgb(0, 0, 0)"
    return html_color(Counter(colors).most_common(1)[0][0])


def table_dom_id(table: dict[str, Any]) -> str:
    raw_id = str(table.get("id") or "table")
    return "table-" + "".join(char if char.isalnum() or char in "-_" else "-" for char in raw_id)


def geometry_line_width(geometry: dict[str, Any], fallback: float = 0.5) -> float:
    try:
        return max(0.1, float(geometry.get("linewidth") or fallback))
    except (TypeError, ValueError):
        return fallback


def geometry_stroke_color(geometry: dict[str, Any]) -> str:
    return html_color(geometry.get("stroking_color") or [0, 0, 0])


def table_border_css(table: dict[str, Any], dom_id: str) -> list[str]:
    geometries = table.get("geometries") or []
    horizontals = [
        geometry for geometry in geometries
        if geometry.get("geom_type") == "line_horizontal"
    ]
    verticals = [
        geometry for geometry in geometries
        if geometry.get("geom_type") == "line_vertical"
    ]
    if len(horizontals) < 2 or len(verticals) < 2:
        return []

    top_edge = min(horizontals, key=lambda geometry: float(geometry.get("top", 0)))
    bottom_edge = max(horizontals, key=lambda geometry: float(geometry.get("top", 0)))
    left_edge = min(verticals, key=lambda geometry: float(geometry.get("x0", 0)))
    right_edge = max(verticals, key=lambda geometry: float(geometry.get("x0", 0)))
    outer_edges = (top_edge, right_edge, bottom_edge, left_edge)
    outer_ids = {id(geometry) for geometry in outer_edges}
    internal_edges = [geometry for geometry in geometries if id(geometry) not in outer_ids]
    internal_widths = sorted(geometry_line_width(geometry) for geometry in internal_edges)
    internal_width = internal_widths[len(internal_widths) // 2] if internal_widths else 0.5
    internal_color = geometry_stroke_color(internal_edges[0]) if internal_edges else "#777"

    return [
        f"#{dom_id} {{",
        f"  border-top: {geometry_line_width(top_edge):.2f}pt solid {geometry_stroke_color(top_edge)};",
        f"  border-right: {geometry_line_width(right_edge):.2f}pt solid {geometry_stroke_color(right_edge)};",
        f"  border-bottom: {geometry_line_width(bottom_edge):.2f}pt solid {geometry_stroke_color(bottom_edge)};",
        f"  border-left: {geometry_line_width(left_edge):.2f}pt solid {geometry_stroke_color(left_edge)};",
        "  box-sizing: border-box;",
        "}",
        f"#{dom_id} .visual-cell {{",
        f"  border-width: {internal_width:.2f}pt;",
        f"  border-color: {internal_color};",
        "}",
    ]


def fallback_cell_align(cell: dict[str, Any]) -> str:
    text = clean_text(cell.get("text")).replace("\n", "")
    if not text:
        return "center"
    numeric = text.replace(",", "").replace(".", "").replace("-", "").replace("/", "").isdigit()
    return "center" if numeric or len(text) < 12 else "left"


def cell_bbox_from_geometry(table: dict[str, Any], cell: dict[str, Any]) -> list[float] | None:
    columns = table.get("columns") or []
    rows_meta = table.get("rowsMeta") or []
    col_index = int(cell.get("colIndex", 0) or 0)
    row_index = int(cell.get("rowIndex", 0) or 0)
    colspan = int(cell.get("colspan", 1) or 1)
    rowspan = int(cell.get("rowspan", 1) or 1)
    if not columns or not rows_meta:
        return None
    if col_index < 0 or row_index < 0:
        return None
    if col_index + colspan > len(columns) or row_index + rowspan > len(rows_meta):
        return None
    return [
        float(columns[col_index]["x0"]),
        float(rows_meta[row_index]["y0"]),
        float(columns[col_index + colspan - 1]["x1"]),
        float(rows_meta[row_index + rowspan - 1]["y1"]),
    ]


def words_inside_bbox(words: list[dict[str, Any]], bbox: list[float], tolerance: float = 0.0) -> list[dict[str, Any]]:
    left, top, right, bottom = bbox
    inside = []
    for word in words:
        try:
            center_x = (float(word["x0"]) + float(word["x1"])) / 2
            center_y = (float(word["top"]) + float(word["bottom"])) / 2
        except (KeyError, TypeError, ValueError):
            continue
        if left - tolerance <= center_x <= right + tolerance and top - tolerance <= center_y <= bottom + tolerance:
            inside.append(word)
    return inside


def infer_cell_align(table: dict[str, Any], cell: dict[str, Any]) -> str:
    bbox = cell_bbox_from_geometry(table, cell)
    if not bbox:
        return fallback_cell_align(cell)
    cell_words = words_inside_bbox(table.get("words", []), bbox)
    if not cell_words:
        return fallback_cell_align(cell)

    cell_left, _, cell_right, _ = bbox
    cell_width = max(1.0, cell_right - cell_left)

    visual_lines: list[list[dict[str, Any]]] = []
    for word in sorted(
        cell_words,
        key=lambda item: (float(item.get("top", 0)), float(item.get("x0", 0))),
    ):
        word_top = float(word.get("top", 0))
        word_bottom = float(word.get("bottom", word_top))
        if not visual_lines:
            visual_lines.append([word])
            continue
        shares_line = False
        for member in visual_lines[-1]:
            member_top = float(member.get("top", 0))
            member_bottom = float(member.get("bottom", member_top))
            overlap = min(word_bottom, member_bottom) - max(word_top, member_top)
            minimum_height = max(
                0.1,
                min(word_bottom - word_top, member_bottom - member_top),
            )
            if overlap >= minimum_height * 0.5:
                shares_line = True
                break
        if shares_line:
            visual_lines[-1].append(word)
        else:
            visual_lines.append([word])

    line_metrics = []
    for line in visual_lines:
        line_left = min(float(word["x0"]) for word in line)
        line_right = max(float(word["x1"]) for word in line)
        line_metrics.append((
            line_left - cell_left,
            cell_right - line_right,
            (line_right - line_left) / cell_width,
        ))

    compact_text = "".join(char for char in clean_text(cell.get("text")) if not char.isspace())
    if line_metrics:
        total_left_gap = sum(max(0.0, metric[0]) for metric in line_metrics)
        total_right_gap = sum(max(0.0, metric[1]) for metric in line_metrics)
        total_unused = total_left_gap + total_right_gap
        unused_ratio = total_unused / max(1.0, len(line_metrics) * cell_width)
        if unused_ratio < 0.06 and len(compact_text) >= 12:
            return "left"
        imbalance = (total_right_gap - total_left_gap) / max(1.0, total_unused)
        if imbalance > 0.18:
            return "left"
        if imbalance < -0.18:
            return "right"
        return "center"

    return fallback_cell_align(cell)


def numeric_text_ratio(text: str) -> float:
    compact = "".join(char for char in text if not char.isspace())
    if not compact:
        return 0.0
    numeric_chars = sum(1 for char in compact if char.isdigit() or char in ",.%-+/()（）")
    return numeric_chars / len(compact)


def looks_like_body_row(row: list[dict[str, Any]]) -> bool:
    texts = [clean_text(cell.get("text")).strip() for cell in row]
    if any(text in {"A股", "H股", "普通股合计：", "普通股合计"} for text in texts):
        return True
    numeric_cells = [text for text in texts if any(char.isdigit() for char in text) and numeric_text_ratio(text) >= 0.65]
    return bool(numeric_cells)


def infer_header_row_count(rows: list[list[dict[str, Any]]]) -> int:
    if len(rows) <= 1:
        return 0
    for row_index, row in enumerate(rows):
        if looks_like_body_row(row):
            return row_index
    return 0


def cell_align_class(table: dict[str, Any], cell: dict[str, Any]) -> str:
    return f"align-{infer_cell_align(table, cell)}"


def cell_text_box_style(
    table: dict[str, Any],
    cell: dict[str, Any],
    font_size: float,
    line_height_pt: float,
) -> str:
    bbox = cell_bbox_from_geometry(table, cell)
    if not bbox:
        return ""

    cell_words = words_inside_bbox(table.get("words", []), bbox)
    if not cell_words:
        return ""

    text_left = min(float(word["x0"]) for word in cell_words)
    text_right = max(float(word["x1"]) for word in cell_words)
    text_top = min(float(word["top"]) for word in cell_words)
    cell_left, cell_top, cell_right, cell_bottom = bbox
    left_inset = max(0.0, text_left - cell_left)
    source_top_inset = max(0.0, text_top - cell_top)
    line_count = max(1, len(clean_text(cell.get("text")).splitlines()))
    available_height = max(0.1, cell_bottom - cell_top)
    safe_line_height = (
        available_height - source_top_inset - font_size / 2 - 0.35
    ) / max(0.5, line_count - 0.5)
    effective_line_height = min(
        line_height_pt,
        max(font_size * 0.95, safe_line_height),
    )
    half_leading = max(0.0, effective_line_height - font_size) / 2
    top_inset = max(0.0, source_top_inset - half_leading)
    text_align = infer_cell_align(table, cell)
    text_width = max(0.1, text_right - text_left)
    available_width = max(0.1, cell_right - cell_left - left_inset)
    text_width = min(text_width, available_width)
    return (
        f"margin-left:{left_inset:.2f}pt;"
        f"margin-top:{top_inset:.2f}pt;"
        f"line-height:{effective_line_height:.2f}pt;"
        f"text-align:{text_align};"
        f"width:{text_width:.2f}pt;"
        f"max-width:calc(100% - {left_inset:.2f}pt);"
    )


def inferred_table_line_height(
    table: dict[str, Any],
    rows: list[list[dict[str, Any]]],
    font_size: float,
    fallback_ratio: float,
) -> tuple[float, str]:
    gaps = []
    for row in rows:
        for cell in row:
            cell_bbox = cell_bbox_from_geometry(table, cell)
            if not cell_bbox:
                continue
            cell_words = words_inside_bbox(table.get("words", []), cell_bbox)
            tops = sorted(float(word["top"]) for word in cell_words if word.get("top") is not None)
            line_tops = []
            for top in tops:
                if not line_tops or top - line_tops[-1] > 1.5:
                    line_tops.append(top)
            for previous, current in zip(line_tops, line_tops[1:]):
                gap = current - previous
                if font_size * 0.85 <= gap <= font_size * 1.8:
                    gaps.append(gap)

    if len(gaps) < 3:
        return font_size * fallback_ratio, "fallback"
    gaps.sort()
    return gaps[len(gaps) // 2], "geometry"


def render_table(table: dict[str, Any], font_scale: float, line_height: float) -> tuple[str, str]:
    bbox = table["bbox"]
    width, height = bbox_size(bbox)
    rows = table.get("cells") or rows_to_cells(table.get("rows") or [])
    col_widths = get_column_widths(table, width, rows)
    row_heights = get_row_heights(table, height, rows)
    font_size = get_table_font_size(table) * font_scale
    line_height_pt, line_height_source = inferred_table_line_height(
        table,
        rows,
        font_size,
        line_height,
    )
    font_family = get_table_font_family(table)
    color = get_table_color(table)
    dom_id = table_dom_id(table)
    header_row_count = infer_header_row_count(rows)
    css_lines = [
        f"#{dom_id} {{",
        f"  width: {width:.2f}pt;",
        f"  height: {height:.2f}pt;",
        f"  font-family: {font_family};",
        f"  font-size: {font_size:.2f}pt;",
        f"  line-height: {line_height_pt:.2f}pt;",
        f"  color: {color};",
        "}",
    ]
    if table.get("columns") and table.get("rowsMeta"):
        css_lines.extend([
            f"#{dom_id} .visual-cell {{",
            "  vertical-align: top;",
            "}",
        ])
    if table.get("strategy") != "text_only":
        css_lines.extend(table_border_css(table, dom_id))
    col_width_sum = sum(col_widths) or 1.0
    css_lines.extend(
        f"#{dom_id} col:nth-child({index}) {{ width: {col_width / col_width_sum * 100:.4f}%; }}"
        for index, col_width in enumerate(col_widths, start=1)
    )
    row_height_sum = sum(row_heights) or 1.0
    css_lines.extend(
        f"#{dom_id} tr:nth-child({index}) {{ height: {row_height / row_height_sum * 100:.4f}%; }}"
        for index, row_height in enumerate(row_heights, start=1)
    )

    colgroup = "".join("<col>" for _ in col_widths)
    table_rows = []
    for row_index, row in enumerate(rows):
        cells = []
        for cell in row:
            is_header = int(cell.get("rowIndex", row_index) or row_index) < header_row_count
            tag = "th" if is_header else "td"
            colspan = int(cell.get("colspan", 1) or 1)
            rowspan = int(cell.get("rowspan", 1) or 1)
            attrs = [
                'class="visual-cell"',
                f'data-col="{int(cell.get("colIndex", 0) or 0)}"',
                f'data-row="{int(cell.get("rowIndex", row_index) or row_index)}"',
                f'data-align="{infer_cell_align(table, cell)}"',
            ]
            if colspan > 1:
                attrs.append(f'colspan="{colspan}"')
            if rowspan > 1:
                attrs.append(f'rowspan="{rowspan}"')
            content = (
                f'<span class="cell-text-box" '
                f'style="{cell_text_box_style(table, cell, font_size, line_height_pt)}">'
                f"{cell_text_to_html(clean_text(cell.get('text')))}"
                "</span>"
            )
            cells.append(f"<{tag} {' '.join(attrs)}{cell_style_attr(cell)}>{content}</{tag}>")
        table_rows.append(f"<tr>{''.join(cells)}</tr>")
    table_html = (
        f'<table id="{dom_id}" class="visual-table" data-id="{html.escape(str(table.get("id", "")))}" '
        f'data-strategy="{html.escape(str(table.get("strategy", "")))}" '
        f'data-line-height-source="{line_height_source}">'
        f"<colgroup>{colgroup}</colgroup>{''.join(table_rows)}</table>"
    )
    return table_html, "\n".join(css_lines)


def iter_tables(wild: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    tables = []
    for page in wild.get("pages", []):
        for element in page.get("elements", []):
            if element.get("type") == "tableBlock":
                tables.append((page, element))
    return tables


def write_html(
    wild: dict[str, Any],
    output_path: Path,
    font_scale: float,
    line_height: float,
    padding_x: float,
    padding_y: float,
) -> None:
    sections = []
    table_css = []
    for index, (page, table) in enumerate(iter_tables(wild), start=1):
        bbox = table.get("bbox", [0, 0, 0, 0])
        table_html, css = render_table(table, font_scale, line_height)
        table_css.append(css)
        sections.append(
            "\n".join([
                '<section class="table-card">',
                f"  <h2>Table {index}</h2>",
                (
                    '  <p class="source">'
                    f'page {html.escape(str(page.get("pageNumber")))}, '
                    f'element <code>{html.escape(str(table.get("id")))}</code>, '
                    f'strategy <code>{html.escape(str(table.get("strategy")))}</code>, '
                    f'bbox [{", ".join(f"{float(value):.2f}" for value in bbox)}]'
                    "</p>"
                ),
                f'  <div class="table-shell">{table_html}</div>',
                "</section>",
            ])
        )

    title = Path(wild.get("pdfPath") or output_path.stem).stem
    doc = f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(title)} visual tables</title>
  <style>
    body {{
      margin: 0;
      background: #dfe4ea;
      color: #111;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
    }}
    main {{
      max-width: 1160px;
      margin: 0 auto;
      padding: 28px;
    }}
    h1 {{
      margin: 0 0 24px;
      font-size: 24px;
    }}
    .table-card {{
      margin: 0 0 28px;
      padding: 20px;
      background: white;
      border: 1px solid #ccd1d8;
      border-radius: 8px;
      box-shadow: 0 4px 18px rgba(0, 0, 0, 0.08);
      overflow-x: auto;
    }}
    h2 {{
      margin: 0 0 6px;
      font-size: 16px;
    }}
    .source {{
      margin: 0 0 14px;
      color: #666;
      font-size: 12px;
    }}
    .table-shell {{
      display: inline-block;
      background: white;
    }}
    .visual-table {{
      border-collapse: collapse;
      table-layout: fixed;
      background: white;
      -webkit-font-smoothing: antialiased;
      text-rendering: geometricPrecision;
    }}
    .visual-cell {{
      box-sizing: border-box;
      padding: 0;
      border: 0.5pt solid #777;
      text-align: left;
      vertical-align: middle;
      overflow: hidden;
      font-size: inherit;
      line-height: inherit;
      font-weight: normal;
    }}
    .visual-table[data-strategy="text_only"] .visual-cell {{
      border: 0;
    }}
    .align-left {{
      text-align: left;
    }}
    .align-center {{
      text-align: center;
    }}
    .cell-text-box {{
      display: inline-block;
      line-height: inherit;
      white-space: nowrap;
    }}
    .checkbox-glyph {{
      position: relative;
      display: inline-block;
      width: .82em;
      height: .82em;
      margin-right: .10em;
      border: .07em solid currentColor;
      box-sizing: border-box;
      vertical-align: -.06em;
    }}
    .checkbox-glyph.checked::after {{
      content: "✓";
      position: absolute;
      left: .02em;
      top: -.25em;
      font-family: Arial, sans-serif;
      font-size: 1.05em;
      font-weight: 600;
      line-height: 1;
    }}
    .checkbox-source {{
      position: absolute;
      width: 1px;
      height: 1px;
      padding: 0;
      margin: -1px;
      overflow: hidden;
      clip: rect(0, 0, 0, 0);
      white-space: nowrap;
      border: 0;
    }}
    {chr(10).join(table_css)}
  </style>
</head>
<body>
  <main>
    <h1>{html.escape(title)} - visual table preview</h1>
    {''.join(sections)}
  </main>
</body>
</html>
"""
    output_path.write_text(doc, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Render wild semantic tables as visual HTML.")
    parser.add_argument("wild_json", type=Path)
    parser.add_argument("--html", type=Path, default=None)
    parser.add_argument("--font-scale", type=float, default=1.0)
    parser.add_argument("--line-height", type=float, default=1.05)
    parser.add_argument("--padding-x", type=float, default=0.4)
    parser.add_argument("--padding-y", type=float, default=1.3)
    args = parser.parse_args()

    input_path = args.wild_json.resolve()
    output_path = args.html.resolve() if args.html else input_path.with_name(f"{input_path.stem}.tables.visual.html")
    wild = json.loads(input_path.read_text(encoding="utf-8"))
    write_html(wild, output_path, args.font_scale, args.line_height, args.padding_x, args.padding_y)
    print(f"Wrote {output_path}")
    print(f"Rendered {len(iter_tables(wild))} tables")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
