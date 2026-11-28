# -*- coding: utf-8 -*-
"""题库闸门：每年一份 paper.xml，总分 100，空分合计与题分一致，配图有文件与审计记录。

用法：python bank_check.py --bank 工作区/题库
退出码：0 通过；2 有阻断项（缺年、分值不平、配图缺文件或缺审计记录、题干提到图却没有图）。
答案缺口不算阻断，但必须在 source.json 的 answers_missing 里登记，否则阻断。
配图缺口同理：在 source.json 的 figure_waivers 里按题号登记已知缺口，否则阻断。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import workspace as ws  # noqa: E402
from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from lxml import etree  # noqa: E402

from common import SCHEMA_DIR, sha256_file  # noqa: E402
from validate_xml import validate_one  # noqa: E402

# 题干里出现这些说法，说明这道题明确引用图/表；没有绑定图就按缺口处理。
# 分两档：硬引用（如图、下图、如下表）阻断；软提法（曲线、装置、流程）只提示，
# 避免把「生产装置」这类普通名词误判成图。
FIGURE_HARD = re.compile(r"如图|下图|上图|图中|图示|见图|附图|如下表|下表|曲线图|流程图|示意图|装置图|图\s*[0-9一二三四五六七八九十]")
FIGURE_SOFT = re.compile(r"曲线|表格|装置|流程")
# 表格已经内联成正文（`表格｜…` 或 `A | B | C`）时，题干提「表」不算缺图
TABLE_INLINE = re.compile(r"表格｜|\S\s*\|\s*\S")


def _norm_path(p: str) -> str:
    return p.replace("\\", "/").strip().lstrip("./")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bank", default="", help="题库目录，默认 工作区/题库")
    ap.add_argument("--years", default="", help="只查这些年份，逗号分隔；默认查全部子目录")
    ap.add_argument("--full", type=float, default=100.0,
                    help="该卷种满分（默认 100；语数英等 150 分卷用 --full 150）")
    ap.add_argument("--source-dir", default="",
                    help="用户提供的真题源目录，用于覆盖检查；也可用 EXAM_BANK_SOURCE 指定")
    args = ap.parse_args()
    bank = ws.resolve_bank(args.bank or None)
    if bank is None or not bank.is_dir():
        raise SystemExit(f"题库目录不存在，用 --bank 指定（默认 工作区/题库）：{args.bank or ws.bank_dir()}")

    years = ([y.strip() for y in args.years.split(",") if y.strip()] if args.years
             else sorted(p.name for p in bank.iterdir()
                         if p.is_dir() and not p.name.startswith(("_", "."))))
    blocking: list[str] = []
    warn: list[str] = []
    rows = []

    # 覆盖检查：题库要覆盖用户给的真题源的每一年；没给源目录就跳过
    src_raw = args.source_dir or os.environ.get("EXAM_BANK_SOURCE") or ""
    src_dir = Path(src_raw) if src_raw else None
    if src_dir is not None and not src_dir.is_absolute():
        src_dir = (Path.cwd() / src_dir).resolve()
    want_years: list[str] = []
    if src_dir is None:
        warn.append("没给 --source-dir（或 EXAM_BANK_SOURCE），跳过题库覆盖检查")
    elif not src_dir.is_dir():
        warn.append(f"真题源目录不存在：{src_dir}，跳过覆盖检查")
    else:
        want_years = sorted({m.group(1) for p in src_dir.glob("*")
                             if p.suffix.lower() in (".docx", ".pdf", ".doc")
                             for m in [re.search(r"(20\d\d)", p.name)] if m})
    if want_years:
        missing_years = [y for y in want_years if y not in years]
        if missing_years:
            blocking.append(
                f"题库缺 {len(missing_years)} 个年份：{missing_years}（真题源 {src_dir} 里有，"
                f"题库里没有；把该年建完或说明为什么不做）")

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
        if abs(full - args.full) > 1e-6:
            blocking.append(f"{year}: 卷面满分 {full:g}，应为 {args.full:g}（可用 --full 指定）")
        if abs(q_sum - full) > 1e-6:
            blocking.append(f"{year}: 题分合计 {q_sum:g} != 满分 {full:g}")
        blanks = 0
        placeholders: list[str] = []
        caption_answers: list[str] = []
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
            if not has_fig and FIGURE_HARD.search(qtext) and not TABLE_INLINE.search(qtext):
                missing_fig.append(str(q.get("no")))
            elif not has_fig and FIGURE_SOFT.search(qtext) and not TABLE_INLINE.search(qtext):
                soft_fig.append(str(q.get("no")))
            bsum = sum(float(b.get("points")) for b in q.findall("blank"))
            if abs(bsum - float(q.get("points"))) > 1e-6:
                blocking.append(f"{year} 第{q.get('no')}题: 空分合计 {bsum:g} != 题分 {q.get('points')}")
            # P0：小问必须切开，每个空挂到小问
            subs = {s.get("no") for s in q.findall("sub")}
            if not subs:
                blocking.append(f"{year} 第{q.get('no')}题: 没有 sub，小问未与题干分离")
            marks = re.findall(r"（[1-9]）", q.findtext("stem") or "")
            if len(marks) >= 2:
                blocking.append(f"{year} 第{q.get('no')}题: stem 里还有 {len(marks)} 个小问标记")
            for b in q.findall("blank"):
                blanks += 1
                ans = (b.findtext("answer") or "").strip()
                s = (b.get("sub") or "").strip()
                if not s:
                    blocking.append(f"{year} {b.get('id')}: 缺 sub")
                elif s not in subs:
                    blocking.append(f"{year} {b.get('id')}: sub={s} 不存在")
                aimg_raw = (b.findtext("answerImage") or "").strip()
                if aimg_raw and not (d / aimg_raw).is_file():
                    blocking.append(f"{year} {b.get('id')}: 答案图不存在（{aimg_raw}）")
                if not ans or "【待补】" in ans or "无官方答案" in ans:
                    # 答案以对象图给出也算有答案，但图必须真的在库里
                    aimg = (b.findtext("answerImage") or "").strip()
                    if aimg and (d / aimg).is_file():
                        pass
                    else:
                        placeholders.append(b.get("id"))
                if not (b.get("topic") or "").strip():
                    blocking.append(f"{year} {b.get('id')}: 缺 topic")
                # 答案不能是图片的文字说明：应挂 answerImage，或改写成可渲染的公式
                _a = (b.findtext("answer") or "").strip()
                if not aimg_raw and re.search(
                        r"表示式为：|曲线示意|（见答案图）|见下图|↑↓|轨道表示式|结构式|示意图|装置图|结构简式为图", _a):
                    caption_answers.append(b.get("id"))
        # 入库终检：模型必须按题重做一遍并留下 self_check，否则闸门不放行
        sc = source_data.get("self_check") or {}
        if not sc or not (sc.get("checked_blanks") or sc.get("notes")):
            blocking.append(f"{year}: source.json 缺 self_check（模型按题重做一遍的记录）")
        else:
            checked = int(sc.get("checked_blanks") or 0)
            if blanks and checked < blanks:
                blocking.append(f"{year}: self_check 只核了 {checked}/{blanks} 个空")

        if placeholders:
            declared: list[str] = list(source_data.get("answers_missing") or [])
            undeclared = [b for b in placeholders if b not in declared]
            if undeclared:
                blocking.append(f"{year}: {len(undeclared)} 个空没有答案且未在 source.json 登记"
                                f"（{undeclared[:4]}）")
            else:
                warn.append(f"{year}: {len(placeholders)} 个空答案待补（已在 source.json 登记）")

        if caption_answers:
            waivers = source_data.get("answer_text_waivers") or {}
            if isinstance(waivers, list):
                waivers = {str(x): "已登记" for x in waivers}
            unwaived = [b for b in caption_answers if b not in waivers]
            if unwaived:
                blocking.append(f"{year}: {len(unwaived)} 个空的答案写成了图片的文字说明，应挂 answerImage "
                                f"或改写成公式（{unwaived[:4]}）")
            else:
                warn.append(f"{year}: {len(caption_answers)} 个空的答案文字说明已在 answer_text_waivers 登记")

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

        # 图 → 小问的归属：refs 里记下每个图是从哪挂上来的（question / sub / blank）
        refs: list[str] = []
        ref_owner: dict[str, str] = {}
        blank_bound: set[str] = set()   # 挂在具体空上的图：模型已明确绑定，不再按小问文字判
        for q in qs:
            no = q.get("no")
            for group in [q.get("figure") or ""]:
                for x in [y.strip() for y in group.split(";") if y.strip()]:
                    refs.append(x)
                    ref_owner.setdefault(x, f"{no}")
            for s in q.findall("sub"):
                for x in [y.strip() for y in (s.get("figure") or "").split(";") if y.strip()]:
                    refs.append(x)
                    ref_owner[x] = f"{no}({s.get('no')})"
            for b in q.findall("blank"):
                for x in [y.strip() for y in (b.get("figure") or "").split(";") if y.strip()]:
                    refs.append(x)
                    ref_owner[x] = f"{no}({b.get('sub') or '1'})"
                    blank_bound.add(x)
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
                # 每张图必须记 order（出现顺序），否则下游配题只能靠模型猜多图先后
                no_order = [r for r in refs if r in recs and "order" not in recs[r]]
                if no_order:
                    blocking.append(f"{year}: {len(no_order)} 张图缺 order（{no_order[:3]}）")
                # 同一小问引用多张图时，sub@figure 的先后必须与 order 一致
                bad_order = []
                for q in qs:
                    for sub in q.findall("sub"):
                        lst = [x.strip() for x in (sub.get("figure") or "").split(";") if x.strip()]
                        if len(lst) < 2:
                            continue
                        orders = [recs[x].get("order") for x in lst if x in recs and "order" in recs[x]]
                        if len(orders) == len(lst) and orders != sorted(orders):
                            bad_order.append(f"{q.get('no')}({sub.get('no')}):{'/'.join(lst)}")
                if bad_order:
                    blocking.append(f"{year}: {len(bad_order)} 处 sub@figure 的多图顺序与 figures.json 的 order 不一致"
                                    f"（{bad_order[:3]}）")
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
                # 每张图都要有 caption，说清这是什么图
                no_caption = [r for r in refs
                              if not (recs.get(r) or {}).get("caption", "").strip()]
                if no_caption:
                    blocking.append(f"{year}: {len(no_caption)} 张图缺 caption"
                                    f"（{no_caption[:3]}）")
                if bad_hash:
                    blocking.append(f"{year}: 配图哈希不符（{bad_hash[:3]}）")
                if bad_l3:
                    blocking.append(f"{year}: 配图 L3 未通过（{bad_l3[:3]}）")

                # P0：图必须说清属于哪一问。
                # 1) 挂在小问/空上的图，归属以 paper.xml 为准；
                # 2) 只挂在整题上的图，题里有多小问时必须能从 figures.json 的 sub 落到某一问；
                # 3) 落到的那一问，题面（小问文本+题干）要出现图/表/装置/曲线/流程/示意这类指涉。
                # 「图属于哪一问」的判据：小问/题干里得能看出它在说图或操作/流程，
                # 常见的隐式指涉有「下列操作」「操作顺序」「装置」「曲线」「表格」「示意」等。
                FIGWORD = re.compile(r"图|表|装置|曲线|流程|示意|操作|下列|路线|结构|如下|工艺|设备")
                subs_of = {q.get("no"): {s.get("no"): (s.text or "") for s in q.findall("sub")}
                           for q in qs}
                stems_of = {q.get("no"): (q.findtext("stem") or "") for q in qs}
                waivers = source_data.get("figure_sub_waivers") or {}
                if isinstance(waivers, list):
                    waivers = {str(x): "已登记" for x in waivers}
                no_sub, no_ref = [], []
                for r in refs:
                    rec = recs.get(r) or {}
                    if r in blank_bound:
                        continue   # 已明确挂到某个空，归属清楚
                    owner = ref_owner.get(r, "")
                    sub = ""
                    if "(" in owner:
                        sub = owner.split("(", 1)[1].rstrip(")")
                    if not sub:
                        sub = str(rec.get("sub") or "").strip()
                    qno = (rec.get("question") or owner.split("(", 1)[0]).strip()
                    subs = subs_of.get(qno, {})
                    if len(subs) >= 2:
                        stem = stems_of.get(qno, "")
                        if not sub and FIGWORD.search(stem):
                            continue   # 挂在题干共用材料上，合法
                        # 图挂在整题上、而题干自己提到图/表 → 属于共用材料，合法
                        if FIGWORD.search(stem):
                            continue
                        if not sub or sub not in subs:
                            if r not in waivers:
                                no_sub.append(f"{r}→{owner or qno}")
                            continue
                        if not FIGWORD.search(subs.get(sub, "")) and r not in waivers:
                            no_ref.append(f"{r}→{qno}({sub})")
                if no_sub:
                    blocking.append(f"{year}: {len(no_sub)} 张图没落到具体小问"
                                    f"（{no_sub[:3]}）；多小问的题必须写 sub@figure 或在 figures.json 里填 sub")
                if no_ref:
                    blocking.append(f"{year}: {len(no_ref)} 张图挂的小问题面没有指涉图/表"
                                    f"（{no_ref[:3]}）；确认归属或登记 figure_sub_waivers")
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

        # 小问在问「下列说法/原因有」或答案是 AB 型多选时，必须有 A–D 选项
        try:
            from check_options import check_paper as _check_options
            for _e in _check_options(paper):
                blocking.append(f"{year}: {_e}")
        except ImportError:
            pass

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
