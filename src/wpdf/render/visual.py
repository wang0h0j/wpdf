#!/usr/bin/env python3
"""Combine semantic text and table previews into a page-ordered HTML document."""
from __future__ import annotations

import argparse
import html
import json
from pathlib import Path
from typing import Any

from .tables import render_table
from ..semantic.text import (
    block_visual_width,
    build_text_blocks,
    html_color,
    render_toc_entry,
    render_visual_lines,
)


def bbox(element: dict[str, Any]) -> list[float]:
    return [float(value) for value in element.get("bbox", [0, 0, 0, 0])]


def block_bbox(block: dict[str, Any]) -> list[float]:
    return [float(value) for value in block.get("source", {}).get("bbox", [0, 0, 0, 0])]


def bbox_center(box: list[float]) -> tuple[float, float]:
    return ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)


def decoration_line_width(element: dict[str, Any], fallback: float = 0.5) -> float:
    element_box = bbox(element)
    if element.get("sourceType") == "rect" and element.get("fill"):
        geom_type = element.get("geomType")
        if geom_type == "line_horizontal":
            return max(0.1, element_box[3] - element_box[1])
        if geom_type == "line_vertical":
            return max(0.1, element_box[2] - element_box[0])
    try:
        return max(0.1, float(element.get("linewidth") or fallback))
    except (TypeError, ValueError):
        return fallback


def is_inside_bbox(inner_box: list[float], outer_box: list[float], tolerance: float = 1.0) -> bool:
    cx, cy = bbox_center(inner_box)
    return (
        outer_box[0] - tolerance <= cx <= outer_box[2] + tolerance
        and outer_box[1] - tolerance <= cy <= outer_box[3] + tolerance
    )


def should_skip_decoration(element: dict[str, Any], table_bboxes: list[list[float]]) -> bool:
    if element.get("type") != "decoration":
        return False
    if element.get("geomType") == "rect":
        return True
    element_box = bbox(element)
    return any(is_inside_bbox(element_box, table_box) for table_box in table_bboxes)


def merge_collinear_decorations(elements: list[dict[str, Any]], tolerance: float = 0.75) -> list[dict[str, Any]]:
    def axis_key(element: dict[str, Any]) -> tuple[str, float, float]:
        element_box = bbox(element)
        geom_type = str(element.get("geomType", ""))
        width_key = round(decoration_line_width(element), 2)
        if geom_type == "line_vertical":
            return f"{geom_type}:{width_key}", round(element_box[0] / tolerance) * tolerance, round(element_box[2] / tolerance) * tolerance
        if geom_type == "line_horizontal":
            return f"{geom_type}:{width_key}", round(element_box[1] / tolerance) * tolerance, round(element_box[3] / tolerance) * tolerance
        return geom_type, element_box[0], element_box[1]

    merged: list[dict[str, Any]] = []
    groups: dict[tuple[str, float, float], list[dict[str, Any]]] = {}
    for element in elements:
        if element.get("geomType") not in {"line_vertical", "line_horizontal"}:
            merged.append(element)
            continue
        groups.setdefault(axis_key(element), []).append(element)

    for (group_type, _, _), group in groups.items():
        geom_type = group_type.split(":", 1)[0]
        if geom_type == "line_vertical":
            sorted_group = sorted(group, key=lambda element: bbox(element)[1])
            range_indexes = (1, 3)
            fixed_indexes = (0, 2)
        else:
            sorted_group = sorted(group, key=lambda element: bbox(element)[0])
            range_indexes = (0, 2)
            fixed_indexes = (1, 3)

        current = dict(sorted_group[0])
        current_box = bbox(current)
        source_ids = [str(current.get("id"))]
        for element in sorted_group[1:]:
            element_box = bbox(element)
            if element_box[range_indexes[0]] <= current_box[range_indexes[1]] + tolerance:
                current_box[range_indexes[1]] = max(current_box[range_indexes[1]], element_box[range_indexes[1]])
                current_box[fixed_indexes[0]] = min(current_box[fixed_indexes[0]], element_box[fixed_indexes[0]])
                current_box[fixed_indexes[1]] = max(current_box[fixed_indexes[1]], element_box[fixed_indexes[1]])
                source_ids.append(str(element.get("id")))
                continue
            current["bbox"] = current_box
            current["id"] = "+".join(source_ids)
            merged.append(current)
            current = dict(element)
            current_box = bbox(current)
            source_ids = [str(current.get("id"))]
        current["bbox"] = current_box
        current["id"] = "+".join(source_ids)
        merged.append(current)

    return sorted(merged, key=lambda element: (bbox(element)[1], bbox(element)[0]))


def extract_outer_frame(elements: list[dict[str, Any]], tolerance: float = 1.0) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    verticals = [element for element in elements if element.get("geomType") == "line_vertical"]
    horizontals = [element for element in elements if element.get("geomType") == "line_horizontal"]
    if len(verticals) < 2 or len(horizontals) < 2:
        return None, elements

    left_line = min(verticals, key=lambda element: bbox(element)[0])
    right_line = max(verticals, key=lambda element: bbox(element)[0])
    top_line = min(horizontals, key=lambda element: bbox(element)[1])
    bottom_line = max(horizontals, key=lambda element: bbox(element)[1])
    left_box = bbox(left_line)
    right_box = bbox(right_line)
    top_box = bbox(top_line)
    bottom_box = bbox(bottom_line)

    if (
        abs(left_box[1] - top_box[1]) > tolerance
        or abs(right_box[1] - top_box[1]) > tolerance
        or abs(left_box[3] - bottom_box[1]) > tolerance
        or abs(right_box[3] - bottom_box[1]) > tolerance
    ):
        return None, elements

    frame_ids = {
        id(left_line),
        id(right_line),
        id(top_line),
        id(bottom_line),
    }
    frame = {
        "type": "decoration",
        "geomType": "frame",
        "id": "+".join(str(element.get("id")) for element in (top_line, left_line, right_line, bottom_line)),
        "linewidth": max(
            decoration_line_width(element)
            for element in (top_line, left_line, right_line, bottom_line)
        ),
        "bbox": [
            min(left_box[0], top_box[0]),
            min(top_box[1], left_box[1], right_box[1]),
            max(right_box[0], top_box[2], bottom_box[2]),
            max(bottom_box[1], left_box[3], right_box[3]),
        ],
    }
    remainder = [element for element in elements if id(element) not in frame_ids]
    return frame, remainder


def relative_asset_src(asset_path: Path, output_dir: Path) -> str:
    try:
        return asset_path.resolve().relative_to(output_dir.resolve()).as_posix()
    except ValueError:
        return asset_path.as_posix()


def render_text_block(block: dict[str, Any]) -> str:
    style = block["style"]
    role = block["role"]
    tag = "h1" if role == "title" else "h2" if role == "heading" else "h3" if role == "subheading" else "p"
    box = block_bbox(block)
    width = block_visual_width(block)
    group_role = str(block.get("groupRole") or "")
    classes = f"semantic-text role-{role}"
    if group_role:
        classes += f" group-{group_role}"
    content = render_toc_entry(block) if role == "tocEntry" else render_visual_lines(block)
    return (
        f'<{tag} class="{html.escape(classes)}" '
        f'data-source-id="{html.escape(str(block["source"].get("elementId")))}" '
        f'data-semantic-group="{html.escape(str(block.get("semanticGroup") or ""))}" '
        f'style="margin-left:{box[0]:.2f}pt;width:{width:.2f}pt;'
        f'text-align:{html.escape(str(style["align"]))};'
        f'font-size:{float(style["fontSize"]):.2f}pt;'
        f'color:{html_color(style["color"])};">'
        f"{content}</{tag}>"
    )


def collect_table_items(wild: dict[str, Any], font_scale: float, line_height: float) -> tuple[list[dict[str, Any]], list[str]]:
    items = []
    css_parts = []
    for page in wild.get("pages", []):
        for element in page.get("elements", []):
            if element.get("type") != "tableBlock":
                continue
            table_html, table_css = render_table(element, font_scale, line_height)
            table_box = bbox(element)
            css_parts.append(table_css)
            items.append({
                "page": page.get("pageNumber"),
                "top": table_box[1],
                "bottom": table_box[3],
                "html": (
                    f'<div class="semantic-table" data-source-id="{html.escape(str(element.get("id")))}" '
                    f'style="margin-left:{table_box[0]:.2f}pt;width:{table_box[2] - table_box[0]:.2f}pt;">'
                    f"{table_html}</div>"
                ),
            })
    return items, css_parts


def collect_text_items(wild: dict[str, Any]) -> list[dict[str, Any]]:
    items = []
    for block in build_text_blocks(wild, include_page_numbers=True):
        box = block_bbox(block)
        items.append({
            "page": block.get("source", {}).get("page"),
            "top": box[1],
            "bottom": box[3],
            "html": render_text_block(block),
        })
    return items


def collect_decoration_overlays(wild: dict[str, Any]) -> dict[int, list[str]]:
    overlays: dict[int, list[str]] = {}
    for page in wild.get("pages", []):
        page_elements = page.get("elements", [])
        table_bboxes = [bbox(element) for element in page_elements if element.get("type") == "tableBlock"]
        decoration_elements = [
            element
            for element in page_elements
            if element.get("type") == "decoration" and not should_skip_decoration(element, table_bboxes)
        ]
        merged_decorations = merge_collinear_decorations(decoration_elements)
        frame, merged_decorations = extract_outer_frame(merged_decorations)
        if frame:
            frame_box = bbox(frame)
            overlays.setdefault(int(page.get("pageNumber") or 0), []).append(
                f'<div class="semantic-decoration frame" '
                f'data-source-id="{html.escape(str(frame.get("id")))}" '
                f'style="left:{frame_box[0]:.2f}pt;top:{frame_box[1]:.2f}pt;'
                f'width:{frame_box[2] - frame_box[0]:.2f}pt;height:{frame_box[3] - frame_box[1]:.2f}pt;'
                f'border-width:{decoration_line_width(frame):.2f}pt;"></div>'
            )
        for element in merged_decorations:
            element_box = bbox(element)
            thickness = decoration_line_width(element)
            geom_type = element.get("geomType")
            width = max(thickness, element_box[2] - element_box[0])
            height = max(thickness, element_box[3] - element_box[1])
            left = element_box[0]
            top = element_box[1]
            if geom_type == "line_horizontal":
                top = (element_box[1] + element_box[3]) / 2 - thickness / 2
                height = thickness
            elif geom_type == "line_vertical":
                left = (element_box[0] + element_box[2]) / 2 - thickness / 2
                width = thickness
            overlays.setdefault(int(page.get("pageNumber") or 0), []).append(
                f'<div class="semantic-decoration {html.escape(str(element.get("geomType", "")))}" '
                f'data-source-id="{html.escape(str(element.get("id")))}" '
                f'style="left:{left:.2f}pt;top:{top:.2f}pt;'
                f'width:{width:.2f}pt;height:{height:.2f}pt;"></div>'
            )
    return overlays


def collect_image_items(wild: dict[str, Any], base_dir: Path, output_dir: Path) -> list[dict[str, Any]]:
    items = []
    for page in wild.get("pages", []):
        for element in page.get("elements", []):
            if element.get("type") not in {"imageBlock", "imagePlaceholder"}:
                continue
            element_box = bbox(element)
            width = max(1.0, element_box[2] - element_box[0])
            height = max(1.0, element_box[3] - element_box[1])
            if element.get("type") == "imageBlock" and element.get("assetPath"):
                src = relative_asset_src(base_dir / str(element["assetPath"]), output_dir)
                html_content = (
                    f'<img class="semantic-image" data-source-id="{html.escape(str(element.get("id")))}" '
                    f'src="{html.escape(src)}" style="width:{width:.2f}pt;height:{height:.2f}pt;">'
                )
            else:
                html_content = (
                    f'<div class="semantic-image-placeholder" data-source-id="{html.escape(str(element.get("id")))}" '
                    f'style="width:{width:.2f}pt;height:{height:.2f}pt;">IMAGE</div>'
                )
            items.append({
                "page": page.get("pageNumber"),
                "top": element_box[1],
                "bottom": element_box[3],
                "html": (
                    f'<div class="semantic-image-wrap" style="margin-left:{element_box[0]:.2f}pt;'
                    f'width:{width:.2f}pt;height:{height:.2f}pt;">{html_content}</div>'
                ),
            })
    return items


def render_page(page: dict[str, Any], items: list[dict[str, Any]], overlays: list[str]) -> str:
    page_items = sorted(items, key=lambda item: (item["top"], item["bottom"]))
    parts = []
    cursor_bottom = 0.0
    for item in page_items:
        margin_top = max(0.0, item["top"] - cursor_bottom)
        item_height = max(0.5, item["bottom"] - item["top"])
        parts.append(
            f'<div class="flow-item" style="margin-top:{margin_top:.2f}pt;height:{item_height:.2f}pt">'
            f'{item["html"]}</div>'
        )
        cursor_bottom = max(cursor_bottom, item["bottom"])
    return (
        f'<section class="semantic-page" data-page="{html.escape(str(page.get("pageNumber")))}" '
        f'style="width:{float(page.get("width") or 0):.2f}pt;height:{float(page.get("height") or 0):.2f}pt;">'
        f'<div class="overlay-layer">{"".join(overlays)}</div>'
        f'<div class="flow-layer">{"".join(parts)}</div></section>'
    )


def render_html_document(
    wild: dict[str, Any],
    base_dir: Path,
    output_dir: Path,
    font_scale: float,
    line_height: float,
    padding_x: float,
    padding_y: float,
) -> str:
    text_items = collect_text_items(wild)
    table_items, table_css = collect_table_items(wild, font_scale, line_height)
    decoration_overlays = collect_decoration_overlays(wild)
    image_items = collect_image_items(wild, base_dir, output_dir)
    all_items = text_items + table_items + image_items
    pages = []
    for page in wild.get("pages", []):
        page_number = page.get("pageNumber")
        pages.append(
            render_page(
                page,
                [item for item in all_items if item["page"] == page_number],
                decoration_overlays.get(int(page_number or 0), []),
            )
        )

    title = Path(wild.get("pdfPath") or "document").stem
    doc = f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(title)} semantic visual</title>
  <style>
    body {{
      margin: 0;
      background: #dfe4ea;
      color: #111;
      font-family: 'Songti SC', STSong, SimSun, serif;
    }}
    main {{
      padding: 24px 0;
    }}
    .semantic-page {{
      position: relative;
      margin: 0 auto 24px;
      background: #fff;
      box-shadow: 0 4px 24px rgba(0, 0, 0, .18);
      overflow: hidden;
    }}
    .overlay-layer {{
      position: absolute;
      inset: 0;
      pointer-events: none;
      z-index: 2;
    }}
    .flow-layer {{
      position: relative;
      z-index: 1;
    }}
    .flow-item {{
      display: block;
      overflow: visible;
    }}
    .semantic-text {{
      margin: 0;
      line-height: 1;
      white-space: normal;
    }}
    .semantic-text.role-title,
    .semantic-text.role-heading {{
      line-height: 1;
    }}
    .text-line {{
      display: block;
      white-space: nowrap;
      text-justify: inter-character;
    }}
    .text-run {{
      position: absolute;
      white-space: nowrap;
    }}
    .semantic-text.role-tocEntry {{
      line-height: 1;
    }}
    .toc-entry-line {{
      display: flex;
      align-items: baseline;
      width: 100%;
      white-space: nowrap;
    }}
    .toc-label {{
      flex: 0 1 auto;
    }}
    .toc-leader {{
      flex: 1 1 auto;
      min-width: 12pt;
      margin: 0 4pt;
      border-bottom: 1px dotted currentColor;
      transform: translateY(-0.22em);
    }}
    .toc-page {{
      flex: 0 0 auto;
      min-width: 2.2em;
      text-align: right;
      font-variant-numeric: tabular-nums;
    }}
    .semantic-table {{
      display: block;
      background: white;
    }}
    .semantic-decoration {{
      position: absolute;
      background: #111;
    }}
    .semantic-decoration.frame {{
      background: transparent;
      border: .5pt solid #111;
      box-sizing: border-box;
    }}
    .semantic-image-wrap {{
      display: block;
    }}
    .semantic-image {{
      display: block;
      object-fit: fill;
    }}
    .semantic-image-placeholder {{
      display: flex;
      align-items: center;
      justify-content: center;
      background: #f3f4f6;
      border: 1pt dashed #9ca3af;
      color: #6b7280;
      font-size: 10pt;
      box-sizing: border-box;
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
    .align-left {{ text-align: left; }}
    .align-center {{ text-align: center; }}
    .align-right {{ text-align: right; }}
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
    {''.join(pages)}
  </main>
</body>
</html>
"""
    return doc


def write_html(
    wild: dict[str, Any],
    output_path: Path,
    base_dir: Path,
    font_scale: float,
    line_height: float,
    padding_x: float,
    padding_y: float,
) -> None:
    doc = render_html_document(
        wild,
        base_dir,
        output_path.parent,
        font_scale,
        line_height,
        padding_x,
        padding_y,
    )
    output_path.write_text(doc, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Combine semantic text and tables into visual HTML.")
    parser.add_argument("wild_json", type=Path)
    parser.add_argument("--html", type=Path, default=None)
    parser.add_argument("--font-scale", type=float, default=1.0)
    parser.add_argument("--line-height", type=float, default=1.05)
    parser.add_argument("--padding-x", type=float, default=0.4)
    parser.add_argument("--padding-y", type=float, default=1.3)
    args = parser.parse_args()

    input_path = args.wild_json.resolve()
    output_path = args.html.resolve() if args.html else input_path.with_name(f"{input_path.stem}.semantic.visual.html")
    wild = json.loads(input_path.read_text(encoding="utf-8"))
    write_html(wild, output_path, input_path.parent, args.font_scale, args.line_height, args.padding_x, args.padding_y)
    print(f"Wrote {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
