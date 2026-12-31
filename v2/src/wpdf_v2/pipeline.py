"""Run extract -> towers -> fit -> decode."""
from __future__ import annotations

import json
from pathlib import Path

from .decode import decode_markdown, tower_payload
from .extract import extract_record
from .simulate import fit_towers
from .towers import build_record_tower


def parse_pdf(pdf_path: str | Path, out_dir: str | Path, ocr: str = "off") -> dict[str, Path]:
    pdf_path = Path(pdf_path).resolve()
    out_dir = Path(out_dir).resolve()
    work_dir = out_dir / "_work"
    out_dir.mkdir(parents=True, exist_ok=True)

    extracted = extract_record(pdf_path, work_dir, ocr=ocr)
    state = build_record_tower(str(pdf_path), extracted["wild"], extracted["tables"])
    fit_towers(state)

    md_path = out_dir / f"{pdf_path.stem}.md"
    towers_path = out_dir / f"{pdf_path.stem}.towers.json"
    md_path.write_text(decode_markdown(state), encoding="utf-8")
    towers_path.write_text(json.dumps(tower_payload(state), ensure_ascii=False, indent=2), encoding="utf-8")
    return {"md": md_path, "towers": towers_path, "work": work_dir}
