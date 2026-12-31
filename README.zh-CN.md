# wpdf

[English](README.md) | 简体中文

`wpdf` 是面向中文公告的 PDF 解析器。它以页面几何为证据，输出：

- `<name>.md`：语义 Markdown
- `<name>.html`：Visual HTML
- `<name>.ir.json`：几何层 + 语义层 IR

## 安装

需要 Python 3.11 或更高版本。

```bash
python3 -m pip install -e .
```

如需 macOS Vision OCR：

```bash
python3 -m pip install -e '.[ocr]'
```

第一期 OCR 仅支持 macOS Vision。

## 用法

```bash
wpdf /path/to/source.pdf --out /path/to/output-dir
```

目录批处理：

```bash
wpdf /path/to/pdf-dir --out /path/to/output-root --workers 4
```

OCR 模式：

```bash
# 默认：按页检测，文字层过少时自动 OCR
wpdf source.pdf --ocr auto

# 强制整份 PDF 走 OCR
wpdf source.pdf --ocr on

# 关闭 OCR
wpdf source.pdf --ocr off
```

调试输出：

```bash
wpdf source.pdf --out output-dir --debug
```

Python 接口：

```python
from wpdf import parse_pdf

parse_pdf("source.pdf", out_dir="output-dir", ocr="auto")
```

## 模块

```text
src/wpdf/
  facts/       原生抽取与 OCR 事实
  lattice/     线网表格识别
  ir/          raw -> wild 几何编码
  semantic/    文本、表格、目录、aligned table
  render/      Markdown / Visual HTML / 对照页
  pipeline.py  流水线编排
  cli.py       命令行
```

## 输出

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

## License

本项目使用 [MIT + NO CLAUDE License (MITNC-1.0)](LICENSE)。
