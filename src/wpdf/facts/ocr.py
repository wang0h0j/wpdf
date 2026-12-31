"""OCR fact extraction for scanned or text-poor PDF pages."""
from __future__ import annotations

from typing import Any

import fitz

from .engines.vision import VisionOcrEngine, VisionUnavailableError, vision_available
from .geometry_from_image import extract_lines_from_image

OCR_ZOOM = 4.0
AUTO_OCR_MIN_CHARS = 20


def normalize_ocr_mode(mode: str | None) -> str:
    value = (mode or "auto").strip().lower()
    if value not in {"auto", "on", "off"}:
        raise ValueError(f"不支持的 OCR 模式：{mode}")
    return value


def native_text_length(page) -> int:
    words = page.extract_words(
        x_tolerance=2,
        y_tolerance=2,
        keep_blank_chars=False,
    )
    return sum(len(str(word.get("text") or "").strip()) for word in words)


def page_needs_ocr(page, mode: str) -> bool:
    mode = normalize_ocr_mode(mode)
    if mode == "off":
        return False
    if mode == "on":
        return True
    return native_text_length(page) < AUTO_OCR_MIN_CHARS


def render_page_png(pdf_path: str, page_index: int, zoom: float = OCR_ZOOM) -> tuple[bytes, float, float]:
    doc = fitz.open(pdf_path)
    try:
        page = doc[page_index]
        pixmap = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
        return pixmap.tobytes("png"), float(page.rect.width), float(page.rect.height)
    finally:
        doc.close()


def ocr_lines_as_pdfplumber(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    converted = []
    for line in lines:
        converted.append({
            "x0": line["x0"],
            "top": line["top"],
            "x1": line["x1"],
            "bottom": line["bottom"],
            "width": line.get("width", abs(float(line["x1"]) - float(line["x0"]))),
            "height": line.get("height", abs(float(line["bottom"]) - float(line["top"]))),
            "linewidth": 1.0,
            "geom_type": "line_horizontal" if line.get("orientation") == "horizontal" else "line_vertical",
        })
    return converted


def extract_ocr_page_facts(
    pdf_path: str,
    page_index: int,
    *,
    engine: VisionOcrEngine | None = None,
) -> dict[str, Any]:
    if not vision_available():
        raise VisionUnavailableError(
            "当前环境无法使用 macOS Vision OCR。请在 macOS 上安装：pip install 'wpdf[ocr]'"
        )

    image_bytes, pdf_width, pdf_height = render_page_png(pdf_path, page_index)
    ocr_engine = engine or VisionOcrEngine()
    words = ocr_engine.recognize_page(
        image_bytes,
        pdf_width=pdf_width,
        pdf_height=pdf_height,
        page_number=page_index + 1,
    )
    lines = ocr_lines_as_pdfplumber(
        extract_lines_from_image(image_bytes, pdf_width, pdf_height)
    )
    return {
        "words": words,
        "lines": lines,
        "rects": [],
        "engine": ocr_engine.name,
        "width": pdf_width,
        "height": pdf_height,
    }
