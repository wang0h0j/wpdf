# wpdf v2

English | [简体中文](README.zh-CN.md)

This is the experimental `v2` prototype on the `experiment` branch of [wpdf](https://github.com/wang0h0j/wpdf). It is not the stable parser. The two-tower model may change without notice.

## What this experiment does

The prototype builds two towers over the same page facts:

- **Record tower**: page, extract order, geometry, font, table cells
- **Reading tower**: role scores, wrap, blocks, running matter, reading order

A set of scoring programs re-ranks both towers until their internal order is consistent. The fitted reading tower is then projected to Markdown.

Scoring prefers geometry and position: margin bands, repeated y across pages, type-size hierarchy, left/right edges, word gaps, and column anchors. Phrase matching is not the main rule.

## Requirements

- Python 3.11 or later
- The parent `wpdf` package from this repository
- Core dependencies of `wpdf`: `pdfplumber`, `PyMuPDF`, `numpy`, `tqdm`

## Install

From the repository root:

```bash
python3 -m pip install -e .
python3 -m pip install -e ./v2 --no-deps
```

## Usage

Parse one PDF:

```bash
wpdf-v2 /path/to/source.pdf --out /path/to/output-dir
```

Parse every PDF in a directory:

```bash
wpdf-v2 /path/to/pdf-dir --out /path/to/output-root
```

Python API:

```python
from wpdf_v2 import parse_pdf

parse_pdf("source.pdf", out_dir="output-dir")
```

Each run writes:

- `<name>.md`: semantic Markdown
- `<name>.towers.json`: record tower, working scores, and reading projection

## Regression

Frozen passing baselines live in `v2/regression/`. `CURRENT` names the accepted version.

```bash
python3 v2/regress.py
python3 v2/regress.py --full
```

`--full` also checks the CMB and CCB annual reports. Sample PDFs are not included in this repository. Point the runner at a local sample directory with `WPDF_V2_SAMPLE`.

## License

This project is licensed under the [MIT + NO CLAUDE License (MITNC-1.0)](LICENSE).
