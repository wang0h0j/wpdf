# wpdf

[English](README.md) | 简体中文

这是 [wpdf](https://github.com/wang0h0j/wpdf) 的**实验分支**，不是稳定发布。稳定解析器仍在 `main`。这个 `experiment` 分支保留母包，并在 [`v2/`](v2/README.zh-CN.md) 里加入双塔原型。

要稳定解析，请用 `main`。这个分支只用于查看或继续实验。

## 目录

```text
src/wpdf/     已发布的几何解析器
v2/           实验性双塔原型
```

## 安装

```bash
python3 -m pip install -e .
python3 -m pip install -e ./v2 --no-deps
```

## 用法

本分支里的稳定解析器：

```bash
wpdf /path/to/source.pdf --out /path/to/output-dir
```

实验解析器：

```bash
wpdf-v2 /path/to/source.pdf --out /path/to/output-dir
```

双塔模型、回归基准和当前限制见 [`v2/README.zh-CN.md`](v2/README.zh-CN.md)。

## 许可证

本项目使用 [MIT + NO CLAUDE License (MITNC-1.0)](LICENSE)。
