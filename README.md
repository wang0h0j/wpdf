# wpdf

English | [简体中文](README.zh-CN.md)

This is the **experimental branch** of [wpdf](https://github.com/wang0h0j/wpdf). It is not the stable release. The stable parser stays on `main`. This `experiment` branch keeps that package and adds a two-tower prototype in [`v2/`](v2/README.md).

Use `main` if you want the published parser. Use this branch only to inspect or continue the experiment.

## Layout

```text
src/wpdf/     published geometry-driven parser
v2/           experimental two-tower prototype
```

## Install

```bash
python3 -m pip install -e .
python3 -m pip install -e ./v2 --no-deps
```

## Usage

Stable parser from this branch:

```bash
wpdf /path/to/source.pdf --out /path/to/output-dir
```

Experimental parser:

```bash
wpdf-v2 /path/to/source.pdf --out /path/to/output-dir
```

See [`v2/README.md`](v2/README.md) for the tower model, regression baselines, and current limits.

## License

This project is licensed under the [MIT + NO CLAUDE License (MITNC-1.0)](LICENSE).
