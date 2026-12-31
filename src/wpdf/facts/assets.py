"""Shared fact helpers: word serialization, image assets, and logo placeholders."""
from __future__ import annotations

from pathlib import Path
from typing import Any

try:
    import fitz
except ImportError:
    fitz = None

from ..spacing import word_separator


def calculate_iou(box_a, box_b) -> float:
    x_left = max(box_a[0], box_b[0])
    y_top = max(box_a[1], box_b[1])
    x_right = min(box_a[2], box_b[2])
    y_bottom = min(box_a[3], box_b[3])

    if x_right < x_left or y_bottom < y_top:
        return 0.0

    intersection_area = (x_right - x_left) * (y_bottom - y_top)
    box_a_area = (box_a[2] - box_a[0]) * (box_a[3] - box_a[1])
    box_b_area = (box_b[2] - box_b[0]) * (box_b[3] - box_b[1])
    union_area = float(box_a_area + box_b_area - intersection_area)
    if union_area <= 0:
        return 0.0
    return intersection_area / union_area


def serialize_word(word: dict[str, Any]) -> dict[str, Any]:
    data = {
        "text": word["text"],
        "x0": word["x0"],
        "x1": word["x1"],
        "top": word["top"],
        "bottom": word["bottom"],
    }
    if "fontname" in word:
        data["fontname"] = word["fontname"]
    if "size" in word:
        data["size"] = word["size"]
    if "non_stroking_color" in word:
        data["nonStrokingColor"] = word["non_stroking_color"]
    if "stroking_color" in word:
        data["strokingColor"] = word["stroking_color"]
    if "confidence" in word:
        data["confidence"] = word["confidence"]
    return data


def should_merge_words(current_word, next_word, gap, avg_char_width) -> bool:
    if abs(next_word["top"] - current_word["top"]) >= 5:
        return False
    return word_separator(
        current_word,
        next_word,
        gap=gap,
        left_char_width=avg_char_width,
    ) == ""


def extract_image_assets(
    pdf_path: str,
    output_path: str,
    map_structure: dict,
    asset_dir: str | None = None,
) -> None:
    if fitz is None:
        print("Warning: PyMuPDF is not available; image assets will remain placeholders.")
        return

    output_file = Path(output_path)
    assets_root = Path(asset_dir) if asset_dir else output_file.with_name(f"{output_file.stem}_assets")
    assets_root.mkdir(parents=True, exist_ok=True)

    doc = fitz.open(pdf_path)
    try:
        for page_info in map_structure.get("pages", []):
            page_number = int(page_info.get("page_number", 1))
            fitz_page = doc[page_number - 1]
            image_index = 0
            for element in page_info.get("elements", []):
                if element.get("type") != "image":
                    continue
                bbox = element.get("bbox")
                if not bbox or bbox[2] <= bbox[0] or bbox[3] <= bbox[1]:
                    continue

                image_index += 1
                clip = fitz.Rect(float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
                pixmap = fitz_page.get_pixmap(matrix=fitz.Matrix(2, 2), clip=clip, alpha=False)
                asset_file = assets_root / f"page-{page_number:03d}-img-{image_index:03d}.png"
                pixmap.save(asset_file)
                element["assetPath"] = asset_file.relative_to(output_file.parent).as_posix()
                element["assetKind"] = element.get("assetKind") or "page-clip"
    finally:
        doc.close()


def add_vector_logo_placeholders(pdf_path: str, map_structure: dict) -> None:
    """Add page-clip placeholders for top-page vector logos not exposed as images."""
    if fitz is None:
        return

    doc = fitz.open(pdf_path)
    try:
        for page_info in map_structure.get("pages", []):
            page_number = int(page_info.get("page_number", 1))
            if page_number != 1:
                continue

            text_tops = [
                element["bbox"][1]
                for element in page_info.get("elements", [])
                if element.get("type") == "text_block" and element.get("bbox")
            ]
            first_title_top = min((top for top in text_tops if top > 100), default=180)
            fitz_page = doc[page_number - 1]

            for drawing in fitz_page.get_drawings():
                rect = drawing.get("rect")
                if not rect:
                    continue
                width = rect.x1 - rect.x0
                height = rect.y1 - rect.y0
                if width < 12 or height < 12:
                    continue
                if rect.y1 >= first_title_top:
                    continue
                if rect.y0 < 90:
                    continue

                bbox = [float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1)]
                existing = [
                    element.get("bbox")
                    for element in page_info.get("elements", [])
                    if element.get("type") == "image"
                ]
                if any(calculate_iou(bbox, other) > 0.5 for other in existing if other):
                    continue

                page_info["elements"].append({
                    "type": "image",
                    "bbox": bbox,
                    "assetKind": "vector-clip",
                })
    finally:
        doc.close()
