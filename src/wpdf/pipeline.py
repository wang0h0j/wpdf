#!/usr/bin/env python3
"""Run the wild PDF semantic pipeline with tidy public outputs.

Default output per PDF:
- <name>.ir.json
- <name>.html
- <name>.md
- _work/ process JSON and assets
"""
from __future__ import annotations

import json
import shutil
import unicodedata
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from tqdm import tqdm

from .facts.native import generate_pdf_map
from .render.paired import write_paired_debug
from .ir.adapter import adapt_structure_map
from .semantic.markdown import block_source_ids, build_aligned_table_candidates, collect_items, write_markdown
from .render.visual import write_html
from .semantic.tables import build_table_blocks, write_html_document as write_tables_debug_html, write_markdown as write_tables_debug_md
from .semantic.text import build_text_blocks, collect_toc_regions, write_html_document as write_text_debug_html, write_markdown as write_text_debug_md


PROGRESS_NAME_WIDTH = 32


def progress_name(text: str, width: int = PROGRESS_NAME_WIDTH) -> str:
    """Fit a filename to a fixed terminal display width."""
    def char_width(char: str) -> int:
        if unicodedata.combining(char):
            return 0
        return 2 if unicodedata.east_asian_width(char) in {"W", "F"} else 1

    display_width = sum(char_width(char) for char in text)
    if display_width <= width:
        return text + " " * (width - display_width)

    target_width = max(0, width - 1)
    result = []
    used_width = 0
    for char in text:
        next_width = char_width(char)
        if used_width + next_width > target_width:
            break
        result.append(char)
        used_width += next_width
    label = "".join(result) + "…"
    return label + " " * max(0, width - used_width - 1)


def clean_output_dir(output_dir: Path, stem: str) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    keep_names = {f"{stem}.ir.json", f"{stem}.html", f"{stem}.md", "_work"}
    for child in output_dir.iterdir():
        if child.name in keep_names:
            continue
        if child.is_dir():
            shutil.rmtree(child)
        else:
            child.unlink()


def write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def build_document_ir(
    pdf_path: Path,
    wild: dict[str, Any],
    text_doc: dict[str, Any],
    table_doc: dict[str, Any],
) -> dict[str, Any]:
    return {
        "schema": "pdf-html-bijection.document-ir.v1",
        "sourcePdf": str(pdf_path.resolve()),
        "pageCount": wild.get("pageCount"),
        "geometry": wild,
        "semantic": {
            "text": {
                "schema": text_doc.get("schema"),
                "textBlockCount": text_doc.get("textBlockCount"),
                "blocks": text_doc.get("blocks", []),
                "tocRegions": text_doc.get("tocRegions", []),
            },
            "tables": {
                "schema": table_doc.get("schema"),
                "tableCount": table_doc.get("tableCount"),
                "tables": table_doc.get("tables", []),
            },
        },
    }


def process_pdf(
    pdf_path: Path,
    output_dir: Path | None,
    debug: bool = False,
    table_format: str = "mixed",
    ocr: str = "auto",
    *,
    progress_position: int = 0,
    leave_progress: bool = True,
    show_progress: bool = True,
) -> dict[str, Path]:
    pdf_path = pdf_path.resolve()
    stem = pdf_path.stem
    output_dir = (output_dir or pdf_path.with_suffix("")).resolve()
    work_dir = output_dir / "_work"
    asset_dir = work_dir / "assets"

    clean_output_dir(output_dir, stem)
    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)

    raw_path = work_dir / f"{stem}.raw.json"
    wild_path = work_dir / f"{stem}.wild.json"
    text_json_path = work_dir / f"{stem}.text.json"
    table_json_path = work_dir / f"{stem}.tables.json"
    ir_path = output_dir / f"{stem}.ir.json"
    md_path = output_dir / f"{stem}.md"
    html_path = output_dir / f"{stem}.html"
    paired_path = work_dir / f"{stem}.paired.html"

    generate_pdf_map(
        str(pdf_path),
        str(raw_path),
        str(asset_dir),
        ocr=ocr,
        progress_position=progress_position,
        leave_progress=leave_progress,
        show_progress=show_progress,
    )
    raw = json.loads(raw_path.read_text(encoding="utf-8"))
    wild = adapt_structure_map(raw)
    write_json(wild_path, wild)

    text_blocks = build_text_blocks(wild)
    text_doc = {
        "schema": "pdf-html-bijection.semantic-text.v1",
        "source": str(wild_path),
        "textBlockCount": len(text_blocks),
        "blocks": text_blocks,
        "tocRegions": collect_toc_regions(text_blocks),
    }
    write_json(text_json_path, text_doc)

    table_blocks = build_table_blocks(wild)
    table_doc = {
        "schema": "pdf-html-bijection.semantic-tables.v1",
        "source": str(wild_path),
        "tableCount": len(table_blocks),
        "tables": table_blocks,
    }
    write_json(table_json_path, table_doc)

    toc_source_ids = {
        source_id
        for block in text_doc.get("blocks", [])
        if block.get("claimedBy") == "toc"
        for source_id in block_source_ids(block)
    }
    aligned_tables = build_aligned_table_candidates(wild, toc_source_ids)
    write_markdown(
        collect_items(text_doc, table_doc, aligned_tables, table_format),
        md_path,
        wild_path.name,
    )
    write_html(wild, html_path, work_dir, 1.0, 1.05, 0.4, 1.3)
    document_ir = build_document_ir(pdf_path, wild, text_doc, table_doc)
    write_json(ir_path, document_ir)

    if debug:
        write_text_debug_md(text_blocks, work_dir / f"{stem}.text.md", wild_path)
        write_text_debug_html(text_blocks, work_dir / f"{stem}.text.html", wild_path)
        write_tables_debug_md(table_blocks, work_dir / f"{stem}.tables.md", wild_path)
        write_tables_debug_html(table_blocks, work_dir / f"{stem}.tables.html", wild_path)
        write_paired_debug(
            document_ir,
            paired_path,
            base_dir=work_dir,
            table_format=table_format,
        )

    return {
        "ir": ir_path,
        "html": html_path,
        "md": md_path,
        "work": work_dir,
    }


def process_directory(
    input_dir: Path,
    output_dir: Path,
    debug: bool = False,
    table_format: str = "mixed",
    workers: int = 6,
    ocr: str = "auto",
) -> tuple[int, list[tuple[Path, str]]]:
    input_dir = input_dir.resolve()
    output_dir = output_dir.resolve()
    pdf_paths = sorted(
        path
        for path in input_dir.rglob("*")
        if path.is_file() and path.suffix.lower() == ".pdf"
    )
    if not pdf_paths:
        raise ValueError(f"目录中未找到 PDF 文件：{input_dir}")
    if workers < 1:
        raise ValueError("workers 必须至少为 1")

    failures: list[tuple[Path, str]] = []
    worker_count = min(workers, len(pdf_paths))
    progress = tqdm(
        total=len(pdf_paths),
        desc="全部 PDF",
        unit="个",
        position=0,
        dynamic_ncols=True,
    )
    with ProcessPoolExecutor(max_workers=worker_count) as executor:
        future_paths = {}
        for pdf_path in pdf_paths:
            relative_path = pdf_path.relative_to(input_dir)
            target_dir = output_dir / relative_path.parent / pdf_path.stem
            future = executor.submit(
                process_pdf,
                pdf_path,
                target_dir,
                debug,
                table_format,
                ocr,
                progress_position=1,
                leave_progress=False,
                show_progress=False,
            )
            future_paths[future] = pdf_path
        for future in as_completed(future_paths):
            pdf_path = future_paths[future]
            progress.set_postfix_str(progress_name(pdf_path.stem), refresh=False)
            try:
                future.result()
            except Exception as exc:
                failures.append((pdf_path, str(exc)))
            progress.update(1)
    progress.close()
    failures.sort(key=lambda item: str(item[0]))
    return len(pdf_paths) - len(failures), failures


def parse_pdf(
    pdf_path: str | Path,
    out_dir: str | Path | None = None,
    *,
    debug: bool = False,
    table_format: str = "mixed",
    ocr: str = "auto",
) -> dict[str, Path]:
    return process_pdf(
        Path(pdf_path),
        Path(out_dir) if out_dir else None,
        debug,
        table_format,
        ocr,
    )
