"""Command-line interface for wpdf."""
from __future__ import annotations

import argparse
from pathlib import Path

from .pipeline import process_directory, process_pdf
from .render.paired import write_paired_debug


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Parse a PDF into IR, HTML, and Markdown.")
    parser.add_argument("input_path", type=Path, help="PDF file or a directory containing PDF files.")
    parser.add_argument("--out", type=Path, default=None, help="Output directory.")
    parser.add_argument("--debug", action="store_true", help="Also write diagnostic files into _work.")
    parser.add_argument(
        "--table-format",
        choices=("mixed", "html", "markdown"),
        default="mixed",
        help="Markdown 输出中的表格格式；默认 mixed。",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=6,
        help="目录批处理的并行进程数；默认 6。",
    )
    parser.add_argument(
        "--ocr",
        choices=("auto", "on", "off"),
        default="auto",
        help="OCR 模式：auto 按页检测，on 强制识别，off 关闭。第一期仅支持 macOS Vision。",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    input_path = args.input_path.resolve()
    if not input_path.exists():
        parser.error(f"输入路径不存在：{input_path}")

    if input_path.is_dir():
        output_dir = args.out.resolve() if args.out else input_path.with_name(f"{input_path.name}_output")
        try:
            success_count, failures = process_directory(
                input_path,
                output_dir,
                args.debug,
                args.table_format,
                args.workers,
                args.ocr,
            )
        except ValueError as exc:
            parser.error(str(exc))
        print(f"批量处理完成：成功 {success_count} 个，失败 {len(failures)} 个；输出目录：{output_dir}")
        for pdf_path, error in failures:
            print(f"  - 失败：{pdf_path}（{error}）")
        return 1 if failures else 0

    if input_path.suffix.lower() != ".pdf":
        parser.error(f"输入文件不是 PDF：{input_path}")

    outputs = process_pdf(input_path, args.out, args.debug, args.table_format, args.ocr)
    print(f"处理完成：{outputs['ir']}, {outputs['html']}, {outputs['md']}")
    return 0


def paired_debug_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="从 document IR 生成视觉 HTML / Markdown 双向对照页。")
    parser.add_argument("ir", type=Path, help="*.ir.json 文件")
    parser.add_argument("-o", "--output", type=Path, default=None)
    parser.add_argument("--table-format", choices=("mixed", "html", "markdown"), default="mixed")
    args = parser.parse_args(argv)
    ir_path = args.ir.resolve()
    output_path = (
        args.output.resolve()
        if args.output
        else ir_path.with_name(f"{ir_path.stem.removesuffix('.ir')}.paired.html")
    )
    import json

    document_ir = json.loads(ir_path.read_text(encoding="utf-8"))
    write_paired_debug(
        document_ir,
        output_path,
        base_dir=ir_path.parent / "_work",
        table_format=args.table_format,
    )
    print(f"Wrote {output_path}")
    return 0
