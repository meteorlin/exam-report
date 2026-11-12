# -*- coding: utf-8 -*-
"""题库闸门：每年一份 paper.xml，总分 100，空分合计与题分一致，配图有文件与审计记录。

用法：python bank_check.py --bank bank
退出码：0 通过；2 有阻断项（缺年、分值不平、配图缺文件或缺审计记录、题干提到图却没有图）。
答案缺口不算阻断，但必须在 source.json 的 answers_missing 里登记，否则阻断。
配图缺口同理：在 source.json 的 figure_waivers 里按题号登记已知缺口，否则阻断。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from common import SCHEMA_DIR, sha256_file  # noqa: E402
from validate_xml import validate_one  # noqa: E402

# 题干里出现这些说法，说明这道题明确引用图/表；没有绑定图就按缺口处理。
# 分两档：硬引用（如图、下图、如下表）阻断；软提法（曲线、装置、流程）只提示，
# 避免把「生产装置」这类普通名词误判成图。
FIGURE_HARD = re.compile(r"如图|下图|上图|图中|图示|见图|附图|如下表|下表|曲线图|流程图|示意图|装置图|图\s*[0-9一二三四五六七八九十]")
FIGURE_SOFT = re.compile(r"曲线|表格|装置|流程")


def _norm_path(p: str) -> str:
    return p.replace("\\", "/").strip().lstrip("./")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bank", default="bank")
    ap.add_argument("--years", default="", help="只查这些年份，逗号分隔；默认查全部子目录")
    args = ap.parse_args()
    bank = Path(args.bank)
    if not bank.is_absolute():
        bank = (Path.cwd() / bank).resolve()
    if not bank.is_dir():
        raise SystemExit(f"题库目录不存在: {bank}")

    years = ([y.strip() for y in args.years.split(",") if y.strip()] if args.years
             else sorted(p.name for p in bank.iterdir() if p.is_dir() and not p.name.startswith("_")))
    blocking: list[str] = []
    warn: list[str] = []
    rows = []

    for year in years:
        d = bank / year
        paper = d / "paper.xml"
        if not paper.is_file():
            blocking.append(f"{year}: 缺 paper.xml")
            continue
        errs = validate_one(paper, SCHEMA_DIR)
        if errs:
            blocking += [f"{year}: {e}" for e in errs[:3]]
            continue
        root = etree.parse(str(paper)).getroot()
        source_data: dict = {}
        src = d / "source.json"
        if src.is_file():
            try:
                source_data = json.loads(src.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                source_data = {}
        full = float(root.find("meta").get("full"))
        qs = root.findall("items/question")
        q_sum = sum(float(q.get("points")) for q in qs)
        if abs(full - 100) > 1e-6:
            blocking.append(f"{year}: 卷面满分 {full:g}，应为 100")
        if abs(q_sum - full) > 1e-6:
            blocking.append(f"{year}: 题分合计 {q_sum:g} != 满分 {full:g}")
        blanks = 0
        placeholders: list[str] = []
        missing_fig: list[str] = []
        soft_fig: list[str] = []
        for q in qs:
            qtext = " ".join(
                [q.findtext("stem") or ""]
                + [o.text or "" for o in q.findall("option")]
                + [b.get("prompt") or "" for b in q.findall("blank")]
            )
            has_fig = bool((q.get("figure") or "").strip()) or any(
                (b.get("figure") or "").strip() for b in q.findall("blank"))
            if not has_fig and FIGURE_HARD.search(qtext):
                missing_fig.append(str(q.get("no")))
            elif not has_fig and FIGURE_SOFT.search(qtext):
                soft_fig.append(str(q.get("no")))
            bsum = sum(float(b.get("points")) for b in q.findall("blank"))
            if abs(bsum - float(q.get("points"))) > 1e-6:
                blocking.append(f"{year} 第{q.get('no')}题: 空分合计 {bsum:g} != 题分 {q.get('points')}")
            for b in q.findall("blank"):
                blanks += 1
                ans = (b.findtext("answer") or "").strip()
                if not ans or "无官方答案" in ans or "原卷答案以图片" in ans:
                    placeholders.append(b.get("id"))
                if not (b.get("topic") or "").strip():
                    blocking.append(f"{year} {b.get('id')}: 缺 topic")
        if placeholders:
            declared: list[str] = list(source_data.get("answers_missing") or [])
            undeclared = [b for b in placeholders if b not in declared]
            if undeclared:
                blocking.append(f"{year}: {len(undeclared)} 个空没有答案且未在 source.json 登记"
                                f"（{undeclared[:4]}）")
            else:
                warn.append(f"{year}: {len(placeholders)} 个空答案待补（已在 source.json 登记）")

        if missing_fig:
            waivers = source_data.get("figure_waivers") or {}
            if isinstance(waivers, list):
                waivers = {str(x): "已登记豁免" for x in waivers}
            unwaived = [q for q in missing_fig if q not in waivers]
            if unwaived:
                blocking.append(
                    f"{year}: 第 {'、'.join(unwaived)} 题题干提到图/表但没有配图，"
                    "且未在 source.json 的 figure_waivers 登记")
            else:
                warn.append(f"{year}: {len(missing_fig)} 道题的配图缺口已在 figure_waivers 登记")

        if soft_fig:
            warn.append(f"{year}: 第 {'、'.join(soft_fig)} 题提到曲线/表格/装置/流程但没有配图，"
                        "确认题干能否脱离图表使用")

        refs: list[str] = []
        for q in qs:
            for group in [q.get("figure") or ""] + [b.get("figure") or "" for b in q.findall("blank")]:
                refs += [x.strip() for x in group.split(";") if x.strip()]
        manifest = d / "figures.json"
        n_fig, unbound = 0, 0
        if refs:
            if not manifest.is_file():
                blocking.append(f"{year}: 引用了配图但没有 figures.json")
            else:
                data = json.loads(manifest.read_text(encoding="utf-8"))
                recs = {r.get("file"): r for r in data.get("figures", [])}
                unbound = int(data.get("unbound") or 0)
                n_fig = len(recs)
                miss = [r for r in refs if r not in recs]
                if miss:
                    blocking.append(f"{year}: {len(miss)} 张配图没有审计记录（{miss[:3]}）")
                bad_file, bad_hash, bad_l3 = [], [], []
                for r in refs:
                    rec = recs.get(r)
                    if not rec:
                        continue
                    f = d / r
                    if not f.is_file():
                        bad_file.append(r)
                        continue
                    if rec.get("sha256") != sha256_file(f):
                        bad_hash.append(r)
                    l3 = rec.get("l3") or {}
                    if l3.get("status") != "pass" or not l3.get("checks"):
                        bad_l3.append(r)
                if bad_file:
                    blocking.append(f"{year}: 配图文件缺失（{bad_file[:3]}）")
                if bad_hash:
                    blocking.append(f"{year}: 配图哈希不符（{bad_hash[:3]}）")
                if bad_l3:
                    blocking.append(f"{year}: 配图 L3 未通过（{bad_l3[:3]}）")
                script_reviewed = [r for r in refs
                                   if (recs.get(r, {}).get("l3") or {}).get("reviewer") != "human"]
                if script_reviewed:
                    warn.append(f"{year}: {len(script_reviewed)} 张配图未经人工回看"
                                "（l3.reviewer 不是 human），建议逐张确认后改为 human")
        else:
            warn.append(f"{year}: 未绑定任何配图")
        if unbound:
            warn.append(f"{year}: {unbound} 张候选图未绑定，需逐页人工确认（答案区图或锚点匹配不上的表格图）")
        meta_src = _norm_path(root.find("meta").get("source") or "")
        paper_src = _norm_path(str(source_data.get("paper") or ""))
        if meta_src and paper_src and meta_src != paper_src:
            warn.append(f"{year}: meta@source 与 source.json.paper 不一致"
                        f"（{meta_src} vs {paper_src}），请统一为同一份源")
        rows.append((year, len(qs), blanks, n_fig, len(placeholders), unbound))

    print(f"{'年份':<6}{'题数':>4}{'空数':>5}{'配图':>5}{'答案待补':>7}{'未绑定图':>7}")
    for r in rows:
        print(f"{r[0]:<6}{r[1]:>4}{r[2]:>5}{r[3]:>5}{r[4]:>7}{r[5]:>7}")
    for w in warn:
        print(f"[提示] {w}")
    for b in blocking:
        print(f"[阻断] {b}", file=sys.stderr)
    print("结论：" + ("未通过" if blocking else "通过"))
    return 2 if blocking else 0


if __name__ == "__main__":
    raise SystemExit(main())
