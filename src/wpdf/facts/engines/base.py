"""OCR engine protocol."""
from __future__ import annotations

from typing import Any, Protocol


class OcrEngine(Protocol):
    name: str

    def recognize_page(
        self,
        image_bytes: bytes,
        *,
        pdf_width: float,
        pdf_height: float,
        page_number: int,
    ) -> list[dict[str, Any]]:
        """Return word-level OCR results in PDF coordinates."""
