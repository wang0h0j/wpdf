#!/usr/bin/env python3
"""Extract semantic text blocks from wild geometry JSON."""
from __future__ import annotations

import argparse
import html
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from ..characters import semantic_text


def clean_text(value: Any) -> str:
    return semantic_text(value).strip()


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


def dominant_word_value(words: list[dict[str, Any]], key: str, default: Any = None) -> Any:
    values = [word.get(key) for word in words if word.get(key) is not None]
    if not values:
        return default
    normalized = [tuple(value) if isinstance(value, list) else value for value in values]
    return Counter(normalized).most_common(1)[0][0]


def median_font_size(words: list[dict[str, Any]]) -> float:
    sizes = [float(word.get("size") or 0) for word in words if word.get("size")]
    if not sizes:
        return 10.5
    sizes.sort()
    return sizes[len(sizes) // 2]


def text_alignment(element: dict[str, Any], page_width: float) -> str:
    bbox = element.get("bbox") or [0, 0, page_width, 0]
    text_center = (float(bbox[0]) + float(bbox[2])) / 2
    page_center = page_width / 2
    width = max(1.0, float(bbox[2]) - float(bbox[0]))
    if abs(text_center - page_center) <= max(4.0, page_width * 0.035):
        return "center"
    if float(bbox[0]) > page_width * 0.55:
        return "right"
    if width > page_width * 0.65:
        return "justify"
    return "left"


def normalized_inline_text(text: str) -> str:
    return re.sub(r"\s+", "", text)


def is_applicability_text(text: str) -> bool:
    return bool(re.fullmatch(r"[√□]适用[√□]不适用", normalized_inline_text(text)))


def is_numbered_section_heading(text: str) -> bool:
    return bool(re.match(r"^\d+、\s*\S", clean_text(text)))


TOC_LEADER_CHARS = ".．。·•…‥・\ufffd"
TOC_LEADER_PATTERN = rf"(?:[{re.escape(TOC_LEADER_CHARS)}]\s*){{3,}}"


def toc_title_key(text: str) -> str:
    return re.sub(r"[\s　·•・._—\-]+", "", clean_text(text))


def toc_entry_parts(block: dict[str, Any]) -> dict[str, Any] | None:
    text = clean_text(block.get("text"))
    match = re.match(
        rf"^(?P<label>.+?)(?P<leader>{TOC_LEADER_PATTERN})(?P<page>\d{{1,4}})\s*$",
        text,
    )
    has_leader = match is not None
    if match:
        label = clean_text(match.group("label"))
        page_label = match.group("page")
    else:
        runs = sorted(
            block.get("runs") or [],
            key=lambda run: float((run.get("bbox") or [0, 0, 0, 0])[0]),
        )
        if len(runs) < 2:
            return None
        page_label = clean_text(runs[-1].get("text"))
        if not page_label.isdigit() or len(page_label) > 4:
            return None
        previous_box = runs[-2].get("bbox") or [0, 0, 0, 0]
        page_box = runs[-1].get("bbox") or [0, 0, 0, 0]
        font_size = float(block.get("style", {}).get("fontSize") or 10.5)
        if float(page_box[0]) - float(previous_box[2]) < max(12.0, font_size * 1.5):
            return None
        label = clean_text(text[: -len(page_label)])
        label = re.sub(rf"(?:[{re.escape(TOC_LEADER_CHARS)}]\s*)+$", "", label).strip()

    if not label or len(label) > 160 or label[-1:] in "。！？；.!?;":
        return None

    runs = sorted(
        block.get("runs") or [],
        key=lambda run: float((run.get("bbox") or [0, 0, 0, 0])[0]),
    )
    numeric_runs = [run for run in runs if clean_text(run.get("text")).isdigit()]
    page_right = (
        float((numeric_runs[-1].get("bbox") or [0, 0, 0, 0])[2])
        if numeric_runs
        else bbox_value(block, 2)
    )
    return {
        "label": label,
        "pageLabel": page_label,
        "hasLeader": has_leader,
        "hasGeometricGap": not has_leader,
        "pageRight": page_right,
    }


def toc_entry_level(label: str) -> int:
    text = clean_text(label)
    if re.match(r"^[一二三四五六七八九十百]+、", text):
        return 1
    if re.match(r"^[（(][一二三四五六七八九十百]+[）)]", text):
        return 2
    if re.match(r"^\d+[、.]", text):
        return 2
    return 1


def toc_title_source_ids(
    page_blocks: list[dict[str, Any]],
    first_entry: dict[str, Any],
) -> list[str]:
    entry_top = bbox_value(first_entry, 1)
    nearby = [
        block
        for block in page_blocks
        if 0 <= entry_top - bbox_value(block, 3) <= 120
    ]
    direct = [
        block for block in nearby
        if toc_title_key(block.get("text", "")) == "目录"
    ]
    if direct:
        return [str(direct[-1]["source"].get("elementId"))]

    glyphs = [
        block for block in nearby
        if toc_title_key(block.get("text", "")) in {"目", "录"}
    ]
    for first in glyphs:
        for second in glyphs:
            if first is second:
                continue
            if {toc_title_key(first.get("text", "")), toc_title_key(second.get("text", ""))} != {"目", "录"}:
                continue
            first_size = float(first.get("style", {}).get("fontSize") or 0)
            second_size = float(second.get("style", {}).get("fontSize") or 0)
            if abs(first_size - second_size) > 1.5:
                continue
            combined_width = max(bbox_value(first, 2), bbox_value(second, 2)) - min(
                bbox_value(first, 0), bbox_value(second, 0)
            )
            combined_height = max(bbox_value(first, 3), bbox_value(second, 3)) - min(
                bbox_value(first, 1), bbox_value(second, 1)
            )
            if max(combined_width, combined_height) > max(first_size, second_size, 10.5) * 6:
                continue
            return [
                str(first["source"].get("elementId")),
                str(second["source"].get("elementId")),
            ]
    return []


def accept_toc_group(
    group: list[tuple[dict[str, Any], dict[str, Any]]],
    has_title: bool,
) -> bool:
    if len(group) < (3 if has_title else 5):
        return False
    leader_ratio = sum(1 for _, entry in group if entry["hasLeader"]) / len(group)
    right_positions = [float(entry["pageRight"]) for _, entry in group]
    right_spread = max(right_positions) - min(right_positions)
    page_numbers = [int(entry["pageLabel"]) for _, entry in group]
    monotonic_ratio = (
        sum(1 for left, right in zip(page_numbers, page_numbers[1:]) if right >= left)
        / max(1, len(page_numbers) - 1)
    )
    minimum_leader_ratio = 0.5 if has_title else 0.7
    leader_route = (
        leader_ratio >= minimum_leader_ratio
        and right_spread <= 14.0
        and monotonic_ratio >= 0.6
    )
    geometric_route = (
        len(group) >= (4 if has_title else 7)
        and right_spread <= (8.0 if has_title else 6.0)
        and monotonic_ratio >= (0.75 if has_title else 0.8)
        and len(set(page_numbers)) >= max(2, len(page_numbers) // 2)
    )
    return leader_route or geometric_route


def assign_toc_regions(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_page: dict[int, list[dict[str, Any]]] = {}
    for block in blocks:
        page = int(block.get("source", {}).get("page") or 0)
        by_page.setdefault(page, []).append(block)

    region_index = 0
    for page, page_blocks in by_page.items():
        group: list[tuple[dict[str, Any], dict[str, Any]]] = []

        def finalize() -> None:
            nonlocal region_index, group
            if not group:
                return
            title_ids = toc_title_source_ids(page_blocks, group[0][0])
            if not accept_toc_group(group, bool(title_ids)):
                group = []
                return
            region_index += 1
            group_id = f"toc-{page}-{region_index}"
            confidence = min(
                1.0,
                0.45
                + len(group) * 0.05
                + sum(1 for _, entry in group if entry["hasLeader"]) / len(group) * 0.25
                + (0.10 if title_ids else 0.0),
            )
            for block, entry in group:
                block["role"] = "tocEntry"
                block["claimedBy"] = "toc"
                block["semanticGroup"] = group_id
                block["groupRole"] = "tocEntry"
                block["toc"] = {
                    "label": entry["label"],
                    "pageLabel": entry["pageLabel"],
                    "level": toc_entry_level(entry["label"]),
                    "confidence": round(confidence, 3),
                }
            for title_block in page_blocks:
                if str(title_block.get("source", {}).get("elementId")) in title_ids:
                    title_block["claimedBy"] = "toc"
                    title_block["semanticGroup"] = group_id
                    title_block["groupRole"] = "tocTitle"
            group = []

        previous_block: dict[str, Any] | None = None
        for block in page_blocks:
            entry = toc_entry_parts(block)
            if entry is None:
                finalize()
                previous_block = None
                continue
            if previous_block is not None:
                gap = bbox_value(block, 1) - bbox_value(previous_block, 3)
                font_size = max(
                    float(previous_block.get("style", {}).get("fontSize") or 10.5),
                    float(block.get("style", {}).get("fontSize") or 10.5),
                )
                if gap < -1.0 or gap > font_size * 2.5:
                    finalize()
            group.append((block, entry))
            previous_block = block
        finalize()
    return blocks


def classify_text_block(element: dict[str, Any], page: dict[str, Any]) -> str:
    text = clean_text(element.get("text"))
    bbox = element.get("bbox") or [0, 0, 0, 0]
    words = element.get("words") or []
    font_size = median_font_size(words)
    fontname = str(dominant_word_value(words, "fontname", "")).lower()
    color = normalize_rgb_color(dominant_word_value(words, "nonStrokingColor"))
    is_red = bool(color and color[0] > 0.75 and color[1] < 0.25 and color[2] < 0.25)
    align = text_alignment(element, float(page.get("width") or 0))
    page_height = float(page.get("height") or 0)

    if float(bbox[1]) < 65 and font_size <= 10:
        return "runningHeader"
    if re.fullmatch(r"\d+", text) and page_height and float(bbox[1]) > page_height * 0.88:
        return "pageNumber"
    if "公司代码" in text and "公司简称" in text:
        return "metadata"
    if is_applicability_text(text):
        return "applicability"
    if re.match(r"^第[一二三四五六七八九十\d]+节", text):
        return "heading"
    if font_size >= 14 or "simhei" in fontname or "hei" in fontname or is_red:
        return "title" if align == "center" else "heading"
    if re.match(r"^[一二三四五六七八九十]+、", text):
        return "heading"
    if re.match(r"^[（(][一二三四五六七八九十]+[）)]", text):
        return "subheading"
    if is_numbered_section_heading(text):
        return "subheading"
    if re.match(r"^\d+\.\d", text):
        return "paragraph"
    if re.match(r"^\d+[、.]", text):
        return "paragraph"
    return "paragraph"


def text_runs(element: dict[str, Any]) -> list[dict[str, Any]]:
    runs = []
    for word in element.get("words") or []:
        runs.append({
            "text": clean_text(word.get("text")),
            "bbox": [word.get("x0"), word.get("top"), word.get("x1"), word.get("bottom")],
            "font": word.get("fontname"),
            "size": word.get("size"),
            "color": word.get("nonStrokingColor"),
        })
    return runs


def element_to_line(page: dict[str, Any], element: dict[str, Any]) -> dict[str, Any]:
    bbox = element.get("bbox") or [0, 0, 0, 0]
    words = element.get("words") or []
    return {
        "text": clean_text(element.get("text")),
        "bbox": bbox,
        "width": float(bbox[2]) - float(bbox[0]),
        "align": text_alignment(element, float(page.get("width") or 0)),
        "runs": text_runs(element),
        "style": {
            "font": dominant_word_value(words, "fontname"),
            "fontSize": median_font_size(words),
            "color": list(dominant_word_value(words, "nonStrokingColor", [0, 0, 0])),
        },
    }


def element_to_semantic_block(page: dict[str, Any], element: dict[str, Any], index: int) -> dict[str, Any]:
    words = element.get("words") or []
    return {
        "type": "text",
        "id": f"text-{page.get('pageNumber')}-{index}",
        "role": classify_text_block(element, page),
        "text": clean_text(element.get("text")),
        "source": {
            "page": page.get("pageNumber"),
            "pageWidth": page.get("width"),
            "elementId": element.get("id"),
            "bbox": element.get("bbox"),
        },
        "style": {
            "font": dominant_word_value(words, "fontname"),
            "fontSize": median_font_size(words),
            "color": list(dominant_word_value(words, "nonStrokingColor", [0, 0, 0])),
            "align": text_alignment(element, float(page.get("width") or 0)),
        },
        "runs": text_runs(element),
        "lines": [element_to_line(page, element)],
    }


def bbox_value(block: dict[str, Any], index: int) -> float:
    bbox = block.get("source", {}).get("bbox") or [0, 0, 0, 0]
    return float(bbox[index])


def page_text_edges(blocks: list[dict[str, Any]]) -> dict[int, dict[str, float]]:
    edges = {}
    page_numbers = sorted({int(block["source"]["page"]) for block in blocks if block.get("source", {}).get("page")})
    for page_number in page_numbers:
        page_blocks = [
            block
            for block in blocks
            if block.get("role") == "paragraph" and int(block["source"]["page"]) == page_number
        ]
        if not page_blocks:
            continue
        left = min(bbox_value(block, 0) for block in page_blocks)
        right = max(bbox_value(block, 2) for block in page_blocks)
        edges[page_number] = {"left": left, "right": right}
    return edges


def line_bbox_value(line: dict[str, Any], index: int) -> float:
    bbox = line.get("bbox") or [0, 0, 0, 0]
    return float(bbox[index])


def infer_visual_line_align(
    block: dict[str, Any],
    line: dict[str, Any],
    page_edges: dict[str, float] | None,
    is_last_line: bool,
) -> str:
    role = block.get("role")
    if role in {"title", "heading", "runningHeader"}:
        return str(line.get("align") or block.get("style", {}).get("align") or "center")
    if not page_edges or role != "paragraph":
        return str(line.get("align") or block.get("style", {}).get("align") or "left")

    left = line_bbox_value(line, 0)
    right = line_bbox_value(line, 2)
    width = max(1.0, right - left)
    page_width = float(block.get("source", {}).get("pageWidth") or 0)
    line_center = (left + right) / 2
    page_center = page_width / 2 if page_width else (page_edges["left"] + page_edges["right"]) / 2

    left_close = abs(left - page_edges["left"]) <= 6.0
    right_close = page_edges["right"] - right <= 8.0
    first_line_indent = 6.0 < left - page_edges["left"] <= 32.0
    centered = abs(line_center - page_center) <= max(4.0, page_width * 0.035 if page_width else 8.0)

    if left_close and right_close and not is_last_line:
        return "justify"
    if first_line_indent and right_close:
        return "justify" if not is_last_line else "left"
    if centered and width < (page_edges["right"] - page_edges["left"]) * 0.75:
        return "center"
    if right_close and not left_close:
        return "right"
    return "left"


def infer_block_align(block: dict[str, Any], page_edges: dict[str, float] | None) -> str:
    bbox = block.get("source", {}).get("bbox") or [0, 0, 0, 0]
    if not page_edges:
        return str(block.get("style", {}).get("align") or "left")

    text_area_width = max(1.0, page_edges["right"] - page_edges["left"])
    left_gap = float(bbox[0]) - page_edges["left"]
    right_gap = page_edges["right"] - float(bbox[2])
    block_width = max(1.0, float(bbox[2]) - float(bbox[0]))
    symmetric_tolerance = max(4.0, text_area_width * 0.035)

    if abs(left_gap - right_gap) <= symmetric_tolerance and block_width < text_area_width * 0.88:
        return "center"
    if left_gap > text_area_width * 0.55:
        return "right"
    if block.get("role") == "paragraph" and block_width > text_area_width * 0.9:
        return "justify"
    return "left"


def apply_visual_alignments(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    edges = page_text_edges(blocks)
    for block in blocks:
        page_number = int(block["source"]["page"]) if block.get("source", {}).get("page") else 0
        page_edges = edges.get(page_number)
        block["style"]["align"] = infer_block_align(block, page_edges)
        lines = block.get("lines") or []
        for index, line in enumerate(lines):
            line["align"] = infer_visual_line_align(block, line, page_edges, index == len(lines) - 1)
    return blocks


def normal_line_gap(previous: dict[str, Any], current: dict[str, Any]) -> bool:
    gap = bbox_value(current, 1) - bbox_value(previous, 3)
    font_size = max(float(previous["style"].get("fontSize") or 10.5), float(current["style"].get("fontSize") or 10.5))
    return -1.0 <= gap <= font_size * 1.25


def ends_with_sentence_punctuation(text: str) -> bool:
    return bool(clean_text(text)) and clean_text(text)[-1] in "。！？；：.!?;:"


def starts_with_paragraph_marker(text: str) -> bool:
    stripped = clean_text(text)
    return bool(
        re.match(r"^[一二三四五六七八九十]+是", stripped)
        or re.match(r"^首先", stripped)
        or re.match(r"^其次", stripped)
        or re.match(r"^再次", stripped)
        or re.match(r"^最后", stripped)
        or re.match(r"^[（(][一二三四五六七八九十\d]+[）)]", stripped)
        or re.match(r"^\d+、", stripped)
        or re.match(r"^\d+\.(?!\d)", stripped)
    )


def first_line_indent(block: dict[str, Any], page_edges: dict[str, float]) -> bool:
    text_left = bbox_value(block, 0)
    font_size = float(block.get("style", {}).get("fontSize") or 10.5)
    indent = text_left - page_edges["left"]
    return font_size * 1.2 <= indent <= font_size * 3.2


def should_merge_paragraphs(previous: dict[str, Any], current: dict[str, Any], edges: dict[int, dict[str, float]]) -> bool:
    if previous.get("role") != "paragraph" or current.get("role") != "paragraph":
        return False
    if is_numbered_section_heading(previous.get("text", "")) or is_applicability_text(current.get("text", "")):
        return False
    if previous["source"].get("page") != current["source"].get("page"):
        return False
    page_number = int(current["source"]["page"])
    page_edges = edges.get(page_number)
    if not page_edges:
        return False
    if abs(float(previous["style"].get("fontSize") or 0) - float(current["style"].get("fontSize") or 0)) > 1.0:
        return False
    if not normal_line_gap(previous, current):
        return False

    text_left = bbox_value(current, 0)
    previous_right = bbox_value(previous, 2)
    left_ok = abs(text_left - page_edges["left"]) <= 6.0
    right_ok = page_edges["right"] - previous_right <= 8.0
    current_is_indented = first_line_indent(current, page_edges)
    if current_is_indented or starts_with_paragraph_marker(current.get("text", "")):
        return False

    previous_continues = not ends_with_sentence_punctuation(previous.get("text", ""))
    return left_ok and (right_ok or previous_continues)


def merge_paragraph_blocks(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    edges = page_text_edges(blocks)
    merged: list[dict[str, Any]] = []
    for block in blocks:
        if merged and should_merge_paragraphs(merged[-1], block, edges):
            previous = merged[-1]
            previous["text"] = previous["text"] + block["text"]
            previous["runs"].extend(block.get("runs", []))
            previous.setdefault("lines", []).extend(block.get("lines", []))
            previous["source"].setdefault("elementIds", [previous["source"].get("elementId")])
            previous["source"]["elementIds"].append(block["source"].get("elementId"))
            previous_bbox = previous["source"].get("bbox") or [0, 0, 0, 0]
            current_bbox = block["source"].get("bbox") or [0, 0, 0, 0]
            previous["source"]["bbox"] = [
                min(float(previous_bbox[0]), float(current_bbox[0])),
                min(float(previous_bbox[1]), float(current_bbox[1])),
                max(float(previous_bbox[2]), float(current_bbox[2])),
                max(float(previous_bbox[3]), float(current_bbox[3])),
            ]
        else:
            merged.append(block)
    return merged


def assign_semantic_groups(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    group_index = 0
    for index, block in enumerate(blocks[:-1]):
        next_block = blocks[index + 1]
        if not is_numbered_section_heading(block.get("text", "")):
            continue
        if not is_applicability_text(next_block.get("text", "")):
            continue
        if block["source"].get("page") != next_block["source"].get("page"):
            continue
        vertical_gap = bbox_value(next_block, 1) - bbox_value(block, 3)
        font_size = max(float(block["style"].get("fontSize") or 10.5), float(next_block["style"].get("fontSize") or 10.5))
        same_left = abs(bbox_value(block, 0) - bbox_value(next_block, 0)) <= 6.0
        if vertical_gap < -1.0 or vertical_gap > font_size * 1.5 or not same_left:
            continue
        group_index += 1
        group_id = f"section-status-{block['source'].get('page')}-{group_index}"
        block["semanticGroup"] = group_id
        block["groupRole"] = "sectionTitle"
        next_block["semanticGroup"] = group_id
        next_block["groupRole"] = "applicability"
    return blocks


def build_text_blocks(wild: dict[str, Any], include_page_numbers: bool = False) -> list[dict[str, Any]]:
    blocks = []
    for page in wild.get("pages", []):
        page_text_index = 0
        for element in page.get("elements", []):
            if element.get("type") != "textBlock":
                continue
            if not clean_text(element.get("text")):
                continue
            page_text_index += 1
            block = element_to_semantic_block(page, element, page_text_index)
            if block.get("role") == "pageNumber" and not include_page_numbers:
                continue
            blocks.append(block)
    routed_blocks = assign_toc_regions(blocks)
    return apply_visual_alignments(assign_semantic_groups(merge_paragraph_blocks(routed_blocks)))


def collect_toc_regions(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    regions: dict[str, dict[str, Any]] = {}
    for block in blocks:
        group_id = block.get("semanticGroup")
        if not group_id or not str(group_id).startswith("toc-"):
            continue
        region = regions.setdefault(
            str(group_id),
            {
                "id": str(group_id),
                "page": int(block.get("source", {}).get("page") or 0),
                "titleSourceElementIds": [],
                "entries": [],
            },
        )
        source_id = block.get("source", {}).get("elementId")
        if block.get("groupRole") == "tocTitle":
            if source_id:
                region["titleSourceElementIds"].append(str(source_id))
            continue
        if block.get("groupRole") != "tocEntry":
            continue
        toc = block.get("toc") or {}
        region["entries"].append({
            "sourceElementId": str(source_id or ""),
            "label": clean_text(toc.get("label")),
            "pageLabel": clean_text(toc.get("pageLabel")),
            "level": max(1, int(toc.get("level") or 1)),
            "confidence": float(toc.get("confidence") or 0),
        })
    return list(regions.values())


def markdown_for_block(block: dict[str, Any]) -> str:
    role = block["role"]
    text = block["text"]
    if role == "tocEntry":
        toc = block.get("toc") or {}
        level = max(1, int(toc.get("level") or 1))
        indent = "  " * (level - 1)
        return (
            f"{indent}{clean_text(toc.get('label') or text)}"
            f" …… {clean_text(toc.get('pageLabel'))}"
        )
    if role == "runningHeader":
        return f"<!-- header: {text} -->"
    if role == "title":
        return f"# {text}"
    if role == "heading":
        return f"## {text}"
    if role == "subheading":
        return f"### {text}"
    if role == "applicability":
        return text
    return text


def write_markdown(blocks: list[dict[str, Any]], output_path: Path, source_path: Path) -> None:
    parts = [f"<!-- Text extracted from {source_path.name} -->", ""]
    for block in blocks:
        parts.extend([
            f"<!-- page {block['source'].get('page')}, element {block['source'].get('elementId')}, role {block['role']} -->",
            markdown_for_block(block),
            "",
        ])
    output_path.write_text("\n".join(parts), encoding="utf-8")


def block_visual_width(block: dict[str, Any]) -> float:
    bbox = block.get("source", {}).get("bbox") or [0, 0, 0, 0]
    return max(1.0, float(bbox[2]) - float(bbox[0]))


def should_position_line_runs(line: dict[str, Any]) -> bool:
    runs = sorted(line.get("runs") or [], key=lambda run: float((run.get("bbox") or [0, 0, 0, 0])[0]))
    if len(runs) < 2:
        return False
    max_gap = 0.0
    previous_right = float((runs[0].get("bbox") or [0, 0, 0, 0])[2])
    for run in runs[1:]:
        run_box = run.get("bbox") or [0, 0, 0, 0]
        max_gap = max(max_gap, float(run_box[0]) - previous_right)
        previous_right = max(previous_right, float(run_box[2]))
    font_size = float((line.get("style") or {}).get("fontSize") or 12.0)
    return max_gap > max(8.0, font_size * 1.2)


def render_positioned_line_runs(line: dict[str, Any], line_bbox: list[Any]) -> str:
    line_left = float(line_bbox[0])
    line_top = float(line_bbox[1])
    rendered = []
    for run in sorted(line.get("runs") or [], key=lambda item: float((item.get("bbox") or [0, 0, 0, 0])[0])):
        run_box = run.get("bbox") or line_bbox
        left = float(run_box[0]) - line_left
        top = max(0.0, float(run_box[1]) - line_top)
        rendered.append(
            f'<span class="text-run" style="left:{left:.2f}pt;top:{top:.2f}pt;">'
            f'{html.escape(clean_text(run.get("text")))}</span>'
        )
    return "".join(rendered)


def render_visual_lines(block: dict[str, Any]) -> str:
    lines = block.get("lines") or []
    if not lines:
        return html.escape(block["text"])

    block_bbox = block.get("source", {}).get("bbox") or [0, 0, 0, 0]
    block_left = float(block_bbox[0])
    rendered = []
    previous_bottom: float | None = None
    for line in lines:
        line_bbox = line.get("bbox") or block_bbox
        margin_left = max(0.0, float(line_bbox[0]) - block_left)
        margin_top = 0.0 if previous_bottom is None else max(0.0, float(line_bbox[1]) - previous_bottom)
        line_height = max(1.0, float(line_bbox[3]) - float(line_bbox[1]))
        line_width = max(1.0, float(line_bbox[2]) - float(line_bbox[0]))
        align = html.escape(str(line.get("align") or block.get("style", {}).get("align") or "left"))
        justify_style = "text-align-last:justify;" if align == "justify" else ""
        style = (
            f"margin-left:{margin_left:.2f}pt;"
            f"margin-top:{margin_top:.2f}pt;"
            f"width:{line_width:.2f}pt;"
            f"height:{line_height:.2f}pt;"
            f"line-height:{line_height:.2f}pt;"
            f"text-align:{align};"
            f"{justify_style}"
        )
        if should_position_line_runs(line):
            rendered.append(
                f'<span class="text-line positioned" style="{style}position:relative;">'
                f"{render_positioned_line_runs(line, line_bbox)}</span>"
            )
            previous_bottom = float(line_bbox[3])
            continue
        rendered.append(
            f'<span class="text-line" style="{style}">{html.escape(clean_text(line.get("text")))}</span>'
        )
        previous_bottom = float(line_bbox[3])
    return "".join(rendered)


def render_toc_entry(block: dict[str, Any]) -> str:
    toc = block.get("toc") or {}
    label = clean_text(toc.get("label") or block.get("text"))
    page_label = clean_text(toc.get("pageLabel"))
    level = max(1, int(toc.get("level") or 1))
    return (
        f'<span class="toc-entry-line" data-level="{level}">'
        f'<span class="toc-label">{html.escape(label)}</span>'
        '<span class="toc-leader" aria-hidden="true"></span>'
        f'<span class="toc-page">{html.escape(page_label)}</span>'
        "</span>"
    )


def block_box_style(block: dict[str, Any], width: float) -> str:
    align = str(block.get("style", {}).get("align") or "left")
    if align == "center":
        return f"width:{width:.2f}pt;margin-left:auto;margin-right:auto;"
    if align == "right":
        return f"width:{width:.2f}pt;margin-left:auto;margin-right:0;"
    return f"width:{width:.2f}pt;"


def write_html_document(blocks: list[dict[str, Any]], output_path: Path, source_path: Path) -> None:
    cards = []
    for block in blocks:
        style = block["style"]
        role = block["role"]
        tag = "h1" if role == "title" else "h2" if role == "heading" else "h3" if role == "subheading" else "p"
        if role == "runningHeader":
            tag = "p"
        width = block_visual_width(block)
        cards.append(
            "\n".join([
                f'<section class="text-card role-{html.escape(role)}">',
                (
                    f'  <div class="source">page {html.escape(str(block["source"].get("page")))}, '
                    f'element <code>{html.escape(str(block["source"].get("elementId")))}</code>, '
                    f'role <code>{html.escape(role)}</code></div>'
                ),
                (
                    f'  <{tag} style="text-align:{html.escape(str(style["align"]))};'
                    f'font-size:{float(style["fontSize"]):.2f}pt;color:{html_color(style["color"])};'
                    f'{block_box_style(block, width)}">'
                    f'{render_toc_entry(block) if role == "tocEntry" else render_visual_lines(block)}</{tag}>'
                ),
                "</section>",
            ])
        )

    doc = f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(source_path.name)} text</title>
  <style>
    body {{
      margin: 0;
      color: #111;
      background: #f3f4f6;
      font-family: 'Songti SC', STSong, SimSun, serif;
    }}
    main {{
      max-width: 960px;
      margin: 0 auto;
      padding: 28px;
    }}
    .text-card {{
      margin: 0 0 14px;
      padding: 14px 18px;
      background: white;
      border: 1px solid #ddd;
      border-radius: 8px;
    }}
    .source {{
      margin-bottom: 8px;
      color: #777;
      font-size: 12px;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    }}
    h1, h2, h3, p {{
      margin: 0;
      line-height: 1;
      white-space: normal;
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
    .role-runningHeader {{
      opacity: 0.65;
    }}
  </style>
</head>
<body>
  <main>
    <h1>Text extracted from {html.escape(source_path.name)}</h1>
    {''.join(cards)}
  </main>
</body>
</html>
"""
    output_path.write_text(doc, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract semantic text blocks from wild geometry JSON.")
    parser.add_argument("wild_json", type=Path)
    parser.add_argument("--md", type=Path, default=None)
    parser.add_argument("--json", type=Path, default=None)
    parser.add_argument("--html", type=Path, default=None)
    args = parser.parse_args()

    input_path = args.wild_json.resolve()
    wild = json.loads(input_path.read_text(encoding="utf-8"))
    blocks = build_text_blocks(wild)

    md_path = args.md.resolve() if args.md else input_path.with_name(f"{input_path.stem}.text.md")
    json_path = args.json.resolve() if args.json else input_path.with_name(f"{input_path.stem}.text.semantic.json")
    html_path = args.html.resolve() if args.html else input_path.with_name(f"{input_path.stem}.text.html")

    semantic = {
        "schema": "pdf-html-bijection.semantic-text.v1",
        "source": str(input_path),
        "textBlockCount": len(blocks),
        "blocks": blocks,
        "tocRegions": collect_toc_regions(blocks),
    }
    json_path.write_text(json.dumps(semantic, ensure_ascii=False, indent=2), encoding="utf-8")
    write_markdown(blocks, md_path, input_path)
    write_html_document(blocks, html_path, input_path)

    print(f"Wrote {json_path}")
    print(f"Wrote {md_path}")
    print(f"Wrote {html_path}")
    print(f"Extracted {len(blocks)} text blocks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
