"""工作区索引：把卷面资产、批次、学生与报告的对应关系汇总成一页，供复核与交接。

```bash
python skill/scripts/workspace_index.py --build     # 写 <工作区>/索引.md 与 index.json
python skill/scripts/workspace_index.py --check     # 只报告缺什么（缺清单、缺冻结、缺报告）
```

索引只读工作区，不改任何批次产物。学生名下一行一个批次，便于看同一学生跨批次的变化。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import workspace as ws  # noqa: E402
from common import now_iso, read_json, sha256_file, write_json  # noqa: E402


def batch_summary(batch: Path) -> dict:
    manifest_path = batch / "00-manifest.json"
    manifest = read_json(manifest_path) if manifest_path.is_file() else {}
    scores_path = batch / "03-score" / "scores.json"
    scores = read_json(scores_path) if scores_path.is_file() else {}
    students = {}
    for name, d in (scores.get("students") or {}).items():
        report = batch / "05-report" / name / "report.html"
        students[name] = {
            "total": d.get("total"), "lost": d.get("lost"),
            "report": str(report) if report.is_file() else "",
            "report_kb": round(report.stat().st_size / 1024) if report.is_file() else 0,
        }
    frozen = batch / "06-review" / "freeze.json"
    verdict = ""
    if frozen.is_file():
        try:
            verdict = read_json(frozen).get("verdict", "")
        except Exception:  # noqa: BLE001
            verdict = "unreadable"
    paper = manifest.get("paper") or {}
    local_paper = batch / "01-paper" / "paper.xml"
    return {
        "batch": batch.name,
        "paper_id": manifest.get("paper_id") or ws.paper_id_of_batch(batch.name),
        "paper_sha256": (sha256_file(local_paper) if local_paper.is_file()
                         else paper.get("sha256", "")),
        "paper_reused": bool(paper.get("reused")),
        "manifest": manifest_path.is_file(),
        "bank": (manifest.get("bank") or {}).get("path", ""),
        "bank_years": (manifest.get("bank") or {}).get("years", []),
        "topics": (manifest.get("topics") or {}).get("path", ""),
        "topics_sha256": (manifest.get("topics") or {}).get("sha256", ""),
        "students": students,
        "frozen": verdict,
        "review_history": (batch / "_ui" / "review-history.json").is_file(),
        "report_xml": (batch / "05-report" / "report.xml").is_file(),
    }


def build() -> dict:
    batches = [batch_summary(b) for b in ws.list_batches()]
    papers = []
    for p in ws.list_papers():
        meta_p = p / "asset.json"
        meta = read_json(meta_p) if meta_p.is_file() else {}
        users = [b["batch"] for b in batches if b["paper_id"] == p.name]
        papers.append({"paper_id": p.name,
                       "paper_sha256": meta.get("paper_sha256", ""),
                       "published_from": meta.get("published_from", ""),
                       "published_at": meta.get("published_at", ""),
                       "batches": users})
    topics = ws.find_topics()
    data = {
        "generated_at": now_iso(),
        "workspace": str(ws.root()),
        "subject": ws.resolve_subject(),
        "papers": papers,
        "batches": batches,
        "topics": {"path": str(topics) if topics else "",
                   "sha256": sha256_file(topics) if topics else ""},
        "bank": {"path": str(ws.resolve_bank(None) or ""), "years": ws.bank_years(ws.resolve_bank(None))},
    }
    return data


def check(data: dict) -> list[str]:
    problems = []
    for b in data["batches"]:
        if not b["manifest"]:
            problems.append(f"{b['batch']}：缺 00-manifest.json（这次执行用了什么无从核对）")
        if b["students"] and not b["report_xml"]:
            problems.append(f"{b['batch']}：有学生分数但没有 05-report/report.xml")
        for stu, d in b["students"].items():
            if not d["report"]:
                problems.append(f"{b['batch']} {stu}：缺报告 HTML")
        if b["frozen"] != "frozen":
            problems.append(f"{b['batch']}：未冻结或冻结记录异常（{b['frozen'] or '无'}）")
    if not data["topics"]["path"]:
        problems.append("工作区没有考点枚举表（工作区/学科/<学科>/考点枚举表.csv）")
    if data["batches"] and not ws.index_path().is_file():
        problems.append("工作区还没有索引.md：交付前跑 workspace_index.py --build")
    # 项目根不许出现跨轮临时目录：所有临时产物放批次的 work/
    for name in ("work", "tmp", "_tmp"):
        p = ws.PROJECT_ROOT / name
        if p.is_dir():
            problems.append(f"项目根有临时目录 {name}/：临时产物只许放批次的 work/，用完删掉")
    return problems


def write_markdown(data: dict, path: Path) -> None:
    lines = ["# 工作区索引", "",
             f"生成时间：{data['generated_at']}",
             f"工作区：`{Path(data['workspace']).name}`",
             f"学科：{data.get('subject') or '未分学科'}",
             f"考点枚举表：`{Path(data['topics']['path']).name if data['topics']['path'] else '未提供'}`"
             + (f"（{data['topics']['sha256'][:12]}）" if data["topics"]["sha256"] else ""),
             f"题库：`{Path(data['bank']['path']).name if data['bank']['path'] else '未建'}`"
             + (f"（{'、'.join(data['bank']['years'])}）" if data["bank"]["years"] else ""),
             "", "## 卷面资产", "",
             "| 卷面 | 论文哈希 | 发布自 | 复用它的批次 |",
             "| --- | --- | --- | --- |"]
    for p in data["papers"]:
        lines.append(f"| {p['paper_id']} | {p['paper_sha256'][:12]} | {p['published_from'] or '—'} | "
                     f"{'、'.join(p['batches']) or '—'} |")
    lines += ["", "## 批次", "",
              "| 批次 | 卷面 | 学生 | 均分 | 冻结 | 审阅 |",
              "| --- | --- | --- | --- | --- | --- |"]
    for b in data["batches"]:
        names = "、".join(b["students"]) or "—"
        avg = "—"
        if b["students"]:
            totals = [d["total"] for d in b["students"].values() if d["total"] is not None]
            avg = f"{sum(totals) / len(totals):.1f}" if totals else "—"
        lines.append(f"| {b['batch']} | {b['paper_id']}"
                     f"{'（复用）' if b['paper_reused'] else ''} | {names} | {avg} | "
                     f"{b['frozen'] or '未冻结'} | {'有' if b['review_history'] else '—'} |")
    lines += ["", "## 学生", "",
              "| 学生 | 批次 | 得分 | 报告 |",
              "| --- | --- | --- | --- |"]
    rows = []
    for b in data["batches"]:
        for stu, d in b["students"].items():
            rel = ""
            if d["report"]:
                rel = str(Path(d["report"]).relative_to(ws.root())).replace("\\", "/")
            rows.append((stu, b["batch"], d["total"], rel))
    for stu, batch, total, rel in sorted(rows):
        lines.append(f"| {stu} | {batch} | {total if total is not None else '—'} | "
                     f"{'`' + rel + '`' if rel else '—'} |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description="工作区索引：卷面、批次、学生与报告")
    ap.add_argument("--build", action="store_true", help="写 索引.md 与 index.json")
    ap.add_argument("--check", action="store_true", help="只报告缺什么")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    data = build()
    if args.build:
        write_json(ws.root() / "index.json", data)
        write_markdown(data, ws.index_path())
        print(f"[索引] {ws.index_path()}")
    problems = check(data)
    if args.json:
        print(json.dumps({"data": data, "problems": problems}, ensure_ascii=False, indent=2))
    elif args.check or not args.build:
        print("\n".join(problems) if problems else "索引检查通过：批次清单、报告与冻结都在")
        if not args.build and not data["batches"]:
            print("工作区里还没有批次")
    if args.build:
        print("\n".join(problems) if problems else "索引检查通过")
    return 0 if not problems else 2


if __name__ == "__main__":
    raise SystemExit(main())
