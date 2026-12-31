# wpdf v2

[English](README.md) | 简体中文

这是 [wpdf](https://github.com/wang0h0j/wpdf) 的 `experiment` 实验分支上的 `v2` 原型，不是稳定解析器。双塔模型还可能继续改。

## 这个实验在做什么

原型在同一批页面事实上建两座塔：

- **记录塔**：页、抽取序、几何、字体、表内行列
- **阅读塔**：角色分数、折行、段落块、页眉页脚、阅读序

一组积分程序分别改两座塔的坐标，让内部排序趋于一致，再投影成 Markdown。

积分优先用几何和位置：页边带、跨页重复 y、字号层级、左右边界、词间距、列锚点。短语匹配不作为主规则。

## 安装

需要 Python 3.11 或更高版本。在仓库根目录执行：

```bash
python3 -m pip install -e .
python3 -m pip install -e ./v2 --no-deps
```

## 用法

```bash
wpdf-v2 /path/to/source.pdf --out /path/to/output-dir
wpdf-v2 /path/to/pdf-dir --out /path/to/output-root
```

每次运行写出：

- `<name>.md`：语义 Markdown
- `<name>.towers.json`：记录塔、工作分数和阅读投影

## 回归

通过基准在 `v2/regression/`，`CURRENT` 指向当前接受版本。

```bash
python3 v2/regress.py
python3 v2/regress.py --full
```

`--full` 会加上招行、建行年报。样本 PDF 不随仓库发布。可用环境变量 `WPDF_V2_SAMPLE` 指向本地样本目录。

## 许可证

本项目使用 [MIT + NO CLAUDE License (MITNC-1.0)](LICENSE)。
