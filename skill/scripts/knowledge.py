"""知识点：以学科考点枚举表为本体，派生学科级知识树与跨批次统计，并按批次写本批知识点。

知识点本体是 `工作区/学科/<学科>/考点枚举表.csv`：

```text
编号,名称,上级考点,首次出现的试卷,卷种或教材版本,备注
T01,某考点,某板块,2025年某卷,某版本,这条考点的适用范围或备注
```

这张表是用户资产，跨批次长期维护、只增不改；新卷子带进新考点时追加行，已有一行不改。
脚本由它生成学科级 `考点树.md`（只读表，不含批次数据），把各批次失分并成 `跨批次统计.md`；
带 `--batch` 时，再在本批 `04-analysis/知识点.md` 写这一批的考点覆盖、短板与错因。

```bash
python skill/scripts/knowledge.py --sync          # 由 CSV 生成 考点树.md（只读表，不改它）
python skill/scripts/knowledge.py --build         # 学科级：考点树.md、跨批次统计.md、knowledge.json
python skill/scripts/knowledge.py --build --batch <卷面标识>   # 另写本批 04-analysis/知识点.md
python skill/scripts/knowledge.py --check         # 表状态、覆盖情况、哪些 topic 还没进表
python skill/scripts/knowledge.py --add-missing   # 把批次/题库里用到的未登记 topic 追加进表
python skill/scripts/knowledge.py --init          # 表不存在时写一份只有表头的模板
```
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from lxml import etree  # noqa: E402

import workspace as ws  # noqa: E402
from common import find_batch_dir, now_iso, read_json, sha256_file, write_json  # noqa: E402

COLUMNS = ["编号", "名称", "上级考点", "首次出现的试卷", "卷种或教材版本", "备注"]
TEMPLATE = "编号,名称,上级考点,首次出现的试卷,卷种或教材版本,备注\n"
MAX_CAUSE_SAMPLES = 8


def _short(text: str, limit: int = 90) -> str:
    s = re.sub(r"\s+", " ", (text or "")).strip()
    return s if len(s) <= limit else s[:limit] + "…"


def table_path(explicit: str = "", base: Path | None = None, subject: str = "") -> Path:
    """考点枚举表：显式 > EXAM_TOPICS > 学科目录 > 工作区唯一表/旧版表。"""
    for cand in (explicit, os.environ.get("EXAM_TOPICS")):
        if cand and Path(cand).is_file():
            return Path(cand).resolve()
    found = ws.find_topics(subject, base)
    return Path(found).resolve() if found else ws.topics_path(subject, base)


def read_table(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8-sig")
    rows = []
    for r in csv.DictReader(text.splitlines()):
        code = (r.get("编号") or "").strip()
        if not code:
            continue
        rows.append({c: (r.get(c) or "").strip() for c in COLUMNS})
    return rows


def write_table(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in COLUMNS})


def scan_bank(bank: Path | None) -> dict:
    """题库覆盖：考点 → [{year, question, blanks}]。"""
    out: dict[str, list[dict]] = {}
    if not bank or not Path(bank).is_dir():
        return out
    for paper in sorted(Path(bank).glob("*/paper.xml")):
        year = paper.parent.name
        try:
            root = etree.parse(str(paper)).getroot()
        except Exception:  # noqa: BLE001
            continue
        for q in root.findall("items/question"):
            per_topic: dict[str, list[str]] = {}
            for b in q.findall("blank"):
                per_topic.setdefault(b.get("topic") or "T??", []).append(b.get("id") or "")
            for topic, blanks in per_topic.items():
                out.setdefault(topic, []).append(
                    {"year": year, "question": q.get("no") or "", "blanks": blanks})
    return out


def scan_batches(batches: list[Path]) -> tuple[dict, dict]:
    """批次表现：考点 → 得分与错因；聚类 → 涉及的考点。"""
    topics: dict[str, dict] = {}
    clusters: dict[str, list[dict]] = {}
    for batch in batches:
        scores_path = batch / "03-score" / "scores.json"
        if scores_path.is_file():
            try:
                data = read_json(scores_path)
            except Exception:  # noqa: BLE001
                data = {}
            for student, sdata in (data.get("students") or {}).items():
                for bid, b in (sdata.get("blanks") or {}).items():
                    t = b.get("topic") or "T??"
                    row = topics.setdefault(t, {"full": 0.0, "got": 0.0, "blanks": 0,
                                                "wrong": 0, "batches": set(), "causes": []})
                    row["full"] += float(b.get("max") or 0)
                    row["got"] += float(b.get("got") or 0)
                    row["blanks"] += 1
                    row["batches"].add(batch.name)
                    if float(b.get("got") or 0) < float(b.get("max") or 0) - 1e-6:
                        row["wrong"] += 1
        for ap in sorted((batch / "04-analysis").glob("*/analysis.xml")):
            try:
                root = etree.parse(str(ap)).getroot()
            except Exception:  # noqa: BLE001
                continue
            for it in root.findall("items/item"):
                t = it.get("topic") or "T??"
                row = topics.setdefault(t, {"full": 0.0, "got": 0.0, "blanks": 0,
                                            "wrong": 0, "batches": set(), "causes": []})
                row["causes"].append({"batch": batch.name, "student": ap.parent.name,
                                      "blank": it.get("blank") or "", "cause": it.get("cause") or ""})
            for c in root.findall("items/cluster"):
                clusters.setdefault(c.get("name") or "未命名", []).append({
                    "batch": batch.name, "student": ap.parent.name,
                    "topics": [x.strip() for x in (c.get("topics") or "").split(";") if x.strip()],
                    "lost": float(c.get("lost") or 0), "advice": c.get("advice") or "",
                })
    for row in topics.values():
        row["batches"] = sorted(row["batches"])
    return topics, clusters


def lookup(table: dict[str, dict], key: str) -> dict:
    """按编号或按名称查表；查不到返回空。"""
    if key in table:
        return table[key]
    for row in table.values():
        if row.get("名称") == key:
            return row
    return {}


def build(batch_filter: str = "", bank_override: str = "",
          topics_override: str = "", subject: str = "") -> dict:
    base = ws.root()
    subj = ws.resolve_subject(subject, base)
    bank = ws.resolve_bank(bank_override or None, base)
    batches = ws.list_batches(base)
    if batch_filter:
        batches = [b for b in batches if b.name == batch_filter or b.name.startswith(batch_filter)]

    path = table_path(topics_override, base, subj)
    rows = read_table(path)
    table = {r["编号"]: r for r in rows}
    bank_map = scan_bank(bank)
    topic_rows, cluster_rows = scan_batches(batches)

    topics: dict[str, dict] = {}
    unmapped: set[str] = set()
    for key in sorted(set(table) | set(bank_map) | set(topic_rows)):
        info = lookup(table, key)
        if not info:
            unmapped.add(key)
        row = topic_rows.get(key) or {}
        causes = row.get("causes") or []
        seen, samples = set(), []
        for c in causes:
            text = _short(c["cause"], 80)
            if not text or text in seen:
                continue
            seen.add(text)
            samples.append({"batch": c["batch"], "student": c["student"],
                            "blank": c["blank"], "cause": c["cause"]})
            if len(samples) >= MAX_CAUSE_SAMPLES:
                break
        full = float(row.get("full") or 0)
        got = float(row.get("got") or 0)
        topics[info.get("编号") or key] = {
            "code": info.get("编号") or key,
            "name": info.get("名称") or key,
            # 有表时按「上级考点」归板块；没有登记就单独成块并标出来
            "block": info.get("上级考点") or "未登记板块",
            "first_paper": info.get("首次出现的试卷") or "",
            "version": info.get("卷种或教材版本") or "",
            "note": info.get("备注") or "",
            "mapped": bool(info),
            "bank": bank_map.get(key, []),
            "full": round(full, 2), "got": round(got, 2), "lost": round(full - got, 2),
            "rate": round(got / full, 3) if full else None,
            "wrong_blanks": int(row.get("wrong") or 0),
            "batches": row.get("batches") or [],
            "causes": samples,
        }

    blocks: dict[str, dict] = {}
    for key, t in topics.items():
        b = blocks.setdefault(t["block"], {"topics": [], "full": 0.0, "lost": 0.0,
                                           "bank_questions": 0, "clusters": []})
        b["topics"].append(key)
        b["full"] += t["full"]
        b["lost"] += t["lost"]
        b["bank_questions"] += len(t["bank"])

    for name, rows_ in cluster_rows.items():
        tops = {t for r in rows_ for t in r["topics"]}
        homes = {topics.get(t, {}).get("block") for t in tops} - {None, "未登记板块"}
        home = sorted(homes)[0] if homes else "未登记板块"
        b = blocks.setdefault(home, {"topics": [], "full": 0.0, "lost": 0.0,
                                     "bank_questions": 0, "clusters": []})
        if name not in [c["name"] for c in b["clusters"]]:
            b["clusters"].append({"name": name, "lost": round(sum(r["lost"] for r in rows_), 2),
                                  "students": len({r["student"] for r in rows_}),
                                  "advice": rows_[0].get("advice") or ""})
    for b in blocks.values():
        b["topics"] = sorted(set(b["topics"]))
        b["full"] = round(b["full"], 2)
        b["lost"] = round(b["lost"], 2)
        b["rate"] = round((b["full"] - b["lost"]) / b["full"], 3) if b["full"] else None

    students: set[str] = set()
    for batch in batches:
        scores_path = batch / "03-score" / "scores.json"
        if scores_path.is_file():
            try:
                students |= set((read_json(scores_path).get("students") or {}).keys())
            except Exception:  # noqa: BLE001
                pass

    return {
        "version": 2,
        "generated_at": now_iso(),
        "workspace": str(base),
        "subject": subj,
        "batch_filter": batch_filter,
        "bank": str(bank) if bank else "",
        "topics_table": str(path) if path.is_file() else "",
        "topics_table_sha256": sha256_file(path) if path.is_file() else "",
        "batches": [b.name for b in batches],
        "students": sorted(students),
        "unmapped": sorted(unmapped),
        "topics": topics,
        "blocks": blocks,
    }


def _knowledge_md(data: dict) -> list[str]:
    """学科级知识点树：只由考点枚举表生成，不混批次数据。"""
    mapped = [t for t in data["topics"].values() if t["mapped"]]
    active_blocks = [b for b in data["blocks"].values()
                     if any(data["topics"][c]["mapped"] for c in b["topics"])]
    lines = ["# 考点树", "",
             f"生成时间：{data['generated_at']}",
             f"学科：{data['subject']}",
             f"考点枚举表：`{Path(data['topics_table']).name if data['topics_table'] else '未提供'}`"
             f"（{len(mapped)} 个考点，{len(active_blocks)} 个板块）",
             "", "## 板块与考点", ""]
    for block, b in sorted(data["blocks"].items(), key=lambda kv: (-len(kv[1]["topics"]), kv[0])):
        codes = [c for c in b["topics"] if data["topics"][c]["mapped"]]
        if not codes:
            continue
        lines += [f"### {block}", ""]
        for code in codes:
            t = data["topics"][code]
            bits = [f"{code} {t['name']}"]
            if t["first_paper"]:
                bits.append(f"首见 {t['first_paper']}")
            if t["note"]:
                bits.append(_short(t["note"], 60))
            lines.append("1. " + "；".join(bits))
        lines.append("")
    return lines


def _stats_md(data: dict) -> list[str]:
    """学科级统计：跨批次的失分与典型错因，随时可重建。"""
    stats = ["# 考点统计（跨批次，由批次现算）", "",
             f"生成时间：{data['generated_at']}",
             f"学科：{data['subject']}",
             f"题库：{data['bank'] or '未建'}；批次：{'、'.join(data['batches']) or '无'}",
             "", "## 板块失分", "",
             "| 知识板块 | 考点 | 题库题数 | 覆盖分 | 失分 | 得分率 |",
             "| --- | --- | --- | --- | --- | --- |"]
    for name, b in sorted(data["blocks"].items(), key=lambda kv: -kv[1]["lost"]):
        rate = f"{b['rate']:.0%}" if b["rate"] is not None else "未测"
        stats.append(f"| {name} | {len(b['topics'])} | {b['bank_questions']} | "
                     f"{b['full']:g} | {b['lost']:g} | {rate} |")
    stats += ["", "## 考点明细", "",
              "| 考点 | 名称 | 板块 | 满分 | 失分 | 得分率 | 错空数 |",
              "| --- | --- | --- | --- | --- | --- | --- |"]
    for code, t in sorted(data["topics"].items(), key=lambda kv: -kv[1]["lost"]):
        rate = f"{t['rate']:.0%}" if t["rate"] is not None else "未测"
        stats.append(f"| {code} | {t['name']} | {t['block']} | {t['full']:g} | "
                     f"{t['lost']:g} | {rate} | {t['wrong_blanks']} |")
    causes = [c for t in data["topics"].values() for c in t["causes"]]
    if causes:
        stats += ["", "## 典型错因", ""]
        for i, c in enumerate(causes[:MAX_CAUSE_SAMPLES * 3], 1):
            stats.append(f"{i}. {c['batch']}·{c['student']}·{c['blank']}：{_short(c['cause'])}")
    if data["unmapped"]:
        stats += ["", "## 未进表的考点", "",
                  "下面这些 topic 出现在题库或批次里，但考点枚举表没有登记，"
                  "跑 `knowledge.py --add-missing --subject <学科>` 可以追加：", ""]
        stats += [f"1. {x}" for x in data["unmapped"]]
    stats.append("")
    return stats


def write_batch_md(batch: Path, data: dict) -> Path:
    """本批知识点：只写这一批的考点覆盖、短板与错因，留在批次目录内。"""
    out_dir = batch / "04-analysis"
    out_dir.mkdir(parents=True, exist_ok=True)
    lines = ["# 本批知识点与失分", "",
             f"批次：{'、'.join(data['batches']) or batch.name}",
             f"生成时间：{data['generated_at']}",
             f"学生：{'、'.join(data['students']) or '—'}",
             f"考点枚举表：`{Path(data['topics_table']).name if data['topics_table'] else '未提供'}`",
             "", "## 考点覆盖", "",
             "| 考点 | 名称 | 板块 | 满分 | 失分 | 得分率 | 错空数 |",
             "| --- | --- | --- | --- | --- | --- | --- |"]
    shown = [(c, t) for c, t in data["topics"].items()
             if t["mapped"] and (t["full"] > 0 or t["wrong_blanks"] > 0 or t["causes"])]
    for code, t in sorted(shown, key=lambda kv: -kv[1]["lost"]):
        rate = f"{t['rate']:.0%}" if t["rate"] is not None else "未测"
        lines.append(f"| {code} | {t['name']} | {t['block']} | {t['full']:g} | "
                     f"{t['lost']:g} | {rate} | {t['wrong_blanks']} |")
    clusters = [(b["topics"], c) for b in data["blocks"].values() for c in b["clusters"]]
    if clusters:
        lines += ["", "## 短板聚类", "",
                  "| 聚类 | 学生数 | 失分 | 练法 |",
                  "| --- | --- | --- | --- |"]
        for _, c in sorted(clusters, key=lambda x: -x[1]["lost"]):
            lines.append(f"| {c['name']} | {c['students']} | {c['lost']:g} | "
                         f"{_short(c.get('advice') or '', 60) or '—'} |")
    causes = [c for t in data["topics"].values() for c in t["causes"]]
    if causes:
        lines += ["", "## 典型错因", ""]
        for i, c in enumerate(causes[:MAX_CAUSE_SAMPLES * 2], 1):
            lines.append(f"{i}. {c['student']}·{c['blank']}：{_short(c['cause'])}")
    if data["unmapped"]:
        lines += ["", "## 未进表的考点", ""]
        lines += [f"1. {x}" for x in data["unmapped"]]
    lines.append("")
    out = out_dir / "知识点.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def write_outputs(data: dict, batch_md: dict | None = None) -> dict:
    """写学科级考点树/跨批次统计/索引；batch_md={path,data} 时另写本批知识点。"""
    d = ws.subject_dir(data["subject"])
    d.mkdir(parents=True, exist_ok=True)
    write_json(d / "knowledge.json", data)
    (d / "考点树.md").write_text("\n".join(_knowledge_md(data)), encoding="utf-8")
    (d / "跨批次统计.md").write_text("\n".join(_stats_md(data)), encoding="utf-8")
    out = {"knowledge": str(d / "考点树.md"), "stats": str(d / "跨批次统计.md"),
           "json": str(d / "knowledge.json"), "subject": data["subject"],
           "topics": len(data["topics"]), "blocks": len(data["blocks"]),
           "unmapped": len(data["unmapped"]), "batch": ""}
    if batch_md:
        out["batch"] = str(write_batch_md(Path(batch_md["path"]), batch_md["data"]))
    return out


def add_missing(path: Path, data: dict) -> list[str]:
    """把未登记的 topic 追加进表：只增不改，名称先填编号，板块留待补。"""
    rows = read_table(path)
    have = {r["编号"] for r in rows} | {r["名称"] for r in rows}
    added = []
    for key in data["unmapped"]:
        if key in have or key == "T??":
            continue
        rows.append({"编号": key, "名称": key, "上级考点": "待补",
                     "首次出现的试卷": "、".join(data["batches"]) or "",
                     "卷种或教材版本": "", "备注": "由 knowledge.py --add-missing 追加，请补名称与板块"})
        added.append(key)
    if added:
        write_table(path, rows)
    return added


def main() -> int:
    ap = argparse.ArgumentParser(description="知识点：学科考点枚举表 + 跨批次统计 + 本批知识点")
    ap.add_argument("--sync", action="store_true", help="由考点枚举表生成学科级 考点树.md")
    ap.add_argument("--build", action="store_true", help="生成学科级考点树、跨批次统计与 knowledge.json")
    ap.add_argument("--check", action="store_true", help="表状态与覆盖情况")
    ap.add_argument("--init", action="store_true", help="表不存在时写一份表头模板")
    ap.add_argument("--add-missing", action="store_true", help="把未登记的 topic 追加进表")
    ap.add_argument("--batch", default="", help="只取某个批次；同时写该批 04-analysis/知识点.md")
    ap.add_argument("--bank", default="", help="题库目录，默认 工作区/题库")
    ap.add_argument("--subject", default="", help="学科名，默认取工作区登记或 EXAM_SUBJECT")
    ap.add_argument("--topics", default="", help="考点枚举表 CSV，默认 工作区/学科/<学科>/考点枚举表.csv")
    ap.add_argument("--json", action="store_true", help="打印机器可读结果")
    args = ap.parse_args()

    base = ws.root()
    subject = ws.resolve_subject(args.subject, base)
    if args.init or args.sync or args.build or args.add_missing:
        ws.ensure_layout(base, subject)
    path = table_path(args.topics, base, subject)
    if args.init:
        if path.is_file():
            print(f"[已存在] {path}")
            return 0
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(TEMPLATE, encoding="utf-8-sig")
        print(f"[初始化] {path}")
        return 0

    data = build("", args.bank, args.topics, subject)
    batch_data = None
    batch_path = None
    if args.batch:
        batch_path = find_batch_dir(args.batch)
        batch_data = build(batch_path.name, args.bank, args.topics, subject)

    if args.add_missing:
        added = add_missing(path, data)
        print(f"[追加] {len(added)} 个考点 → {path}")
        for k in added[:10]:
            print("  +", k)
        data = build("", args.bank, args.topics, subject)
        if args.batch and batch_path:
            batch_data = build(batch_path.name, args.bank, args.topics, subject)

    if args.check or not (args.sync or args.build):
        d = ws.subject_dir(subject, base)
        info = {
            "subject": subject,
            "table": str(path), "table_exists": path.is_file(),
            "rows": len(read_table(path)),
            "blocks": len({r["上级考点"] for r in read_table(path)}),
            "batch_topics": len(data["topics"]),
            "unmapped": data["unmapped"],
            "knowledge_md": str(d / "考点树.md"),
            "stats_md": str(d / "跨批次统计.md"),
            "batch_md": (str(batch_path / "04-analysis" / "知识点.md")
                         if batch_path else ""),
            "existing": (d / "knowledge.json").is_file(),
        }
        print(json.dumps(info, ensure_ascii=False, indent=2) if args.json else
              f"学科：{subject}\n考点枚举表：{path}（{info['rows']} 行，{info['blocks']} 个板块）\n"
              f"批次/题库用到的考点：{info['batch_topics']}，未进表：{len(data['unmapped'])}"
              + (f"（{'、'.join(data['unmapped'][:6])}）" if data["unmapped"] else ""))
        return 0 if path.is_file() else 3

    out = write_outputs(data, batch_md={"path": str(batch_path), "data": batch_data}
                        if batch_path and batch_data else None)
    print(json.dumps(out, ensure_ascii=False, indent=2) if args.json else
          f"学科：{out['subject']}\n考点树 {out['knowledge']}\n跨批次统计 {out['stats']}\n"
          + (f"本批知识点 {out['batch']}\n" if out["batch"] else "")
          + f"考点 {out['topics']}，板块 {out['blocks']}，未进表 {out['unmapped']}")
    if subject == ws.DEFAULT_SUBJECT:
        print(f"[提示] 学科未指定，已放在 工作区/学科/{subject}/；"
              "用 --subject <学科>（如 化学）重跑可归到对应学科目录。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
