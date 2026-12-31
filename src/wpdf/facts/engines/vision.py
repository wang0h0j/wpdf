"""macOS Vision OCR engine."""
from __future__ import annotations

from typing import Any


class VisionUnavailableError(RuntimeError):
    """Raised when the macOS Vision OCR stack is not installed."""


def vision_available() -> bool:
    try:
        import Quartz  # noqa: F401
        import Vision  # noqa: F401
        from Cocoa import NSData  # noqa: F401
    except ImportError:
        return False
    return True


def _require_vision():
    try:
        import Quartz
        import Vision
        from Cocoa import NSData
        import Foundation
    except ImportError as exc:
        raise VisionUnavailableError(
            "macOS Vision OCR 需要安装可选依赖：pip install 'wpdf[ocr]'"
        ) from exc
    return Quartz, Vision, NSData, Foundation


def _interpolate_missing_x(chars_info: list[dict[str, Any]], abs_x0: float, abs_x1: float) -> None:
    for index, char in enumerate(chars_info):
        if char["text"] == " " and char["x0"] == 0.0 and char["x1"] == 0.0:
            char["is_exact"] = False

    for index, char in enumerate(chars_info):
        if char.get("is_exact", True):
            continue
        prev_x1 = abs_x0
        for previous in range(index - 1, -1, -1):
            if chars_info[previous].get("is_exact"):
                prev_x1 = chars_info[previous]["x1"]
                break
        next_x0 = abs_x1
        for following in range(index + 1, len(chars_info)):
            if chars_info[following].get("is_exact"):
                next_x0 = chars_info[following]["x0"]
                break
        char["x0"] = prev_x1
        char["x1"] = next_x0
        char["is_exact"] = True


def _merge_chars_into_words(chars_info: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    if not chars_info:
        return merged

    current = chars_info[0].copy()
    for index in range(1, len(chars_info)):
        next_char = chars_info[index]
        if not current.get("is_exact", True) or not next_char.get("is_exact", True):
            current["text"] += next_char["text"]
            current["x1"] = max(current["x1"], next_char["x1"])
            continue

        prev_char = chars_info[index - 1]
        prev_width = prev_char["x1"] - prev_char["x0"]
        next_width = next_char["x1"] - next_char["x0"]
        local_avg_width = (prev_width + next_width) / 2.0 or 5
        gap = next_char["x0"] - current["x1"]

        if current["text"].endswith(" "):
            merged.append(current)
            current = next_char.copy()
        elif next_char["text"] == " ":
            current["text"] += next_char["text"]
            current["x1"] = max(current["x1"], next_char["x1"])
        elif (0 <= gap < (local_avg_width * 0.9)) or (gap < 0 and abs(gap) < local_avg_width * 0.2):
            current["text"] += next_char["text"]
            current["x1"] = max(current["x1"], next_char["x1"])
        else:
            merged.append(current)
            current = next_char.copy()

    merged.append(current)
    return merged


def _shrink_vertical_bbox(item: dict[str, Any], ratio: float = 0.1) -> None:
    padding = (item["bottom"] - item["top"]) * ratio
    item["top"] = round(item["top"] + padding, 2)
    item["bottom"] = round(item["bottom"] - padding, 2)


class VisionOcrEngine:
    name = "macos-vision"

    def recognize_page(
        self,
        image_bytes: bytes,
        *,
        pdf_width: float,
        pdf_height: float,
        page_number: int,
    ) -> list[dict[str, Any]]:
        Quartz, Vision, NSData, Foundation = _require_vision()
        ns_data = NSData.dataWithBytes_length_(image_bytes, len(image_bytes))
        ci_image = Quartz.CIImage.imageWithData_(ns_data)
        request_handler = Vision.VNImageRequestHandler.alloc().initWithCIImage_options_(ci_image, None)
        words: list[dict[str, Any]] = []

        def completion_handler(request, error):
            if error:
                print(f"  OCR 第 {page_number} 页发生错误: {error}")
                return
            observations = request.results() or []
            for observation in observations:
                candidate = observation.topCandidates_(1).firstObject()
                text = str(candidate.string() or "")
                if not text:
                    continue

                bbox = observation.boundingBox()
                abs_x0 = bbox.origin.x * pdf_width
                abs_x1 = (bbox.origin.x + bbox.size.width) * pdf_width
                abs_top = pdf_height - (bbox.origin.y + bbox.size.height) * pdf_height
                abs_bottom = pdf_height - bbox.origin.y * pdf_height
                font_size = max(1.0, abs_bottom - abs_top)
                confidence = float(candidate.confidence()) if hasattr(candidate, "confidence") else None

                chars_info: list[dict[str, Any]] = []
                block_top = round(abs_top, 2)
                block_bottom = round(abs_bottom, 2)
                for index, char in enumerate(text):
                    char_x0 = None
                    char_x1 = None
                    try:
                        range_obj = Foundation.NSMakeRange(index, 1)
                        char_box, _err = candidate.boundingBoxForRange_error_(range_obj, None)
                        if char_box:
                            char_bbox = char_box.boundingBox()
                            char_x0 = char_bbox.origin.x * pdf_width
                            char_x1 = (char_bbox.origin.x + char_bbox.size.width) * pdf_width
                    except Exception:
                        pass
                    chars_info.append({
                        "text": char,
                        "x0": char_x0 if char_x0 is not None else 0,
                        "top": block_top,
                        "x1": char_x1 if char_x1 is not None else 0,
                        "bottom": block_bottom,
                        "is_exact": char_x0 is not None and char_x1 is not None,
                    })

                _interpolate_missing_x(chars_info, abs_x0, abs_x1)
                for word in _merge_chars_into_words(chars_info):
                    token = str(word.get("text") or "").strip()
                    if not token:
                        continue
                    word["text"] = token
                    word["x0"] = round(float(word["x0"]), 2)
                    word["x1"] = round(float(word["x1"]), 2)
                    _shrink_vertical_bbox(word)
                    word.pop("is_exact", None)
                    words.append({
                        "text": word["text"],
                        "x0": word["x0"],
                        "x1": word["x1"],
                        "top": word["top"],
                        "bottom": word["bottom"],
                        "size": round(font_size, 2),
                        "fontname": "OCR",
                        "confidence": confidence,
                    })

        request = Vision.VNRecognizeTextRequest.alloc().initWithCompletionHandler_(completion_handler)
        request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        request.setUsesLanguageCorrection_(False)
        request.setRecognitionLanguages_(["zh-Hans", "en-US"])
        success, error = request_handler.performRequests_error_([request], None)
        if not success:
            raise RuntimeError(f"第 {page_number} 页 Vision OCR 失败: {error}")
        return words
