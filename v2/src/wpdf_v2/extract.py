"""Extract record facts, normalizing CropBox pages before lattice analysis."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pdfplumber

from wpdf.facts.native import analyze_page_layout
from wpdf.ir.adapter import adapt_structure_map
from wpdf.semantic.tables import build_table_blocks

try:
    import fitz
except ImportError:
    fitz = None


def plumber_crop_bbox(plumber_page, fitz_page) -> tuple[float, float, float, float] | None:
    media = fitz_page.mediabox
    crop = fitz_page.cropbox
    unusual = (
        abs(float(crop.x0) - float(media.x0)) > 1
        or abs(float(crop.x1) - float(media.x1)) > 1
        or abs(float(crop.y0) - float(media.y0)) > 1
        or abs(float(crop.y1) - float(media.y1)) > 1
    )
    if not unusual:
        return None
    page_x0, page_top, page_x1, page_bottom = [float(v) for v in plumber_page.bbox]
    x0 = max(page_x0, float(crop.x0) - float(media.x0))
    x1 = min(page_x1, float(crop.x1) - float(media.x0))
    top = max(page_top, float(plumber_page.height) - (float(crop.y1) - float(media.y0)))
    bottom = min(page_bottom, float(plumber_page.height) - (float(crop.y0) - float(media.y0)))
    if x1 - x0 < 1 or bottom - top < 1:
        return None
    return (x0, top, x1, bottom)


def generate_cropped_map(pdf_path: Path, output_path: Path) -> dict[str, Any]:
    map_structure: dict[str, Any] = {
        "pdf_path": str(pdf_path.resolve()),
        "map_kind": "wpdf-v2-record-map",
        "schema_version": 1,
        "pages": [],
    }
    fitz_doc = fitz.open(pdf_path) if fitz is not None else None
    try:
        with pdfplumber.open(pdf_path) as pdf:
            for index, page in enumerate(pdf.pages):
                work_page = page
                crop_bbox = None
                if fitz_doc is not None:
                    crop_bbox = plumber_crop_bbox(page, fitz_doc[index])
                if crop_bbox is not None:
                    work_page = page.crop(crop_bbox, relative=False)
                summary = analyze_page_layout(work_page)
                summary["page_number"] = index + 1
                if crop_bbox is not None:
                    summary["cropBox"] = list(crop_bbox)
                    summary["dimensions"] = (work_page.width, work_page.height)
                map_structure["pages"].append(summary)
    finally:
        if fitz_doc is not None:
            fitz_doc.close()

    output_path.write_text(json.dumps(map_structure, ensure_ascii=False, indent=2), encoding="utf-8")
    return map_structure


COORD_KEYS = ("x0", "x1", "top", "bottom")


def _shift_box(values: list[Any], dx: float, dy: float) -> list[float]:
    box = [float(v) for v in values]
    if len(box) >= 4:
        box[0] -= dx
        box[1] -= dy
        box[2] -= dx
        box[3] -= dy
    return box


def _shift_mapping(item: dict[str, Any], dx: float, dy: float) -> None:
    if "bbox" in item and item["bbox"] is not None:
        item["bbox"] = _shift_box(list(item["bbox"]), dx, dy)
    for key in COORD_KEYS:
        if key in item and item[key] is not None:
            delta = dx if key in {"x0", "x1"} else dy
            item[key] = float(item[key]) - delta
    for word in item.get("words") or []:
        _shift_mapping(word, dx, dy)
    for cell_row in item.get("cells") or []:
        if isinstance(cell_row, list):
            for cell in cell_row:
                if isinstance(cell, dict):
                    _shift_mapping(cell, dx, dy)
        elif isinstance(cell_row, dict):
            _shift_mapping(cell_row, dx, dy)
    for geometry in item.get("geometries") or []:
        if isinstance(geometry, dict):
            _shift_mapping(geometry, dx, dy)


def normalize_crop_coordinates(raw: dict[str, Any], wild: dict[str, Any]) -> None:
    raw_pages = {int(page.get("page_number") or 0): page for page in raw.get("pages", [])}
    for page in wild.get("pages", []):
        raw_page = raw_pages.get(int(page.get("pageNumber") or 0))
        crop = (raw_page or {}).get("cropBox")
        if not crop:
            continue
        dx = float(crop[0])
        dy = float(crop[1])
        page["cropBox"] = list(crop)
        if abs(dx) < 0.5 and abs(dy) < 0.5:
            continue
        for element in page.get("elements", []):
            _shift_mapping(element, dx, dy)


def extract_record(pdf_path: Path, work_dir: Path, ocr: str = "off") -> dict[str, Any]:
    work_dir.mkdir(parents=True, exist_ok=True)
    raw_path = work_dir / f"{pdf_path.stem}.raw.json"
    raw = generate_cropped_map(pdf_path, raw_path)
    wild = adapt_structure_map(raw)
    normalize_crop_coordinates(raw, wild)
    tables = {
        str(block.get("source", {}).get("elementId")): block
        for block in build_table_blocks(wild)
    }
    return {"raw": raw, "wild": wild, "tables": tables}
