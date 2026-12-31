#!/usr/bin/env python3
"""Generate a self-contained visual-HTML/Markdown correspondence page."""
from __future__ import annotations

import argparse
import base64
import html
import json
import mimetypes
import re
from pathlib import Path
from typing import Any

from ..semantic.markdown import (
    block_source_ids,
    build_aligned_table_candidates,
    collect_items,
)
from .visual import render_html_document


IMAGE_SRC_RE = re.compile(
    r"(?P<prefix><img\b[^>]*?\bsrc\s*=\s*)(?P<quote>[\"'])"
    r"(?P<src>.*?)(?P=quote)",
    re.IGNORECASE | re.DOTALL,
)


def inline_local_images(document: str, base_dir: Path) -> str:
    def replace(match: re.Match[str]) -> str:
        src = html.unescape(match.group("src")).strip()
        if not src or src.lower().startswith(("data:", "http://", "https://", "//", "#")):
            return match.group(0)
        asset_path = Path(src)
        if not asset_path.is_absolute():
            asset_path = base_dir / asset_path
        if not asset_path.is_file():
            return match.group(0)
        mime_type = mimetypes.guess_type(asset_path.name)[0] or "application/octet-stream"
        encoded = base64.b64encode(asset_path.read_bytes()).decode("ascii")
        return (
            f"{match.group('prefix')}{match.group('quote')}"
            f"data:{mime_type};base64,{encoded}{match.group('quote')}"
        )

    return IMAGE_SRC_RE.sub(replace, document)


def source_ids_for_segment(
    item: dict[str, Any],
    text_by_id: dict[str, dict[str, Any]],
    table_by_id: dict[str, dict[str, Any]],
    aligned_by_id: dict[str, dict[str, Any]],
    aligned_source_ids: set[str],
) -> tuple[list[str], dict[str, Any]]:
    item_id = str(item.get("id") or "")
    kind = str(item.get("kind") or "")
    if kind == "text":
        block = text_by_id.get(item_id, {})
        source_ids = block_source_ids(block) - aligned_source_ids
        return sorted(source_ids), block
    if kind == "table":
        table = table_by_id.get(item_id, {})
        source = table.get("source") or {}
        source_id = source.get("elementId")
        return ([str(source_id)] if source_id else []), table
    table = aligned_by_id.get(item_id, {})
    source_ids = table.get("sourceElementIds") or table.get("skipSourceElementIds") or []
    return sorted({str(source_id) for source_id in source_ids if source_id}), table


def build_segments(
    text_doc: dict[str, Any],
    table_doc: dict[str, Any],
    aligned_tables: list[dict[str, Any]],
    table_format: str,
) -> list[dict[str, Any]]:
    items = collect_items(text_doc, table_doc, aligned_tables, table_format)
    text_by_id = {
        str(block.get("id") or (block.get("source") or {}).get("elementId") or ""): block
        for block in text_doc.get("blocks", [])
    }
    table_by_id = {
        str(table.get("id") or (table.get("source") or {}).get("elementId") or ""): table
        for table in table_doc.get("tables", [])
    }
    aligned_by_id = {
        str(table.get("id") or ""): table
        for table in aligned_tables
    }
    aligned_source_ids = {
        str(source_id)
        for table in aligned_tables
        for source_id in table.get("skipSourceElementIds", table.get("sourceElementIds", []))
        if source_id
    }
    segments = []
    for index, item in enumerate(items, start=1):
        markdown = str(item.get("markdown") or "").strip()
        if not markdown:
            continue
        source_ids, source_object = source_ids_for_segment(
            item,
            text_by_id,
            table_by_id,
            aligned_by_id,
            aligned_source_ids,
        )
        source = source_object.get("source") or {}
        segments.append({
            "segmentId": f"segment-{index}",
            "outputId": str(item.get("id") or ""),
            "kind": str(item.get("kind") or ""),
            "page": int(item.get("page") or 0),
            "top": float(item.get("top") or 0),
            "sourceElementIds": source_ids,
            "bbox": source.get("bbox") or source_object.get("bbox"),
            "semanticGroup": source_object.get("semanticGroup"),
            "semanticTableId": source_object.get("semanticTableId"),
            "strategy": source.get("strategy") or source_object.get("strategy"),
            "markdown": markdown,
        })
    return segments


def render_segment(segment: dict[str, Any]) -> str:
    metadata = [
        str(segment.get("kind") or ""),
        f"page {segment.get('page')}",
        str(segment.get("outputId") or ""),
    ]
    if segment.get("semanticTableId"):
        metadata.append(f"semanticTableId={segment['semanticTableId']}")
    if segment.get("strategy"):
        metadata.append(f"strategy={segment['strategy']}")
    source_ids = ", ".join(segment.get("sourceElementIds") or []) or "无直接视觉源"
    return (
        f'<article class="md-segment kind-{html.escape(str(segment["kind"]))}" '
        f'data-segment-id="{html.escape(str(segment["segmentId"]))}">'
        f'<header><span>{html.escape(" · ".join(metadata))}</span>'
        f'<small>source: {html.escape(source_ids)}</small></header>'
        f'<pre>{html.escape(str(segment["markdown"]))}</pre></article>'
    )


def render_right_pane(segments: list[dict[str, Any]]) -> str:
    pages: dict[int, list[dict[str, Any]]] = {}
    for segment in segments:
        pages.setdefault(int(segment["page"]), []).append(segment)
    return "".join(
        (
            f'<section class="md-page" data-page="{page}">'
            f'<h2>Page {page}</h2>'
            f'{"".join(render_segment(segment) for segment in page_segments)}'
            f"</section>"
        )
        for page, page_segments in pages.items()
    )


def build_paired_document(
    document_ir: dict[str, Any],
    *,
    base_dir: Path,
    table_format: str = "mixed",
) -> str:
    wild = document_ir.get("geometry") or {}
    semantic = document_ir.get("semantic") or {}
    text_doc = semantic.get("text") or {}
    table_doc = semantic.get("tables") or {}
    toc_source_ids = {
        source_id
        for block in text_doc.get("blocks", [])
        if block.get("claimedBy") == "toc"
        for source_id in block_source_ids(block)
    }
    aligned_tables = build_aligned_table_candidates(wild, toc_source_ids)
    segments = build_segments(text_doc, table_doc, aligned_tables, table_format)
    visual_document = render_html_document(
        wild,
        base_dir,
        base_dir,
        1.0,
        1.05,
        0.4,
        1.3,
    )
    visual_document = inline_local_images(visual_document, base_dir)
    iframe_srcdoc = html.escape(visual_document, quote=True)
    segment_json = json.dumps(segments, ensure_ascii=False).replace("</", "<\\/")
    title = Path(wild.get("pdfPath") or document_ir.get("sourcePdf") or "document").stem
    right_pane = render_right_pane(segments)
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(title)} HTML / Markdown 对照</title>
  <style>
    * {{ box-sizing: border-box; }}
    html, body {{ margin: 0; height: 100%; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; color: #1f2937; }}
    body {{ overflow: hidden; background: #e5e7eb; }}
    .toolbar {{ height: 46px; display: flex; align-items: center; gap: 12px; padding: 0 14px; background: #111827; color: white; }}
    .toolbar strong {{ overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
    .toolbar span {{ margin-left: auto; color: #cbd5e1; font-size: 12px; }}
    .split {{ display: grid; grid-template-columns: minmax(420px, 56%) minmax(360px, 44%); height: calc(100% - 46px); }}
    .pane {{ min-width: 0; height: 100%; }}
    .visual-pane {{ border-right: 1px solid #9ca3af; background: #cbd5e1; }}
    #visual-frame {{ width: 100%; height: 100%; border: 0; display: block; }}
    .markdown-pane {{ overflow: auto; padding: 16px; background: #f8fafc; }}
    .md-page {{ margin: 0 auto 24px; max-width: 900px; }}
    .md-page > h2 {{ position: sticky; top: -16px; z-index: 2; margin: 0 0 10px; padding: 8px 10px; background: #334155; color: white; font-size: 14px; }}
    .md-segment {{ margin: 0 0 10px; border: 1px solid #cbd5e1; border-left: 4px solid #64748b; background: white; scroll-margin: 60px; }}
    .md-segment.kind-table {{ border-left-color: #2563eb; }}
    .md-segment.kind-alignedTable {{ border-left-color: #7c3aed; }}
    .md-segment header {{ display: flex; flex-direction: column; gap: 3px; padding: 7px 9px; background: #f1f5f9; border-bottom: 1px solid #e2e8f0; font-size: 12px; }}
    .md-segment header small {{ color: #64748b; overflow-wrap: anywhere; }}
    .md-segment pre {{ margin: 0; padding: 10px; white-space: pre-wrap; overflow-wrap: anywhere; font: 12px/1.55 ui-monospace, SFMono-Regular, Menlo, monospace; }}
    .md-segment.active {{ border-color: #dc2626; outline: 2px solid rgba(220, 38, 38, .28); }}
    @media (max-width: 900px) {{ .split {{ grid-template-columns: 1fr; grid-template-rows: 50% 50%; }} .visual-pane {{ border-right: 0; border-bottom: 1px solid #9ca3af; }} }}
  </style>
</head>
<body>
  <div class="toolbar"><strong>{html.escape(title)}</strong><span>左侧视觉页 ↔ 右侧 Markdown 输出片段</span></div>
  <main class="split">
    <section class="pane visual-pane"><iframe id="visual-frame" srcdoc="{iframe_srcdoc}"></iframe></section>
    <section class="pane markdown-pane" id="markdown-pane">{right_pane}</section>
  </main>
  <script id="segment-data" type="application/json">{segment_json}</script>
  <script>
    const segments = JSON.parse(document.getElementById("segment-data").textContent);
    const byId = new Map(segments.map(segment => [segment.segmentId, segment]));
    const bySource = new Map();
    for (const segment of segments) {{
      for (const sourceId of segment.sourceElementIds) {{
        if (!bySource.has(sourceId)) bySource.set(sourceId, []);
        bySource.get(sourceId).push(segment.segmentId);
      }}
    }}
    let activeSegmentId = null;
    function activate(segmentId, scrollRight = true, scrollLeft = true) {{
      if (!byId.has(segmentId)) return;
      activeSegmentId = segmentId;
      document.querySelectorAll(".md-segment.active").forEach(node => node.classList.remove("active"));
      const card = document.querySelector(`[data-segment-id="${{CSS.escape(segmentId)}}"]`);
      if (card) {{
        card.classList.add("active");
        if (scrollRight) card.scrollIntoView({{ block: "center", behavior: "smooth" }});
      }}
      const frame = document.getElementById("visual-frame");
      const frameDoc = frame.contentDocument;
      if (!frameDoc) return;
      frameDoc.querySelectorAll(".paired-active").forEach(node => {{
        node.classList.remove("paired-active");
        node.style.outline = "";
      }});
      const segment = byId.get(segmentId);
      let first = null;
      for (const sourceId of segment.sourceElementIds) {{
        const selector = `[data-source-id="${{CSS.escape(sourceId)}}"]`;
        for (const node of frameDoc.querySelectorAll(selector)) {{
          node.classList.add("paired-active");
          node.style.outline = "2px solid #dc2626";
          node.style.outlineOffset = "2px";
          if (!first) first = node;
        }}
      }}
      if (first && scrollLeft) first.scrollIntoView({{ block: "center", behavior: "smooth" }});
    }}
    document.getElementById("markdown-pane").addEventListener("click", event => {{
      const card = event.target.closest(".md-segment");
      if (card) activate(card.dataset.segmentId, false, true);
    }});
    document.getElementById("visual-frame").addEventListener("load", event => {{
      const frameDoc = event.target.contentDocument;
      frameDoc.addEventListener("click", clickEvent => {{
        const sourceNode = clickEvent.target.closest("[data-source-id]");
        if (!sourceNode) return;
        const candidates = bySource.get(sourceNode.dataset.sourceId) || [];
        if (candidates.length) activate(candidates[candidates.length - 1], true, false);
      }});
    }});
  </script>
</body>
</html>
"""


def write_paired_debug(
    document_ir: dict[str, Any],
    output_path: Path,
    *,
    base_dir: Path,
    table_format: str = "mixed",
) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        build_paired_document(
            document_ir,
            base_dir=base_dir,
            table_format=table_format,
        ),
        encoding="utf-8",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="从 document IR 生成视觉 HTML / Markdown 双向对照页。")
    parser.add_argument("ir", type=Path, help="*.ir.json 文件")
    parser.add_argument("-o", "--output", type=Path, default=None)
    parser.add_argument(
        "--table-format",
        choices=("mixed", "html", "markdown"),
        default="mixed",
    )
    args = parser.parse_args()
    ir_path = args.ir.resolve()
    output_path = (
        args.output.resolve()
        if args.output
        else ir_path.with_name(f"{ir_path.stem.removesuffix('.ir')}.paired.html")
    )
    document_ir = json.loads(ir_path.read_text(encoding="utf-8"))
    base_dir = ir_path.parent / "_work"
    write_paired_debug(
        document_ir,
        output_path,
        base_dir=base_dir,
        table_format=args.table_format,
    )
    print(f"Wrote {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
