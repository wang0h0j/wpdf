#!/usr/bin/env python3
"""Generate a fact-level PDF map for the wild PDF pipeline.

This is the stricter successor to build_structure_map.py.  It extracts low-level
facts and lattice table regions, but deliberately does not ask pdfplumber to
interpret table cells.  Downstream semantic adapters should build table grids
from the recorded geometry and project words into those cells.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import pdfplumber
from tqdm import tqdm

from .assets import (
    add_vector_logo_placeholders,
    extract_image_assets,
    serialize_word,
    should_merge_words,
)
from ..lattice.finder import find_geometric_tables, rect_rule_geom_type


def line_element(line: dict[str, Any]) -> dict[str, Any]:
    element = {
        "type": "line",
        "bbox": (
            line.get("x0", 0),
            line.get("top", 0),
            line.get("x1", 0),
            line.get("bottom", line.get("top", 0)),
        ),
        "x0": line.get("x0", 0),
        "top": line.get("top", 0),
        "x1": line.get("x1", 0),
        "bottom": line.get("bottom", line.get("top", 0)),
    }
    element["width"] = line.get("width", element["x1"] - element["x0"])
    element["height"] = line.get("height", element["bottom"] - element["top"])
    if element["x0"] == element["x1"]:
        element["geom_type"] = "line_vertical"
    elif element["top"] == element["bottom"]:
        element["geom_type"] = "line_horizontal"
    elif element["width"] > element["height"]:
        element["geom_type"] = "line_horizontal"
    else:
        element["geom_type"] = "line_vertical"

    for key in ("pts", "linewidth", "stroke", "fill", "non_stroking_color", "stroking_color"):
        if key in line:
            element[key] = line[key]
    return element


def rect_element(rect: dict[str, Any]) -> dict[str, Any]:
    element = {
        "type": "rect",
        "bbox": (
            rect.get("x0", 0),
            rect.get("top", 0),
            rect.get("x1", 0),
            rect.get("bottom", rect.get("top", 0)),
        ),
        "x0": rect.get("x0", 0),
        "top": rect.get("top", 0),
        "x1": rect.get("x1", 0),
        "bottom": rect.get("bottom", rect.get("top", 0)),
        "geom_type": "rect",
    }
    element["width"] = rect.get("width", element["x1"] - element["x0"])
    element["height"] = rect.get("height", element["bottom"] - element["top"])

    for key in ("fill", "stroke", "non_stroking_color", "stroking_color", "linewidth"):
        if key in rect:
            element[key] = rect[key]

    element["geom_type"] = rect_rule_geom_type(element)
    return element


def word_line_clusters(words: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    if not words:
        return []

    sorted_words = sorted(words, key=lambda word: (word["top"], word["x0"]))
    clusters: list[list[dict[str, Any]]] = []
    current_line = [sorted_words[0]]
    tolerance = max(5, (sorted_words[0]["bottom"] - sorted_words[0]["top"]) * 0.7)

    for next_word in sorted_words[1:]:
        if abs(next_word["top"] - current_line[-1]["top"]) < tolerance:
            current_line.append(next_word)
        else:
            clusters.append(current_line)
            current_line = [next_word]
            tolerance = max(5, (next_word["bottom"] - next_word["top"]) * 0.7)
    clusters.append(current_line)
    return clusters


def text_block_from_cluster(word_cluster: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not word_cluster:
        return None

    sorted_cluster = sorted(word_cluster, key=lambda word: word["x0"])
    merged_words: list[dict[str, Any]] = []
    current = sorted_cluster[0].copy()

    for next_word in sorted_cluster[1:]:
        current_width = current["x1"] - current["x0"]
        avg_char_width = current_width / len(current["text"]) if current.get("text") else 5
        gap = next_word["x0"] - current["x1"]
        if should_merge_words(current, next_word, gap, avg_char_width):
            current["text"] += next_word["text"]
            current["x1"] = max(current["x1"], next_word["x1"])
            current["bottom"] = max(current["bottom"], next_word["bottom"])
        else:
            merged_words.append(current)
            current = next_word.copy()
    merged_words.append(current)

    bbox = (
        min(word["x0"] for word in merged_words),
        min(word["top"] for word in merged_words),
        max(word["x1"] for word in merged_words),
        max(word["bottom"] for word in merged_words),
    )
    return {
        "type": "text_block",
        "bbox": bbox,
        "text": " ".join(word["text"] for word in merged_words),
        "words": [serialize_word(word) for word in merged_words],
    }


def point_inside_bbox(element: dict[str, Any], bbox: tuple[float, float, float, float]) -> bool:
    element_bbox = element.get("bbox")
    if not element_bbox:
        return False
    center_x = (element_bbox[0] + element_bbox[2]) / 2
    center_y = (element_bbox[1] + element_bbox[3]) / 2
    return bbox[0] <= center_x <= bbox[2] and bbox[1] <= center_y <= bbox[3]


def bboxes_overlap(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    return max(a[0], b[0]) < min(a[2], b[2]) and max(a[1], b[1]) < min(a[3], b[3])


def geom_bbox(element: dict[str, Any]) -> tuple[float, float, float, float]:
    return (
        float(element.get("x0", 0)),
        float(element.get("top", 0)),
        float(element.get("x1", 0)),
        float(element.get("bottom", element.get("top", 0))),
    )


def is_horizontal_geom(element: dict[str, Any]) -> bool:
    x0, top, x1, bottom = geom_bbox(element)
    return element.get("geom_type") == "line_horizontal" or (x1 - x0 > 5 and abs(bottom - top) <= 1)


def is_vertical_geom(element: dict[str, Any]) -> bool:
    x0, top, x1, bottom = geom_bbox(element)
    return element.get("geom_type") == "line_vertical" or (bottom - top > 5 and abs(x1 - x0) <= 1)


def line_geometry(element: dict[str, Any]) -> dict[str, Any]:
    x0, top, x1, bottom = geom_bbox(element)
    geometry = {
        "x0": x0,
        "top": top,
        "x1": x1,
        "bottom": bottom,
        "geom_type": element.get("geom_type", "line"),
    }
    for key in (
        "linewidth",
        "stroke",
        "fill",
        "non_stroking_color",
        "stroking_color",
        "pts",
        "is_virtual",
    ):
        if key in element:
            geometry[key] = element[key]
    return geometry


def find_single_row_lattice_tables(
    page_elements: list[dict[str, Any]],
    existing_tables: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    tolerance = 1.0
    horizontals = [
        element for element in page_elements
        if element.get("type") in {"line", "rect"} and is_horizontal_geom(element)
    ]
    verticals = [
        element for element in page_elements
        if element.get("type") in {"line", "rect"} and is_vertical_geom(element)
    ]
    text_blocks = [element for element in page_elements if element.get("type") == "text_block"]
    existing_bboxes = [tuple(float(value) for value in table["bbox"]) for table in existing_tables]
    candidates: list[dict[str, Any]] = []

    for top_line in horizontals:
        top_box = geom_bbox(top_line)
        if top_box[2] - top_box[0] < 100:
            continue
        for bottom_line in horizontals:
            bottom_box = geom_bbox(bottom_line)
            height = bottom_box[1] - top_box[1]
            if not (8 <= height <= 40):
                continue
            left = max(top_box[0], bottom_box[0])
            right = min(top_box[2], bottom_box[2])
            if right - left < 100:
                continue
            row_verticals = [
                line for line in verticals
                if left - tolerance <= geom_bbox(line)[0] <= right + tolerance
                and geom_bbox(line)[1] <= top_box[1] + tolerance
                and geom_bbox(line)[3] >= bottom_box[1] - tolerance
            ]
            if len(row_verticals) < 3:
                continue
            xs = sorted({round(geom_bbox(line)[0], 2) for line in row_verticals})
            if len(xs) < 3:
                continue
            bbox = (min(left, xs[0]), top_box[1], max(right, xs[-1]), bottom_box[1])
            if any(bboxes_overlap(bbox, existing) for existing in existing_bboxes):
                continue
            if not any(point_inside_bbox(text, bbox) for text in text_blocks):
                continue
            geoms = [line_geometry(top_line), line_geometry(bottom_line)]
            geoms.extend(line_geometry(line) for line in row_verticals)
            candidates.append({
                "type": "table",
                "bbox": bbox,
                "parsing_strategy": "lattice",
                "reason": f"Found single-row lattice continuation ({len(xs) - 1} cells)",
                "geometries": geoms,
            })
            existing_bboxes.append(bbox)

    return candidates


def enrich_table_with_words(table: dict[str, Any], page_elements: list[dict[str, Any]]) -> None:
    bbox = table["bbox"]
    table_text_blocks = []
    table_words = []

    for element in page_elements:
        if element.get("type") != "text_block" or not point_inside_bbox(element, bbox):
            continue
        table_text_blocks.append(element.get("text", ""))
        table_words.extend(element.get("words", []))

    if table_text_blocks:
        table["text"] = "\n".join(table_text_blocks)
    if table_words:
        table["words"] = table_words
    table["tableExtraction"] = "geometry_words"


def expand_table_bbox_to_geometries(table: dict[str, Any]) -> None:
    geoms = table.get("geometries") or []
    boxes = []
    for geometry in geoms:
        try:
            boxes.append([
                float(geometry["x0"]),
                float(geometry["top"]),
                float(geometry["x1"]),
                float(geometry.get("bottom", geometry["top"])),
            ])
        except (KeyError, TypeError, ValueError):
            continue
    if not boxes:
        return

    bbox = table.get("bbox") or [boxes[0][0], boxes[0][1], boxes[0][2], boxes[0][3]]
    table["bbox"] = [
        min(float(bbox[0]), *(box[0] for box in boxes)),
        min(float(bbox[1]), *(box[1] for box in boxes)),
        max(float(bbox[2]), *(box[2] for box in boxes)),
        max(float(bbox[3]), *(box[3] for box in boxes)),
    ]


def analyze_page_layout(
    page,
    ocr_words: list[dict[str, Any]] | None = None,
    *,
    lines: list[dict[str, Any]] | None = None,
    rects: list[dict[str, Any]] | None = None,
    images: list[dict[str, Any]] | None = None,
    fact_source: str = "native",
    ocr_engine: str | None = None,
) -> dict[str, Any]:
    orientation = "portrait" if page.width <= page.height else "landscape"
    words = ocr_words or page.extract_words(
        x_tolerance=2,
        y_tolerance=2,
        keep_blank_chars=False,
        extra_attrs=["fontname", "size", "non_stroking_color", "stroking_color"],
    )
    page_lines = lines if lines is not None else page.lines
    page_rects = rects if rects is not None else page.rects
    page_images = images if images is not None else page.images

    page_elements: list[dict[str, Any]] = []
    page_elements.extend(line_element(line) for line in page_lines)
    page_elements.extend(rect_element(rect) for rect in page_rects)

    for cluster in word_line_clusters(words):
        text_block = text_block_from_cluster(cluster)
        if text_block:
            page_elements.append(text_block)

    for image in page_images:
        page_elements.append({
            "type": "image",
            "bbox": [image["x0"], image["top"], image["x1"], image["bottom"]],
        })

    geometric_tables = find_geometric_tables(
        page if fact_source == "native" else None,
        page_elements,
        lines=page_lines,
        rects=page_rects,
        page_bbox=(0.0, 0.0, float(page.width), float(page.height)),
    )
    final_tables = [
        table
        for table in geometric_tables
        if table.get("parsing_strategy") == "lattice"
    ]
    final_tables.extend(find_single_row_lattice_tables(page_elements, final_tables))

    for table in final_tables:
        expand_table_bbox_to_geometries(table)
        enrich_table_with_words(table, page_elements)

    table_bboxes = [table["bbox"] for table in final_tables]
    elements_to_keep = []
    for element in page_elements:
        if element.get("type") == "text_block" and any(point_inside_bbox(element, bbox) for bbox in table_bboxes):
            continue
        elements_to_keep.append(element)

    elements_to_keep.extend(final_tables)
    elements_to_keep.sort(key=lambda element: (element["bbox"][1], element["bbox"][0]))

    summary = {
        "page_number": page.page_number,
        "dimensions": (page.width, page.height),
        "orientation": orientation,
        "factSource": fact_source,
        "elements": elements_to_keep,
    }
    if ocr_engine:
        summary["ocrEngine"] = ocr_engine
    return summary


def generate_pdf_map(
    pdf_path: str,
    output_path: str,
    asset_dir: str | None = None,
    *,
    ocr: str = "auto",
    progress_position: int = 0,
    leave_progress: bool = True,
    show_progress: bool = True,
) -> None:
    map_structure: dict[str, Any] = {
        "pdf_path": str(Path(pdf_path).resolve()),
        "map_kind": "gpt-pdf-map",
        "schema_version": 1,
        "pages": [],
    }

    with pdfplumber.open(pdf_path) as pdf:
        pages = tqdm(
            pdf.pages,
            desc=Path(pdf_path).name,
            unit="页",
            position=progress_position,
            leave=leave_progress,
            dynamic_ncols=True,
            disable=not show_progress,
        )
        from .ocr import extract_ocr_page_facts, normalize_ocr_mode, page_needs_ocr

        ocr_mode = normalize_ocr_mode(ocr)
        for index, page in enumerate(pages):
            if page_needs_ocr(page, ocr_mode):
                ocr_facts = extract_ocr_page_facts(pdf_path, index)
                native_lines = list(page.lines)
                page_summary = analyze_page_layout(
                    page,
                    ocr_facts["words"],
                    lines=native_lines or ocr_facts["lines"],
                    rects=list(page.rects),
                    fact_source="ocr",
                    ocr_engine=ocr_facts["engine"],
                )
            else:
                page_summary = analyze_page_layout(page)
            page_summary["page_number"] = index + 1
            map_structure["pages"].append(page_summary)

    add_vector_logo_placeholders(pdf_path, map_structure)
    extract_image_assets(pdf_path, output_path, map_structure, asset_dir)

    with open(output_path, "w", encoding="utf-8") as output_file:
        json.dump(map_structure, output_file, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate a fact-level GPT PDF map.")
    parser.add_argument("pdf_path", help="Path to the PDF file.")
    parser.add_argument("output_path", help="Path to save the output JSON map.")
    parser.add_argument("--asset-dir", default=None, help="Directory to save extracted image assets.")
    args = parser.parse_args()

    generate_pdf_map(args.pdf_path, args.output_path, args.asset_dir)
