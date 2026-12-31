#!/usr/bin/env python3
"""Extract semantic table blocks from wild geometry JSON.

Markdown tables cannot represent rowspan/colspan, so this exporter writes
HTML tables inside Markdown while preserving source ids and span metadata.
"""
from __future__ import annotations

import argparse
import html
import json
import re
from pathlib import Path
from typing import Any


def clean_text(value: Any) -> str:
    return "" if value is None else str(value)


def cell_text_to_html(text: str) -> str:
    return "<br>".join(html.escape(part) for part in text.splitlines())


def html_color(value: Any) -> str:
    if isinstance(value, (int, float)):
        parts = [float(value)] * 3
    elif isinstance(value, (list, tuple)) and len(value) == 1:
        parts = [float(value[0])] * 3
    elif isinstance(value, (list, tuple)) and len(value) >= 3:
        parts = [float(value[index]) for index in range(3)]
    else:
        parts = [0.0, 0.0, 0.0]
    if max(parts) > 1:
        parts = [part / 255.0 for part in parts]
    return f"rgb({round(parts[0] * 255)}, {round(parts[1] * 255)}, {round(parts[2] * 255)})"


def cell_style_attr(cell: dict[str, Any]) -> str:
    styles = []
    if cell.get("backgroundColor"):
        styles.append(f"background-color:{html_color(cell['backgroundColor'])}")
    if cell.get("color"):
        styles.append(f"color:{html_color(cell['color'])}")
    return f' style="{";".join(styles)}"' if styles else ""


def rows_to_unit_cells(rows: list[list[Any]]) -> list[list[dict[str, Any]]]:
    normalized = []
    semantic_row_index = 0
    for row in rows:
        if not any(clean_text(cell).strip() for cell in row):
            continue
        normalized.append([
            {
                "text": clean_text(cell),
                "rowIndex": semantic_row_index,
                "colIndex": col_index,
                "colspan": 1,
                "rowspan": 1,
            }
            for col_index, cell in enumerate(row)
        ])
        semantic_row_index += 1
    return normalized


def normalize_cells(table: dict[str, Any]) -> list[list[dict[str, Any]]]:
    rows = table.get("rows") or []
    if table.get("strategy") == "text_only":
        return rows_to_unit_cells(rows)

    cells = table.get("cells")
    if cells:
        return [row for row in cells if row]

    return rows_to_unit_cells(rows)


def table_to_semantic_block(page: dict[str, Any], table: dict[str, Any], table_index: int) -> dict[str, Any]:
    return {
        "type": "table",
        "id": f"table-{page.get('pageNumber')}-{table_index}",
        "semanticTableId": f"table-{page.get('pageNumber')}-{table_index}",
        "partIndex": 1,
        "partCount": 1,
        "continuedFrom": None,
        "continuedTo": None,
        "source": {
            "page": page.get("pageNumber"),
            "elementId": table.get("id"),
            "bbox": table.get("bbox"),
            "strategy": table.get("strategy"),
        },
        "columns": table.get("columns", []),
        "rowsMeta": table.get("rowsMeta", []),
        "cells": normalize_cells(table),
    }


def table_to_html(block: dict[str, Any]) -> str:
    source = block["source"]
    attrs = {
        "data-source-id": source.get("elementId", ""),
        "data-page": source.get("page", ""),
        "data-strategy": source.get("strategy", ""),
    }
    attr_text = " ".join(f'{key}="{html.escape(str(value))}"' for key, value in attrs.items())
    lines = [f"<table {attr_text}>"]
    for row in block["cells"]:
        lines.append("  <tr>")
        for cell in row:
            colspan = int(cell.get("colspan", 1) or 1)
            rowspan = int(cell.get("rowspan", 1) or 1)
            cell_attrs = []
            if colspan > 1:
                cell_attrs.append(f'colspan="{colspan}"')
            if rowspan > 1:
                cell_attrs.append(f'rowspan="{rowspan}"')
            cell_attrs.append(f'data-col="{int(cell.get("colIndex", 0) or 0)}"')
            cell_attrs.append(f'data-row="{int(cell.get("rowIndex", 0) or 0)}"')
            attr = " " + " ".join(cell_attrs) if cell_attrs else ""
            lines.append(f"    <td{attr}{cell_style_attr(cell)}>{cell_text_to_html(clean_text(cell.get('text')))}</td>")
        lines.append("  </tr>")
    lines.append("</table>")
    return "\n".join(lines)


def bbox_top(element: dict[str, Any]) -> float:
    bbox = element.get("bbox") or [0, 0, 0, 0]
    return float(bbox[1])


def bbox_bottom(element: dict[str, Any]) -> float:
    bbox = element.get("bbox") or [0, 0, 0, 0]
    return float(bbox[3])


def is_page_number_text(element: dict[str, Any], page: dict[str, Any]) -> bool:
    text = clean_text(element.get("text")).strip()
    bbox = element.get("bbox") or [0, 0, 0, 0]
    page_height = float(page.get("height") or 0)
    is_page_number = bool(
        text.isdigit()
        or re.fullmatch(r"\d+\s*/\s*\d+", text)
        or re.fullmatch(r"[-–—－]\s*\d+\s*[-–—－]", text)
    )
    return is_page_number and page_height > 0 and float(bbox[1]) > page_height * 0.88


def is_ignorable_header_text(element: dict[str, Any]) -> bool:
    bbox = element.get("bbox") or [0, 0, 0, 0]
    return float(bbox[1]) < 65


def is_flow_element(page: dict[str, Any], element: dict[str, Any]) -> bool:
    element_type = element.get("type")
    if element_type == "decoration":
        return False
    if element_type == "textBlock":
        if not clean_text(element.get("text")).strip():
            return False
        return not is_page_number_text(element, page) and not is_ignorable_header_text(element)
    return element_type in {"tableBlock", "imageBlock", "imagePlaceholder"}


def sorted_flow_elements(page: dict[str, Any]) -> list[dict[str, Any]]:
    return sorted(
        [element for element in page.get("elements", []) if is_flow_element(page, element)],
        key=lambda element: (bbox_top(element), float((element.get("bbox") or [0, 0, 0, 0])[0])),
    )


def table_width(block: dict[str, Any]) -> float:
    bbox = block.get("source", {}).get("bbox") or [0, 0, 0, 0]
    return max(0.1, float(bbox[2]) - float(bbox[0]))


def table_bounds_compatible(previous: dict[str, Any], current: dict[str, Any]) -> bool:
    previous_box = previous.get("source", {}).get("bbox") or [0, 0, 0, 0]
    current_box = current.get("source", {}).get("bbox") or [0, 0, 0, 0]
    previous_width = table_width(previous)
    current_width = table_width(current)
    width_delta = abs(previous_width - current_width) / max(previous_width, current_width)
    return (
        abs(float(previous_box[0]) - float(current_box[0])) <= 16.0
        and abs(float(previous_box[2]) - float(current_box[2])) <= 16.0
        and width_delta <= 0.08
    )


def column_ratios(block: dict[str, Any]) -> list[float]:
    columns = block.get("columns") or []
    widths = [float(column.get("width") or 0) for column in columns]
    total = sum(widths)
    if total <= 0:
        return []
    return [width / total for width in widths]


def columns_compatible(previous: dict[str, Any], current: dict[str, Any]) -> bool:
    previous_ratios = column_ratios(previous)
    current_ratios = column_ratios(current)
    if not previous_ratios or not current_ratios:
        return False
    if len(previous_ratios) != len(current_ratios):
        return False
    deltas = [abs(left - right) for left, right in zip(previous_ratios, current_ratios)]
    return sum(deltas) / len(deltas) <= 0.04 and max(deltas) <= 0.08


def structurally_continues(previous: dict[str, Any], current: dict[str, Any], current_page: dict[str, Any]) -> bool:
    current_box = current.get("source", {}).get("bbox") or [0, 0, 0, 0]
    return (
        float(current_box[1]) <= 200.0
        and table_bounds_compatible(previous, current)
        and columns_compatible(previous, current)
    )


def assign_semantic_table_ids(wild: dict[str, Any], blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_source_id = {block["source"].get("elementId"): block for block in blocks}
    pages = wild.get("pages", [])

    for previous_page, current_page in zip(pages, pages[1:]):
        previous_flow = sorted_flow_elements(previous_page)
        current_flow = sorted_flow_elements(current_page)
        if not previous_flow or not current_flow:
            continue
        previous_last = previous_flow[-1]
        current_first = current_flow[0]
        if previous_last.get("type") != "tableBlock" or current_first.get("type") != "tableBlock":
            continue

        previous_block = by_source_id.get(previous_last.get("id"))
        current_block = by_source_id.get(current_first.get("id"))
        if not previous_block or not current_block:
            continue
        if not structurally_continues(previous_block, current_block, current_page):
            continue

        semantic_id = previous_block.get("semanticTableId") or previous_block["id"]
        previous_block["semanticTableId"] = semantic_id
        current_block["semanticTableId"] = semantic_id
        previous_block["continuedTo"] = current_block["id"]
        current_block["continuedFrom"] = previous_block["id"]

    groups: dict[str, list[dict[str, Any]]] = {}
    for block in blocks:
        groups.setdefault(str(block.get("semanticTableId") or block["id"]), []).append(block)

    for semantic_id, group in groups.items():
        sorted_group = sorted(group, key=lambda block: (int(block["source"].get("page") or 0), bbox_top({"bbox": block["source"].get("bbox")})))
        for index, block in enumerate(sorted_group, start=1):
            block["semanticTableId"] = semantic_id
            block["partIndex"] = index
            block["partCount"] = len(sorted_group)
    return blocks


def build_table_blocks(wild: dict[str, Any]) -> list[dict[str, Any]]:
    blocks = []
    for page in wild.get("pages", []):
        page_table_index = 0
        for element in page.get("elements", []):
            if element.get("type") != "tableBlock":
                continue
            page_table_index += 1
            blocks.append(table_to_semantic_block(page, element, page_table_index))
    return assign_semantic_table_ids(wild, blocks)


def table_comment(block: dict[str, Any]) -> str:
    parts = [
        f"table: {block.get('id')}",
        f"semanticTableId: {block.get('semanticTableId')}",
        f"part: {block.get('partIndex')}/{block.get('partCount')}",
    ]
    if block.get("continuedFrom"):
        parts.append(f"continuedFrom: {block.get('continuedFrom')}")
    if block.get("continuedTo"):
        parts.append(f"continuedTo: {block.get('continuedTo')}")
    return "<!-- " + "; ".join(parts) + " -->"


def write_markdown(blocks: list[dict[str, Any]], output_path: Path, source_path: Path) -> None:
    parts = [
        f"# Tables extracted from {source_path.name}",
        "",
        "<!-- HTML tables are used so colspan/rowspan survive Markdown round-trips. -->",
        "",
    ]
    for index, block in enumerate(blocks, start=1):
        source = block["source"]
        parts.extend([
            f"## Table {index}",
            "",
            f"Source: page {source.get('page')}, element `{source.get('elementId')}`, strategy `{source.get('strategy')}`",
            "",
            table_comment(block),
            "",
            table_to_html(block),
            "",
        ])
    output_path.write_text("\n".join(parts), encoding="utf-8")


def write_html_document(blocks: list[dict[str, Any]], output_path: Path, source_path: Path) -> None:
    css = """
    body {
      margin: 32px;
      color: #111;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
      line-height: 1.5;
      background: #f7f7f7;
    }
    main {
      max-width: 1180px;
      margin: 0 auto;
    }
    section {
      margin: 0 0 32px;
      padding: 20px;
      background: #fff;
      border: 1px solid #ddd;
      border-radius: 8px;
      box-shadow: 0 1px 3px rgba(0, 0, 0, 0.04);
      overflow-x: auto;
    }
    h1 {
      margin: 0 0 24px;
      font-size: 24px;
    }
    h2 {
      margin: 0 0 8px;
      font-size: 18px;
    }
    .source {
      margin: 0 0 16px;
      color: #666;
      font-size: 13px;
    }
    table {
      border-collapse: collapse;
      min-width: 720px;
      background: #fff;
      font-size: 14px;
    }
    td {
      padding: 7px 10px;
      border: 1px solid #999;
      vertical-align: middle;
      white-space: normal;
    }
    """.strip()
    parts = [
        "<!doctype html>",
        '<html lang="zh-CN">',
        "<head>",
        '  <meta charset="utf-8">',
        '  <meta name="viewport" content="width=device-width, initial-scale=1">',
        f"  <title>{html.escape(source_path.name)} tables</title>",
        "  <style>",
        css,
        "  </style>",
        "</head>",
        "<body>",
        "<main>",
        f"  <h1>Tables extracted from {html.escape(source_path.name)}</h1>",
    ]
    for index, block in enumerate(blocks, start=1):
        source = block["source"]
        parts.extend([
            "  <section>",
            f"    <h2>Table {index}</h2>",
            (
                "    <p class=\"source\">"
                f"Source: page {html.escape(str(source.get('page')))}, "
                f"element <code>{html.escape(str(source.get('elementId')))}</code>, "
                f"strategy <code>{html.escape(str(source.get('strategy')))}</code>"
                "</p>"
            ),
            table_to_html(block),
            "  </section>",
        ])
    parts.extend(["</main>", "</body>", "</html>", ""])
    output_path.write_text("\n".join(parts), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract semantic tables from wild geometry JSON.")
    parser.add_argument("wild_json", type=Path)
    parser.add_argument("--md", type=Path, default=None)
    parser.add_argument("--json", type=Path, default=None)
    parser.add_argument("--html", type=Path, default=None)
    args = parser.parse_args()

    input_path = args.wild_json.resolve()
    wild = json.loads(input_path.read_text(encoding="utf-8"))
    blocks = build_table_blocks(wild)

    md_path = args.md.resolve() if args.md else input_path.with_name(f"{input_path.stem}.tables.md")
    json_path = args.json.resolve() if args.json else input_path.with_name(f"{input_path.stem}.tables.semantic.json")
    html_path = args.html.resolve() if args.html else input_path.with_name(f"{input_path.stem}.tables.html")

    semantic = {
        "schema": "pdf-html-bijection.semantic-tables.v1",
        "source": str(input_path),
        "tableCount": len(blocks),
        "tables": blocks,
    }
    json_path.write_text(json.dumps(semantic, ensure_ascii=False, indent=2), encoding="utf-8")
    write_markdown(blocks, md_path, input_path)
    write_html_document(blocks, html_path, input_path)
    print(f"Wrote {json_path}")
    print(f"Wrote {md_path}")
    print(f"Wrote {html_path}")
    print(f"Extracted {len(blocks)} tables")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
