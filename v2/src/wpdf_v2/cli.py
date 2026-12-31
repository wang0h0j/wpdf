"""Command-line interface for the v2 prototype."""
from __future__ import annotations

import argparse
from pathlib import Path

from .pipeline import parse_pdf


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Parse a PDF with the v2 two-tower prototype.")
    parser.add_argument("input_path", type=Path, help="PDF file or directory")
    parser.add_argument("--out", type=Path, required=True, help="Output directory")
    parser.add_argument("--ocr", choices=("auto", "on", "off"), default="off")
    args = parser.parse_args(argv)

    input_path = args.input_path.resolve()
    if input_path.is_file():
        outputs = parse_pdf(input_path, args.out, ocr=args.ocr)
        print(f"处理完成：{outputs['md']}, {outputs['towers']}")
        return 0
    if not input_path.is_dir():
        parser.error(f"输入路径不存在：{input_path}")

    pdfs = sorted(path for path in input_path.rglob("*.pdf") if path.is_file())
    if not pdfs:
        parser.error(f"目录中未找到 PDF：{input_path}")
    for pdf in pdfs:
        target = args.out / pdf.stem
        outputs = parse_pdf(pdf, target, ocr=args.ocr)
        print(f"处理完成：{outputs['md']}")
    return 0
