"""Versioned regression runner for the v2 two-tower parser."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from wpdf_v2.pipeline import parse_pdf  # noqa: E402

WORKSPACE = ROOT.parent if (ROOT.parent / "sample").exists() else ROOT
SAMPLE = Path(os.environ.get("WPDF_V2_SAMPLE", WORKSPACE / "sample"))
OUTPUT = Path(os.environ.get("WPDF_V2_OUTPUT", WORKSPACE / "output" / "v2" / "regress"))
REGRESSION = ROOT / "regression"

ANNOUNCEMENTS = sorted(path for path in SAMPLE.glob("2026*.pdf"))
FULL_DOCS = {
    "cmb": SAMPLE / "600036_20250326_招商银行股份有限公司2024年度报告.pdf",
    "ccb": SAMPLE / "601939_20250329_GOW9.pdf",
}


def current_version() -> str:
    return (REGRESSION / "CURRENT").read_text(encoding="utf-8").strip()


def baseline_dir(version: str | None = None) -> Path:
    return REGRESSION / f"baseline-{version or current_version()}"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check(name: str, condition: bool, detail: str = "") -> dict[str, object]:
    status = "OK" if condition else "FAIL"
    print(f"{status:4} {name}{': ' + detail if detail else ''}")
    return {"name": name, "ok": condition, "detail": detail}


def read_md(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def parse_one(pdf: Path, out_dir: Path) -> Path:
    outputs = parse_pdf(pdf, out_dir, ocr="off")
    return Path(outputs["md"])


def collect_outputs(full: bool) -> dict[str, Path]:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    produced: dict[str, Path] = {}
    announce_root = OUTPUT / "announce"
    for pdf in ANNOUNCEMENTS:
        md = parse_one(pdf, announce_root / pdf.stem)
        produced[f"announce/{pdf.stem}"] = md
        print(f"parsed {pdf.name}")
    if full:
        for key, pdf in FULL_DOCS.items():
            md = parse_one(pdf, OUTPUT / key)
            produced[key] = md
            print(f"parsed {pdf.name}")
    return produced


def baseline_path(base: Path, item_id: str) -> Path:
    if item_id.startswith("announce/"):
        return base / "announce" / f"{item_id.split('/', 1)[1]}.md"
    matches = list((base / item_id).glob("*.md"))
    if not matches:
        raise FileNotFoundError(item_id)
    return matches[0]


def invariant_checks(produced: dict[str, Path], full: bool) -> list[dict[str, object]]:
    results: list[dict[str, object]] = []
    board = read_md(produced["announce/20261230_600019_6760242020300223_宝钢股份第九届董事会第十七次会议决议公告"])
    results.append(check("board title merged", "# 宝山钢铁股份有限公司第九届董事会第十七次会议决议公告\n" in board))
    results.append(check("board disclaimer separate", "\n本公司董事会及全体董事保证" in board))
    results.append(check("board heading wrap", "宝钢股份”）《公司章程》第117条" in board))
    results.append(check("board header omitted", "证券代码：600019" not in board))

    holders = read_md(produced["announce/20261230_600022_6660242020475419_山东钢铁股份有限公司关于回购股份事项前十名股东和前十名无限售条件股东持股情况的公告"])
    results.append(check("holders row 1", "<td>1</td><td>山东钢铁集团有限公司</td>" in holders))
    results.append(check("holders row 7", "<td>7</td><td>陈秋旭</td>" in holders))
    results.append(check("holders row 10", "<td>10</td><td>林穗贤</td>" in holders))

    notice = read_md(produced["announce/20261230_600019_6560241892992727_宝钢股份关于召开2027年第一次临时股东会的通知"])
    results.append(check("notice bullets split", "股东会召开日期：2027年1月14日\n" in notice))
    results.append(check("notice heading", "## " in notice))

    if full:
        cmb = read_md(produced["cmb"])
        results.append(check("cmb header", "项目</t" in cmb and "附注</t" in cmb and "12月31日</t" in cmb))
        results.append(check("cmb cash", ">现金</td>" in cmb and ">16,622</td>" in cmb and ">14,931</td>" in cmb))
        results.append(check("cmb toc", "\n2 释义\n" in cmb))
        results.append(check("cmb running header omitted", "\n招商银行股份有限公司 目录 1\n" not in cmb))

        ccb = read_md(produced["ccb"])
        results.append(check("ccb cover no back", "地址及邮编" not in ccb[:1200]))
        results.append(check("ccb cash row", "<td>现金及存放中央银行款项</td><td>6</td><td>2,571,361</td>" in ccb))
        results.append(check(
            "ccb wrapped label",
            "以公允价值计量且其变动计入当期损益的金融资产" in ccb
            and "<td>的金融资产</td>" not in ccb,
        ))
    return results


def compare_baseline(produced: dict[str, Path], version: str) -> list[dict[str, object]]:
    base = baseline_dir(version)
    results: list[dict[str, object]] = []
    if not base.exists():
        results.append(check("baseline exists", False, str(base)))
        return results
    for item_id, md_path in produced.items():
        try:
            expected = baseline_path(base, item_id)
        except FileNotFoundError:
            results.append(check(f"baseline {item_id}", False, "missing"))
            continue
        same = expected.read_text(encoding="utf-8") == md_path.read_text(encoding="utf-8")
        results.append(check(f"match {item_id}", same, "identical" if same else "drift"))
    return results


def freeze(version: str, produced: dict[str, Path], full: bool) -> None:
    dest = baseline_dir(version)
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    manifest = {
        "version": version,
        "frozenAt": datetime.now(timezone.utc).isoformat(),
        "full": full,
        "files": [],
    }
    for item_id, md_path in produced.items():
        target = baseline_path(dest, item_id) if item_id.startswith("announce/") else dest / item_id / md_path.name
        if item_id.startswith("announce/"):
            target.parent.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(md_path, target)
        manifest["files"].append({"id": item_id, "sha256": sha256(target), "bytes": target.stat().st_size})
    (dest / "MANIFEST.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    (REGRESSION / "CURRENT").write_text(version + "\n", encoding="utf-8")
    print(f"froze {version} -> {dest}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run v2 regression against a frozen baseline.")
    parser.add_argument("--full", action="store_true", help="Include CMB and CCB annual reports")
    parser.add_argument("--baseline", default=None, help="Baseline version, default CURRENT")
    parser.add_argument("--freeze", default=None, help="Freeze current outputs as this version")
    parser.add_argument("--skip-parse", action="store_true", help="Reuse last parsed markdown")
    args = parser.parse_args()

    version = args.baseline or current_version()
    if args.skip_parse:
        produced = {}
        for pdf in ANNOUNCEMENTS:
            produced[f"announce/{pdf.stem}"] = next((OUTPUT / "announce" / pdf.stem).glob("*.md"))
        if args.full:
            for key in FULL_DOCS:
                produced[key] = next((OUTPUT / key).glob("*.md"))
    else:
        produced = collect_outputs(full=args.full)

    print(f"\nbaseline {version}")
    results = invariant_checks(produced, full=args.full)
    results.extend(compare_baseline(produced, version))
    ok = all(item["ok"] for item in results if not str(item["name"]).startswith("match "))
    drift = [item["name"] for item in results if str(item["name"]).startswith("match ") and not item["ok"]]
    report = {
        "ranAt": datetime.now(timezone.utc).isoformat(),
        "baseline": version,
        "full": args.full,
        "invariantsOk": ok,
        "drift": drift,
        "results": results,
    }
    (REGRESSION / "last-run.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.freeze:
        if not ok:
            print("freeze aborted: invariants failed")
            return 1
        freeze(args.freeze, produced, full=args.full)
        return 0
    if not ok:
        return 1
    if drift:
        print(f"invariants passed, markdown drifted from {version}: {len(drift)} files")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
