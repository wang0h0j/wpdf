"""Project the fitted reading tower into Markdown and tower JSON."""
from __future__ import annotations

import html
from typing import Any

from .towers import Atom, TowerState


def join_text(parts: list[str]) -> str:
    merged = ""
    for part in parts:
        piece = part.strip()
        if not piece:
            continue
        if merged and merged[-1].isascii() and piece[0].isascii():
            merged += " " + piece
        else:
            merged += piece
    return merged


def _same_header(left: list[dict[str, Any]], right: list[dict[str, Any]]) -> bool:
    left_text = [str(cell.get("text") or "").strip() for cell in left]
    right_text = [str(cell.get("text") or "").strip() for cell in right]
    return bool(left_text) and left_text == right_text


def render_table(atom: Atom) -> str:
    rows = atom.record.get("cells") or []
    if not rows:
        return atom.text
    lines = ["<table>"]
    for row_index, row in enumerate(rows):
        tag = "th" if row_index == 0 else "td"
        cells = []
        for cell in row:
            text = html.escape(str(cell.get("text") or "")).replace("\n", "<br>")
            attrs = []
            colspan = int(cell.get("colspan") or 1)
            rowspan = int(cell.get("rowspan") or 1)
            if colspan > 1:
                attrs.append(f' colspan="{colspan}"')
            if rowspan > 1:
                attrs.append(f' rowspan="{rowspan}"')
            cells.append(f"<{tag}{''.join(attrs)}>{text}</{tag}>")
        lines.append(f"  <tr>{''.join(cells)}</tr>")
    lines.append("</table>")
    return "\n".join(lines)


def decode_markdown(state: TowerState) -> str:
    body = [
        atom
        for atom in sorted(state.atoms, key=lambda item: item.reading.get("reading_index") or 0)
        if atom.reading.get("flow") == "body"
    ]
    lines = [
        f"<!-- wpdf v2 markdown from {state.source_pdf} -->",
        "",
    ]
    current_page = None
    index = 0
    while index < len(body):
        atom = body[index]
        page = atom.reading.get("page")
        if page != current_page:
            if current_page is not None:
                lines.append("")
            lines.append(f"<!-- page {page} -->")
            lines.append("")
            current_page = page

        role = atom.reading.get("role")
        if atom.kind == "table" or role == "table":
            block_id = atom.reading.get("block_id")
            merged = atom
            cursor = index + 1
            cells = [list(row) for row in (atom.record.get("cells") or [])]
            while cursor < len(body):
                nxt = body[cursor]
                if nxt.kind != "table" or nxt.reading.get("block_id") != block_id:
                    break
                next_cells = nxt.record.get("cells") or []
                if next_cells and cells and _same_header(cells[0], next_cells[0]):
                    next_cells = next_cells[1:]
                cells.extend(next_cells)
                cursor += 1
            merged.record["cells"] = cells
            lines.append(render_table(merged))
            lines.append("")
            index = cursor
            continue

        block_id = atom.reading.get("block_id")
        parts = [atom.text]
        cursor = index + 1
        while cursor < len(body):
            nxt = body[cursor]
            if nxt.reading.get("block_id") != block_id or nxt.kind != "text":
                break
            parts.append(nxt.text)
            cursor += 1
        text = join_text(parts)
        if role == "title":
            lines.append(f"# {text}")
        elif role == "heading":
            lines.append(f"## {text}")
        elif role == "subheading":
            level = int(atom.reading.get("heading_level") or 2)
            lines.append(f"{'#' * min(level + 1, 4)} {text}")
        else:
            lines.append(text)
        lines.append("")
        index = cursor
    return "\n".join(lines).rstrip() + "\n"


def tower_payload(state: TowerState) -> dict[str, Any]:
    return {
        "schema": "wpdf-v2.towers.v0",
        "sourcePdf": state.source_pdf,
        "pageCount": state.page_count,
        "atomCount": len(state.atoms),
        "workingAxes": [
            "role_scores",
            "flow_scores",
            "heading_level_scores",
            "wrap_score",
            "block_id",
            "column",
            "continued_from",
            "consumed",
            "reading_index",
        ],
        "recordedAxes": ["page", "flow", "role", "heading_level", "block_id", "reading_index"],
        "rounds": state.rounds,
        "conflictCount": len(state.conflicts),
        "conflicts": state.conflicts,
        "atoms": [
            {
                "id": atom.id,
                "kind": atom.kind,
                "text": atom.text,
                "record": {key: value for key, value in atom.record.items() if key != "words"},
                "work": {
                    "role_scores": atom.work.get("role_scores"),
                    "flow_scores": atom.work.get("flow_scores"),
                    "heading_level_scores": atom.work.get("heading_level_scores"),
                    "wrap_score": atom.work.get("wrap_score"),
                    "block_id": atom.work.get("block_id"),
                    "continued_from": atom.work.get("continued_from"),
                    "consumed": atom.work.get("consumed"),
                    "reasons": atom.work.get("reasons"),
                },
                "reading": atom.reading,
            }
            for atom in state.atoms
        ],
    }
