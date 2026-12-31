# wpdf

English | [简体中文](README.zh-CN.md)

`wpdf` is a geometry-driven PDF parser for Chinese corporate disclosures. It treats page geometry as evidence and writes:

- `<name>.md`: semantic Markdown
- `<name>.html`: visual HTML
- `<name>.ir.json`: geometry + semantic IR

The parser is built for filings such as SSE announcements and annual reports: native text extraction, ruled-table detection, unruled aligned tables, and optional OCR.

## Requirements

- Python 3.11 or later
- Core dependencies: `pdfplumber`, `PyMuPDF`, `numpy`, `tqdm`
- OCR is optional and currently macOS-only, using Apple Vision

## Install

```bash
python3 -m pip install -e .
```

For macOS Vision OCR:

```bash
python3 -m pip install -e '.[ocr]'
```

## Usage

Parse one PDF:

```bash
wpdf /path/to/source.pdf --out /path/to/output-dir
```

Parse every PDF in a directory:

```bash
wpdf /path/to/pdf-dir --out /path/to/output-root --workers 4
```

OCR modes:

```bash
# Default: OCR a page only when the native text layer is too thin
wpdf source.pdf --ocr auto

# Force OCR for the whole document
wpdf source.pdf --ocr on

# Disable OCR
wpdf source.pdf --ocr off
```

Write diagnostic files as well:

```bash
wpdf source.pdf --out output-dir --debug
```

Python API:

```python
from wpdf import parse_pdf

parse_pdf("source.pdf", out_dir="output-dir", ocr="auto")
```

## How it works

```text
PDF
  -> facts        native extraction, optional OCR
  -> lattice      ruled-table detection from lines and rectangles
  -> IR           normalized page geometry
  -> semantic     text blocks, tables, TOC, aligned tables
  -> render       Markdown, visual HTML, optional debug preview
```

Package layout:

```text
src/wpdf/
  facts/       native extraction and OCR facts
  lattice/     ruled-table detection
  ir/          raw -> wild geometry encoding
  semantic/    text, tables, TOC, aligned tables
  render/      Markdown / visual HTML / paired debug view
  pipeline.py  pipeline orchestration
  cli.py       command line
```

## Output

```text
output-dir/
  source.ir.json
  source.html
  source.md
  _work/
    source.raw.json
    source.wild.json
    source.text.json
    source.tables.json
    assets/
```

`--debug` keeps the intermediate `_work/` files. Without it, the main deliverables are the Markdown, HTML, and IR files.

## License

This project is licensed under the [MIT + NO CLAUDE License (MITNC-1.0)](LICENSE).
