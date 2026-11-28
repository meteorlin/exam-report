"""知识点：以工作区维护的考点枚举表为本体，另外派生跨批次的失分统计。

知识点本体是 `工作区/知识点/考点枚举表.csv`：

```text
编号,名称,上级考点,首次出现的试卷,卷种或教材版本,备注
T01,合金与材料成分,化学与生活,2025年广东高考化学,广东卷,传统文化素材中的材料分类
```

这张表是用户资产，跨批次长期维护、只增不改；新卷子带进新考点时追加行，已有一行不改。
脚本负责把它变成可读的知识点树，并把各批次的失分挂到考点上；统计部分随时可重建。

```bash
python skill/scripts/knowledge.py --sync          # 由 CSV 生成 知识点.md（只读表，不改它）
python skill/scripts/knowledge.py --build         # sync + 统计.md（跨批次失分与典型错因）
python skill/scripts/knowledge.py --check         # 表状态、覆盖情况、哪些 topic 还没进表
python skill/scripts/knowledge.py --add-missing   # 把批次/题库里用到的未登记 topic 追加进表
python skill/scripts/knowledge.py --init          # 表不存在时写一份只有表头的模板
```
"""
from __future__ import annotations

import argparse
import csv
import hashlib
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
from common import load_topic_table, now_iso, read_json, resolve_topics, sha256_file, write_json  # noqa: E402

COLUMNS = ["编号", "名称", "上级考点", "首次出现的试卷", "卷种或教材版本", "备注"]
TEMPLATE = "编号,名称,上级考点,首次出现的试卷,卷种或教材版本,备注\n"
MAX_CAUSE_SAMPLES = 8


def _short(text: str, limit: int = 90) -> str:
    s = re.sub(r"\s+", " ", (text or "")).strip()
    return s if len(s) <= limit else s[:limit] + "…"


def table_path(explicit: str = "", base: Path | None = None) -> Path:
    """考点枚举表：显式 > EXAM_TOPICS > 工作区知识点目录 > 项目根散放 CSV。"""
    for cand in (explicit, os.environ.get("EXAM_TOPICS"), ws.topics_path(base)):
        if cand and Path(cand).is_file():
            return Path(cand).resolve()
    found = resolve_topics(None, None)
    return Path(found).resolve() if found else ws.topics_path(base)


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


def build(batch_filter: str = "", bank_override: str = "", topics_override: str = "") -> dict:
    base = ws.root()
    bank = ws.resolve_bank(bank_override or None, base)
    batches = ws.list_batches(base)
    if batch_filter:
        batches = [b for b in batches if b.name == batch_filter or b.name.startswith(batch_filter)]

    path = table_path(topics_override, base)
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

    return {
        "version": 2,
        "generated_at": now_iso(),
        "workspace": str(base),
        "bank": str(bank) if bank else "",
        "topics_table": str(path) if path.is_file() else "",
        "topics_table_sha256": sha256_file(path) if path.is_file() else "",
        "batches": [b.name for b in batches],
        "unmapped": sorted(unmapped),
        "topics": topics,
        "blocks": blocks,
    }


def write_outputs(data: dict) -> dict:
    d = ws.knowledge_dir()
    d.mkdir(parents=True, exist_ok=True)
    old_blocks: set[str] = set()
    if (d / "knowledge.json").is_file():
        try:
            old_blocks = set((read_json(d / "knowledge.json").get("blocks") or {}).keys())
        except Exception:  # noqa: BLE001
            old_blocks = set()
    write_json(d / "knowledge.json", data)
    for name in old_blocks - set(data["blocks"]):
        stale = d / f"{ws.slug(name, '未分类板块')}.md"
        if stale.is_file():
            stale.unlink()

    # 1) 知识点.md：以考点枚举表为主的树，统计只作附注
    lines = ["# 知识点", "",
             f"生成时间：{data['generated_at']}",
             f"考点枚举表：`{Path(data['topics_table']).name if data['topics_table'] else '未提供'}`"
             f"（{len(data['topics'])} 个考点，{len(data['blocks'])} 个板块）",
             "", "## 板块与考点", ""]
    for block, b in sorted(data["blocks"].items(), key=lambda kv: (-len(kv[1]["topics"]), kv[0])):
        lines += [f"### {block}", ""]
        for code in b["topics"]:
            t = data["topics"][code]
            bits = [f"{code} {t['name']}"]
            if t["first_paper"]:
                bits.append(f"首见 {t['first_paper']}")
            if t["note"]:
                bits.append(_short(t["note"], 60))
            lines.append("1. " + "；".join(bits))
        lines.append("")
    if data["unmapped"]:
        lines += ["## 未进表的考点", "",
                  "下面这些 topic 出现在题库或批次里，但考点枚举表没有登记，"
                  "跑 `knowledge.py --add-missing` 可以追加：", ""]
        lines += [f"1. {x}" for x in data["unmapped"]]
        lines.append("")
    (d / "知识点.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    # 2) 统计.md：跨批次失分与典型错因，随时可重建
    stats = ["# 考点统计（由批次现算）", "",
             f"生成时间：{data['generated_at']}",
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
    stats += ["", "每个板块的短板与练法见同目录下的 `<板块>.md`。"]
    (d / "统计.md").write_text("\n".join(stats) + "\n", encoding="utf-8")

    for name, b in data["blocks"].items():
        out = [f"# {name}", "",
               f"覆盖 {b['full']:g} 分，失分 {b['lost']:g} 分"
               + (f"，得分率 {b['rate']:.0%}" if b["rate"] is not None else ""), "",
               "## 考点", ""]
        for code in b["topics"]:
            t = data["topics"][code]
            rate = f"，得分率 {t['rate']:.0%}" if t["rate"] is not None else ""
            out.append(f"1. {code} {t['name']}：题库 {len(t['bank'])} 题，"
                       f"失分 {t['lost']:g}{rate}")
        weak = [c for c in b["clusters"] if c["lost"] > 0]
        if weak:
            out += ["", "## 常见短板", ""]
            for i, c in enumerate(sorted(weak, key=lambda x: -x["lost"]), 1):
                out.append(f"{i}. {c['name']}：{c['students']} 名学生，合计失 {c['lost']:g} 分"
                           + (f"；练法：{_short(c['advice'], 80)}" if c.get("advice") else ""))
        samples = [c for code in b["topics"] for c in data["topics"][code]["causes"]]
        if samples:
            out += ["", "## 典型错因", ""]
            for i, s in enumerate(samples[:MAX_CAUSE_SAMPLES * 2], 1):
                out.append(f"{i}. {s['batch']}·{s['student']}·{s['blank']}：{_short(s['cause'])}")
        (d / f"{ws.slug(name, '未分类板块')}.md").write_text("\n".join(out) + "\n", encoding="utf-8")

    return {"knowledge": str(d / "知识点.md"), "stats": str(d / "统计.md"),
            "json": str(d / "knowledge.json"),
            "topics": len(data["topics"]), "blocks": len(data["blocks"]),
            "unmapped": len(data["unmapped"])}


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
    ap = argparse.ArgumentParser(description="知识点：考点枚举表 + 跨批次统计")
    ap.add_argument("--sync", action="store_true", help="只由考点枚举表生成知识点.md")
    ap.add_argument("--build", action="store_true", help="生成知识点.md、统计.md 与 knowledge.json")
    ap.add_argument("--check", action="store_true", help="表状态与覆盖情况")
    ap.add_argument("--init", action="store_true", help="表不存在时写一份表头模板")
    ap.add_argument("--add-missing", action="store_true", help="把未登记的 topic 追加进表")
    ap.add_argument("--batch", default="", help="只汇总某个批次")
    ap.add_argument("--bank", default="", help="题库目录，默认 工作区/题库")
    ap.add_argument("--topics", default="", help="考点枚举表 CSV，默认 工作区/知识点/考点枚举表.csv")
    ap.add_argument("--json", action="store_true", help="打印机器可读结果")
    args = ap.parse_args()

    path = table_path(args.topics)
    if args.init:
        if path.is_file():
            print(f"[已存在] {path}")
            return 0
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(TEMPLATE, encoding="utf-8-sig")
        print(f"[初始化] {path}")
        return 0

    data = build(args.batch, args.bank, args.topics)

    if args.add_missing:
        added = add_missing(path, data)
        print(f"[追加] {len(added)} 个考点 → {path}")
        for k in added[:10]:
            print("  +", k)
        data = build(args.batch, args.bank, args.topics)

    if args.check or not (args.sync or args.build):
        info = {
            "table": str(path), "table_exists": path.is_file(),
            "rows": len(read_table(path)),
            "blocks": len({r["上级考点"] for r in read_table(path)}),
            "batch_topics": len(data["topics"]),
            "unmapped": data["unmapped"],
            "knowledge_md": str(ws.knowledge_dir() / "知识点.md"),
            "stats_md": str(ws.knowledge_dir() / "统计.md"),
            "existing": (ws.knowledge_dir() / "knowledge.json").is_file(),
        }
        print(json.dumps(info, ensure_ascii=False, indent=2) if args.json else
              f"考点枚举表：{path}（{info['rows']} 行，{info['blocks']} 个板块）\n"
              f"批次/题库用到的考点：{info['batch_topics']}，未进表：{len(data['unmapped'])}"
              + (f"（{'、'.join(data['unmapped'][:6])}）" if data["unmapped"] else ""))
        return 0 if path.is_file() else 3

    out = write_outputs(data)
    print(json.dumps(out, ensure_ascii=False, indent=2) if args.json else
          f"知识点 {out['knowledge']}\n统计 {out['stats']}\n"
          f"考点 {out['topics']}，板块 {out['blocks']}，未进表 {out['unmapped']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
