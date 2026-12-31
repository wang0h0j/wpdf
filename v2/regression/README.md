# v2 regression baselines

- `CURRENT`: accepted baseline version
- `baseline-rN/`: frozen Markdown outputs for that version
- `last-run.json`: latest local regression report

```bash
python3 v2/regress.py
python3 v2/regress.py --full
python3 v2/regress.py --full --freeze r2
```

Re-run regression after scoring changes. Freeze a new baseline only after the invariants pass.

- `r0`: snapshot before the geometry rewrite
- `r1`: current passing baseline after geometry and position rules

Sample PDFs are not in this repository. Set `WPDF_V2_SAMPLE` to a local sample directory before running the suite.
