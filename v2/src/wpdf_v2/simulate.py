"""Fit the two towers until reading coordinates stabilize."""
from __future__ import annotations

from typing import Any

from .geometry import attach_layout
from .programs import PROGRAMS, heading_truncated, looks_like_heading, project_reading
from .towers import TowerState, init_reading_work, snapshot_conflicts


def measure_conflicts(state: TowerState) -> list[dict[str, Any]]:
    conflicts: list[dict[str, Any]] = []
    body_ids = set()
    for atom in state.atoms:
        reading = atom.reading
        role = reading.get("role")
        flow = reading.get("flow")
        if flow == "body":
            if atom.id in body_ids:
                conflicts.append({"id": atom.id, "kind": "duplicate-consume"})
            body_ids.add(atom.id)

        if role in {"heading", "subheading"} and not looks_like_heading(atom):
            previous = next((item for item in state.atoms if item.id == atom.work.get("continued_from")), None)
            if previous is None or not heading_truncated(previous):
                conflicts.append({"id": atom.id, "kind": "heading-without-layout", "text": atom.text})

        if role == "body" and looks_like_heading(atom) and flow == "body" and not atom.work.get("continued_from"):
            conflicts.append({"id": atom.id, "kind": "heading-left-as-body", "text": atom.text})

        if flow == "body" and role in {"running_header", "page_number"}:
            conflicts.append({"id": atom.id, "kind": "margin-in-body", "text": atom.text})

        if (
            role in {"heading", "subheading"}
            and float(atom.work.get("wrap_score") or 0) >= 2.0
            and not looks_like_heading(atom)
        ):
            previous = next((item for item in state.atoms if item.id == atom.work.get("continued_from")), None)
            if previous is None or not heading_truncated(previous):
                conflicts.append({"id": atom.id, "kind": "wrapped-line-as-heading", "text": atom.text})

        record_page = atom.record["page"]
        if reading.get("page") != record_page:
            conflicts.append({"id": atom.id, "kind": "page-mismatch"})

    body_atoms = [atom for atom in state.atoms if atom.reading.get("flow") == "body"]
    ordered = sorted(body_atoms, key=lambda atom: atom.reading.get("reading_index") or 0)
    for previous, current in zip(ordered, ordered[1:]):
        if current.record["page"] < previous.record["page"]:
            conflicts.append({"id": current.id, "kind": "reading-page-inversion"})
        elif (
            current.record["page"] == previous.record["page"]
            and current.record["top"] + 1 < previous.record["top"]
        ):
            conflicts.append({"id": current.id, "kind": "reading-y-inversion"})
    return conflicts


def fit_towers(state: TowerState, rounds: int = 2) -> TowerState:
    init_reading_work(state)
    attach_layout(state)
    previous_count = None
    for round_index in range(1, rounds + 1):
        if round_index > 1:
            state.atoms = [atom for atom in state.atoms if not atom.record.get("generated")]
            for atom in state.atoms:
                atom.work["role_scores"] = {axis: 0.0 for axis in atom.work["role_scores"]}
                atom.work["flow_scores"] = {"body": 1.0, "margin": 0.0}
                atom.work["heading_level_scores"] = {1: 0.0, 2: 0.0, 3: 0.0}
                atom.work["wrap_score"] = 0.0
                atom.work["continued_from"] = None
                atom.work["consumed"] = False
                atom.work["reasons"] = []
                if atom.kind == "table":
                    atom.work["role_scores"]["body"] = 1.0
                else:
                    atom.work["role_scores"]["body"] = 0.2
            attach_layout(state)
        for _, program in PROGRAMS:
            program(state)
        project_reading(state)
        state.conflicts = measure_conflicts(state)
        state.rounds.append({
            "round": round_index,
            **snapshot_conflicts(state),
        })
        if previous_count is not None and len(state.conflicts) >= previous_count:
            break
        previous_count = len(state.conflicts)
    return state
