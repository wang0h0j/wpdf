"""High-dimensional record and reading towers."""
from __future__ import annotations

from dataclasses import dataclass, field
from statistics import median
from typing import Any


ROLE_AXES = ("title", "heading", "subheading", "body", "running_header", "page_number")
FLOW_AXES = ("body", "margin")


def median_font_size(words: list[dict[str, Any]]) -> float:
    sizes = [float(word.get("size") or 0) for word in words if word.get("size")]
    if not sizes:
        return 10.5
    return float(median(sizes))


def empty_scores(axes: tuple[str, ...]) -> dict[str, float]:
    return {axis: 0.0 for axis in axes}


@dataclass
class Atom:
    id: str
    kind: str
    text: str
    record: dict[str, Any]
    work: dict[str, Any] = field(default_factory=dict)
    reading: dict[str, Any] = field(default_factory=dict)

    def add_score(self, axis: str, delta: float, reason: str) -> None:
        scores = self.work.setdefault("role_scores", empty_scores(ROLE_AXES))
        scores[axis] = float(scores.get(axis, 0.0)) + delta
        self.work.setdefault("reasons", []).append({"axis": axis, "delta": delta, "reason": reason})


@dataclass
class TowerState:
    source_pdf: str
    page_count: int
    atoms: list[Atom]
    page_sizes: dict[int, tuple[float, float]]
    conflicts: list[dict[str, Any]] = field(default_factory=list)
    rounds: list[dict[str, Any]] = field(default_factory=list)
    page_models: dict[int, dict[str, Any]] = field(default_factory=dict)

    def text_atoms(self) -> list[Atom]:
        return [atom for atom in self.atoms if atom.kind == "text"]

    def body_atoms(self) -> list[Atom]:
        return [atom for atom in self.atoms if atom.reading.get("flow") == "body"]


def build_record_tower(source_pdf: str, wild: dict[str, Any], tables: dict[str, Any]) -> TowerState:
    atoms: list[Atom] = []
    page_sizes: dict[int, tuple[float, float]] = {}
    extract_index = 0

    for page in wild.get("pages", []):
        page_number = int(page.get("pageNumber") or 0)
        width = float(page.get("width") or 0)
        height = float(page.get("height") or 0)
        page_sizes[page_number] = (width, height)
        for element in page.get("elements", []):
            element_type = element.get("type")
            if element_type not in {"textBlock", "tableBlock"}:
                continue
            bbox = [float(v) for v in (element.get("bbox") or [0, 0, 0, 0])]
            extract_index += 1
            table = tables.get(str(element.get("id"))) if element_type == "tableBlock" else None
            atoms.append(
                Atom(
                    id=str(element.get("id")),
                    kind="table" if element_type == "tableBlock" else "text",
                    text=str(element.get("text") or ""),
                    record={
                        "page": page_number,
                        "extract_index": extract_index,
                        "x0": bbox[0],
                        "top": bbox[1],
                        "x1": bbox[2],
                        "bottom": bbox[3],
                        "font_size": median_font_size(element.get("words") or []),
                        "page_width": width,
                        "page_height": height,
                        "words": element.get("words") or [],
                        "cells": (table or {}).get("cells") or [],
                        "semantic_table_id": (table or {}).get("semanticTableId"),
                        "continued_from": (table or {}).get("continuedFrom"),
                        "continued_to": (table or {}).get("continuedTo"),
                        "part_index": (table or {}).get("partIndex"),
                        "part_count": (table or {}).get("partCount"),
                    },
                )
            )

    return TowerState(
        source_pdf=source_pdf,
        page_count=int(wild.get("pageCount") or len(page_sizes)),
        atoms=atoms,
        page_sizes=page_sizes,
    )


def init_reading_work(state: TowerState) -> None:
    for atom in state.atoms:
        atom.work = {
            "role_scores": empty_scores(ROLE_AXES),
            "flow_scores": empty_scores(FLOW_AXES),
            "heading_level_scores": {1: 0.0, 2: 0.0, 3: 0.0},
            "wrap_score": 0.0,
            "block_id": None,
            "column": 0,
            "continued_from": None,
            "consumed": False,
            "reasons": [],
        }
        record = atom.record
        atom.work["flow_scores"]["body"] = 1.0
        if atom.kind == "table":
            atom.add_score("body", 1.0, "table-as-body-node")
        else:
            atom.add_score("body", 0.2, "default-body")
        atom.reading = {
            "page": record["page"],
            "flow": "body",
            "role": "body",
            "heading_level": None,
            "block_id": atom.id,
            "reading_index": record["extract_index"],
        }


def snapshot_conflicts(state: TowerState) -> dict[str, Any]:
    return {
        "conflict_count": len(state.conflicts),
        "conflicts": list(state.conflicts),
    }
