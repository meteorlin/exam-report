"""watchdog：两件事——阶段审计（一次性）与产物心跳（常驻）。

用法：

```bash
# 阶段审计：每一关都跑一遍，有偏差就退出码 2，并给出去哪一步改
python skill/scripts/watchdog.py --batch 工作区/批次/<卷面标识> --audit --stage 2

# 常驻心跳：产物缺失、冻结后被改动就报警，进程不自行退出
python skill/scripts/watchdog.py --batch 工作区/批次/<卷面标识> --interval 5
```

审计只看文件与规则，不看主链路的解释：输入有没有登记、卷面结构合不合分、
每页有没有两遍读数、复核是不是两遍比出来的、判分有没有在前、归因覆盖不覆盖错空、
报告是不是最后生成、定稿后有没有再动。每一条偏差都带一句「怎么改」。

退出码：0 无偏差；2 有偏差（按输出逐条纠正后重跑本脚本）。
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from lxml import etree  # noqa: E402

from common import (DATA_DIR, FIG_HINT, PROJECT_ROOT, SCHEMA_DIR, find_batch_dir,  # noqa: E402
                    now_iso, read_json, sha256_file)
import workspace as ws  # noqa: E402
from validate_xml import validate_one  # noqa: E402

REQUIRED = [
    "00-run.log",
    "01-paper/inputs.json",
    "01-paper/paper.xml",
    "03-score/scores.json",
    "05-report/report.xml",
]

STAGES = ["0b", "1", "2", "3", "4", "5", "6"]


def _resolve(rel: str, bases: list[Path]) -> Path | None:
    if not rel:
        return None
    p = Path(rel)
    if p.is_absolute():
        return p.resolve() if p.is_file() else None
    for b in bases:
        cand = b / p
        if cand.is_file():
            return cand.resolve()
    return None


def audit(run_dir: Path, upto: str = "6") -> list[dict]:
    devs: list[dict] = []

    def add(stage: str, rule: str, detail: str, fix: str, blocking: bool = True):
        devs.append({"stage": stage, "rule": rule, "detail": detail, "fix": fix,
                     "blocking": blocking})

    limits = STAGES[: STAGES.index(upto) + 1] if upto in STAGES else STAGES

    # 0b 输入登记
    inp = run_dir / "01-paper" / "inputs.json"
    if not inp.is_file():
        add("0b", "输入未登记", "缺 01-paper/inputs.json",
            "先跑 ingest.py --batch <卷面标识> --paper-source <卷面> --scan-source <答题卡目录>")
        return devs
    try:
        inputs = read_json(inp)
    except Exception as exc:  # noqa: BLE001
        add("0b", "输入登记不可解析", str(exc), "重跑 ingest.py，不要手改 inputs.json")
        return devs
    students = inputs.get("students") or {}
    paper_pages = (inputs.get("paper") or {}).get("pages") or []
    if not students:
        add("0b", "没有登记任何学生", "inputs.json.students 为空",
            "确认 --scan-source 指向学生目录的上一层")
    if not paper_pages:
        add("0b", "没有登记卷面页", "inputs.json.paper.pages 为空", "重新登记试卷源")
    if not (run_dir / "00-run.log").is_file():
        add("0b", "没有运行日志", "缺 00-run.log", "重跑 ingest.py，各脚本会自动追加")

    # 0b 执行前确认：清单必须是用户逐项确认过的
    pf = run_dir / "00-preflight.json"
    if not pf.is_file():
        add("0b", "没有执行前确认", "缺 00-preflight.json",
            "先跑 preflight.py --paper <卷面> --scan <答题卡目录>，把清单给用户确认后再 --confirm")
    else:
        try:
            pf_data = read_json(pf)
            if pf_data.get("status") != "confirmed":
                add("0b", "执行前确认还没落定", f"status={pf_data.get('status')}",
                    "把清单给用户逐项确认，确认后带 --confirm 重跑 preflight.py")
            elif not (pf_data.get("engine_ready") or pf_data.get("engine", {}).get("layout", {}).get("ready")):
                note = "；".join(pf_data.get("notes") or []) or "清单里未写明原因"
                add("0b", "执行前确认时引擎未就绪", note,
                    "说明本次只做纯文本建库；一旦要识别答题卡，先补齐版面引擎与 OCR")
        except Exception as exc:  # noqa: BLE001
            add("0b", "执行前确认不可解析", str(exc), "重跑 preflight.py，不要手改该文件")

    # 0b 确认必须早于开工：01/02 的第一批产物不能早于 confirmed_at
    if pf.is_file():
        try:
            from datetime import datetime
            confirmed_at = read_json(pf).get("confirmed_at") or ""
            ts = datetime.strptime(confirmed_at, "%Y-%m-%dT%H:%M:%S%z").timestamp()
            firsts = [p for p in [run_dir / "01-paper" / "paper.xml"]
                      if p.is_file()]
            scan = run_dir / "02-scan"
            if scan.is_dir():
                firsts += [p for p in scan.rglob("checklist-p*.json")][:1]
                firsts += [p for p in scan.rglob("read-p*.json")][:1]
            early = [p for p in firsts if p.stat().st_mtime < ts - 120]
            if early:
                add("0b", "确认发生在开工之后",
                    f"确认时间 {confirmed_at}，但 {early[0].relative_to(run_dir)} 更早",
                    "先跑 preflight.py 把清单给用户，确认并 --confirm 之后再写 01-paper、再跑 02；"
                    "本批要重新按顺序走一遍")
        except ValueError:
            add("0b", "确认时间不可解析", f"confirmed_at={read_json(pf).get('confirmed_at')!r}",
                "重跑 preflight.py --confirm，不要手改时间")

    # 0b 批次清单：这次执行用了哪份卷面、哪份题库、哪份考点表
    man = run_dir / "00-manifest.json"
    if not man.is_file():
        add("0b", "没有批次清单", "缺 00-manifest.json",
            "重跑 ingest.py，它会写清单（卷面/题库/考点表与哈希）")
    else:
        try:
            man_data = read_json(man)
            if not (man_data.get("topics") or {}).get("path"):
                add("0b", "清单里没有考点枚举表", "topics.path 为空",
                    "确认 preflight 或 ingest 时给了考点表：--topics 工作区/学科/<学科>/考点枚举表.csv")
        except Exception as exc:  # noqa: BLE001
            add("0b", "批次清单不可解析", str(exc), "重跑 ingest.py，不要手改 00-manifest.json")

    # 1 试卷结构
    if "1" in limits:
        paper = run_dir / "01-paper" / "paper.xml"
        if not paper.is_file():
            add("1", "试卷结构缺失", "缺 01-paper/paper.xml", "按 01-paper.md 写 paper.xml")
        else:
            # 卷面资产：同一份卷子的第二个班复用它；批次的卷面改了却没重新发布，要拦
            asset_id = ws.paper_id_of_batch(run_dir.name)
            asset_paper = ws.paper_dir(asset_id) / "paper.xml"
            if asset_paper.is_file():
                if sha256_file(asset_paper) != sha256_file(paper):
                    add("1", "卷面资产与批次不一致",
                        f"{asset_id} 的资产哈希与 {run_dir.name}/01-paper/paper.xml 不同",
                        "改完试卷结构后跑 paper_asset.py --publish --batch "
                        f"{run_dir.name}，再重跑 02 之后依赖卷面的阶段")
            else:
                add("1", "卷面还没发布成资产", f"缺 工作区/试卷/{asset_id}/paper.xml",
                    f"跑 paper_asset.py --publish --batch {run_dir.name}，"
                    "下一个班才能直接复用这份卷面", False)
            errs = validate_one(paper, SCHEMA_DIR)
            for e in errs[:3]:
                add("1", "试卷结构不合 schema", e, "按 schema 改 paper.xml，不要手写兜底")
            try:
                proot = etree.parse(str(paper)).getroot()
            except Exception:  # noqa: BLE001
                proot = None
            if proot is not None:
                full = float(proot.find("meta").get("full"))
                qs = proot.findall("items/question")
                qsum = sum(float(q.get("points")) for q in qs)
                if abs(qsum - full) > 1e-6:
                    add("1", "题分与满分不符", f"题分合计 {qsum:g}，满分 {full:g}",
                        "核对每道题题头分值，差额记到「其他」空并在 notes 说明")
                for q in qs:
                    bsum = sum(float(b.get("points")) for b in q.findall("blank"))
                    if abs(bsum - float(q.get("points"))) > 1e-6:
                        add("1", "空分与题分不符",
                            f"第{q.get('no')}题 空分合计 {bsum:g}，题分 {q.get('points')}",
                            "拆空或补「其他」空，使空分合计等于题分")
                    for b in q.findall("blank"):
                        for attr in ("topic", "points"):
                            if not (b.get(attr) or "").strip():
                                add("1", "空缺必填字段", f"{b.get('id')} 缺 {attr}",
                                    "补齐 topic/points 后再跑结构化")
                        for child in ("answer", "rule"):
                            if (b.findtext(child) or "").strip() == "":
                                add("1", "空缺答案或采分点", f"{b.get('id')} 的 {child} 为空",
                                    "对着官方答案补 answer 与 rule")
                # P0：小问与题干分离
                for q in qs:
                    subs = {s.get("no") for s in q.findall("sub")}
                    if not subs:
                        add("1", "P0 小问未与题干分离", f"第{q.get('no')}题没有 sub",
                            "按 paper v2 拆小问：stem 只留共用材料，每个小问一条 sub")
                    marks = re.findall(r"（[1-9]）", q.findtext("stem") or "")
                    if len(marks) >= 2:
                        add("1", "P0 题干仍塞着小问",
                            f"第{q.get('no')}题 stem 里有 {len(marks)} 个小问标记",
                            "把小问文本搬到 sub，每个小问一条")
                    for b in q.findall("blank"):
                        s = (b.get("sub") or "").strip()
                        if not s:
                            add("1", "P0 空未挂小问", f"{b.get('id')} 缺 sub",
                                "补 sub，指到所属小问")
                        elif s not in subs:
                            add("1", "P0 空指向不存在的小问", f"{b.get('id')} sub={s}",
                                "核对 sub@no 与 blank@sub")
                # 配图来源
                refs = []
                for q in qs:
                    for group in [q.get("figure") or ""] + [b.get("figure") or ""
                                                            for b in q.findall("blank")]:
                        refs += [x.strip() for x in group.split(";") if x.strip()]
                refs = list(dict.fromkeys(refs))
                # 题干提到图/表却没绑图：报告里就只剩一句「如图」，属于整类证据缺失。
                # 判据与 verify_pack 共用 common.FIG_HINT（跨学科，只收「图/表指代」）。
                unbound = []
                for q in qs:
                    body = " ".join([q.findtext("stem") or ""]
                                    + [(o.text or "") for o in q.findall("option")]
                                    + [(s.text or "") for s in q.findall("sub")]
                                    + [(b.get("prompt") or "") for b in q.findall("blank")])
                    has = any(x.strip() for group in [q.get("figure") or ""]
                              + [b.get("figure") or "" for b in q.findall("blank")]
                              for x in group.split(";"))
                    if FIG_HINT.search(body) and not has:
                        unbound.append(f"第{q.get('no')}题")
                if unbound:
                    add("1", "P0 题干提到图/表却没绑图", "、".join(unbound[:6]),
                        "按 L1~L3 把图表裁出来绑上 question@figure / blank@figure；"
                        "不许在题干里写「（配图：…）」「（表格：…）」糊过去")
                manifest0 = run_dir / "01-paper" / "figures.json"
                if not manifest0.is_file():
                    add("1", "缺图表审计清单", "01-paper/figures.json 不存在",
                        "无论引用几张图都要落盘：0 引用写 {\"figures\": []}，"
                        "否则分不清「本题无图表」和「没核图表」")
                if refs:
                    allowed = {_resolve(p.get("path", ""), [run_dir, DATA_DIR])
                               for p in paper_pages}
                    allowed.discard(None)
                    manifest = run_dir / "01-paper" / "figures.json"
                    recs = {}
                    if manifest.is_file():
                        try:
                            recs = {r.get("file"): r for r in
                                    (read_json(manifest).get("figures") or [])}
                        except Exception:  # noqa: BLE001
                            recs = {}
                    for ref in refs:
                        f = run_dir / ref
                        rec = recs.get(ref)
                        if not f.is_file():
                            add("1", "配图文件缺失", ref, "回 L1~L3 重裁，不要改引用糊过去")
                            continue
                        if not rec:
                            add("1", "配图无审计记录", ref, "写 figures.json：bbox/sha256/l3")
                            continue
                        if rec.get("sha256") != sha256_file(f):
                            add("1", "配图哈希不符", ref, "图被改过，重新裁并更新哈希")
                        l3 = rec.get("l3") or {}
                        if l3.get("status") != "pass" or not l3.get("checks"):
                            add("1", "配图 L3 未过", ref, "回 L3 回看，切边或有缺失就重裁")
                        src = (rec.get("source_image") or "").strip()
                        hit = _resolve(src, [run_dir, DATA_DIR]) if src else None
                        if hit is None:
                            add("1", "配图未登记来源", ref, "补 source_image，写登记源的真实路径")
                        elif allowed and hit not in allowed:
                            add("1", "配图换了来源", f"{ref} 来自 {src}",
                                "图必须裁自 inputs.json 登记的卷面页，回 L1 重裁")

    # 并发记录：02/04 的独立单元必须一次发满，没记就等于没核对
    if "2" in limits or "4" in limits:
        logp = run_dir / "00-run.log"
        logtxt = logp.read_text(encoding="utf-8") if logp.is_file() else ""
        need = []
        if "2" in limits:
            # 页数 × 两遍：每页 pass1/pass2 各一个空上下文 subagent
            n_pages = len(list((run_dir / "02-scan").glob("*/read-p*.json")))
            need.append(("02", "每生每页 × 两遍", max(n_pages * 2, 2)))
        if "4" in limits:
            n_stu = len(list((run_dir / "04-analysis").glob("*/analysis.xml")))
            need.append(("04", "每生一份 analysis.xml", max(n_stu, 1)))
        for st, how, units in need:
            label = st.lstrip("0") or st  # 日志里写 stage=02，审计表的阶段列是 2
            m = re.search(rf"\[并发\] (?:.*)stage={re.escape(st)}\b.*?agents=(\d+)", logtxt)
            if not m:
                add(label, "没有并发记录", f"00-run.log 里没有 stage={st} 的 [并发] 行",
                    f"用 log_parallel.py 记一行（{how}，本轮应有 {units} 个单元）")
            elif int(m.group(1)) < units:
                add(label, "没一次发满", f"stage={st} 只发了 {m.group(1)} 个，独立单元 {units} 个",
                    "把独立单元一次发满，别分批等；用完成通知，不 sleep 轮询")

    # 2 识别
    if "2" in limits:
        scan = run_dir / "02-scan"
        p0_reads = sorted(scan.glob("*/read-p*.json")) if scan.exists() else []
        checklists = sorted(scan.glob("*/blocks-p*/checklist-p*.json")) if scan.exists() else []
        bands = sorted(scan.glob("*/layout-p*/bands.json")) if scan.exists() else []
        if checklists:
            # 现行清单式链路：每页一张 checklist，读数、覆盖、复核、截图都围着它查
            for chk in checklists:
                stu = chk.parents[1].name
                try:
                    pg = int(chk.parent.name.rsplit("-p", 1)[-1])
                except ValueError:
                    pg = 0
                if not (scan / stu / f"layout-p{pg}" / "regions.json").is_file():
                    add("2", "缺 Layout 区域", f"{stu} 第{pg}页 缺 layout-p{pg}/regions.json",
                        "跑 page_layout.py detect --image <页图> --out 02-scan/<学生>/layout-p<页>")
                if not (scan / stu / f"ocr-p{pg}" / "ocr.json").is_file():
                    add("2", "缺 OCR", f"{stu} 第{pg}页 缺 ocr-p{pg}/ocr.json",
                        "跑 ocr_page.py --image <页图> --out 02-scan/<学生>/ocr-p<页>")
                try:
                    cross = read_json(chk).get("crosscheck") or {}
                    if cross.get("ok") is not True:
                        add("2", "Layout 交叉未通过", f"{stu} 第{pg}页",
                            f"看 checklist 的 crosscheck：{cross}")
                except Exception:  # noqa: BLE001
                    add("2", "Layout 交叉不可解析", f"{stu} 第{pg}页 {chk.name}",
                        "重跑 page_blocks.py")
                rp = scan / stu / f"read-p{pg}.json"
                if not rp.is_file():
                    add("2", "缺规范读数", f"{stu} 第{pg}页 缺 read-p{pg}.json",
                        "两遍独立读数后跑 read_store.py")
                else:
                    cov = scan / stu / f"coverage-p{pg}.json"
                    if not cov.is_file():
                        add("2", "缺覆盖对账", f"{stu} 第{pg}页 缺 coverage-p{pg}.json",
                            "跑 read_store.py 生成覆盖对账")
                    else:
                        c = read_json(cov)
                        if not c.get("ok"):
                            add("2", "清单覆盖未通过",
                                f"{stu} 第{pg}页 {c.get('errors') or c.get('needs_human')}",
                                "补齐缺失空号或裁决待复核项")
                    v = scan / stu / "verify" / f"page{pg}.xml"
                    if not v.is_file():
                        add("2", "没有复核记录", f"{stu} 第{pg}页 缺 verify/page{pg}.xml",
                            "跑 read_store.py")
                    else:
                        try:
                            vroot = etree.parse(str(v)).getroot()
                            compared = vroot.find("meta").get("compared") or ""
                            pending = [it.get("id") for it in vroot.findall("items/item")
                                       if (it.findtext("decision") or "") in ("needs-human",
                                                                              "recheck-crop")]
                        except Exception:  # noqa: BLE001
                            compared, pending = "", []
                        if compared != "pass1-vs-pass2":
                            add("2", "复核不是两遍比出来的",
                                f"{stu} 第{pg}页 compared={compared}",
                                "补第二遍读数后重跑 read_store.py")
                        for pid in pending[:5]:
                            add("2", "复核有未决块", f"{stu} 第{pg}页 {pid} 未裁决",
                                "看题块图裁决，改读数后重跑 read_store.py")
                    parts = scan / stu / "parts.json"
                    if not parts.is_file():
                        add("2", "缺题块截图映射", f"{stu} 第{pg}页 缺 parts.json",
                            "跑 read_store.py")
                    else:
                        try:
                            for bid, rel in read_json(parts).items():
                                if not (run_dir / rel).is_file():
                                    add("2", "题块截图缺失", f"{stu} 第{pg}页 {bid} -> {rel}",
                                        "重跑 page_blocks.py 与 read_store.py")
                                    break
                        except Exception:  # noqa: BLE001
                            add("2", "题块截图映射不可解析", f"{stu} 第{pg}页 parts.json",
                                "重跑 read_store.py")
                if not (scan / stu / f"overlay-p{pg}.png").is_file():
                    add("2", "没有整页叠框回看", f"{stu} 第{pg}页 缺 overlay-p{pg}.png",
                        "跑 overlay_boxes.py，看完再往下")
            students = {}
        elif not bands:
            add("2", "识别还没开始", "02-scan 下既没有 checklist-p*.json 也没有 bands.json",
                "按 02-recognition 依次跑 page_layout.py detect、ocr_page.py、page_blocks.py")
            students = {}
        for stu, entry in students.items():
            pages = entry.get("pages") or []
            for pg in pages:
                n = pg.get("page")
                lay = scan / stu / f"layout-p{n}"
                if not (lay / "bands.json").is_file():
                    add("2", "缺横带清单", f"{stu} 第{n}页 缺 layout-p{n}/bands.json",
                        "跑 page_layout.py answer --student <学生> --page <页>")
                    continue
                if not (lay / "bands-sheet.png").is_file():
                    add("2", "缺横带拼图", f"{stu} 第{n}页 缺 bands-sheet.png",
                        "重跑 page_layout.py answer")
                reads = sorted((run_dir / "work").glob(f"read-{stu}-p{n}*.json"))
                p1 = [p for p in reads if "pass2" not in p.name]
                p2 = [p for p in reads if "pass2" in p.name]
                if not p1:
                    add("2", "没有读数", f"{stu} 第{n}页 缺 work/read-{stu}-p{n}.json",
                        "按 02-bands 提示词读一遍横带拼图，写 read JSON")
                if not p2:
                    add("2", "只有一遍读数", f"{stu} 第{n}页 缺 read-{stu}-p{n}-pass2.json",
                        "另起一次独立读数写 pass2，再重跑 sheet_structure.py --read2")
                bj = lay / "blanks.json"
                if not bj.is_file():
                    add("2", "没落库", f"{stu} 第{n}页 缺 blanks.json",
                        "跑 sheet_structure.py --read ... --read2 ...")
                else:
                    b = read_json(bj)
                    if not b.get("pass2_compared"):
                        add("2", "两遍读数未比对", f"{stu} 第{n}页 blanks.json 没有 pass2_compared",
                            "重跑 sheet_structure.py 并带上 --read2")
                    blist = b.get("blanks", [])
                    no_ink = [x["id"] for x in blist if not (x.get("ink") or {}).get("ok")]
                    if no_ink:
                        add("2", "缺墨迹统计", f"{stu} 第{n}页 {len(no_ink)} 个块没有 ink 字段"
                                              f"（{no_ink[:3]}）",
                            "重跑 sheet_structure.py，落库时会按框量一次墨迹")
                    bad = [x["id"] for x in blist
                           if (not x.get("empty")) and x.get("kind") != "drawing"
                           and (x.get("ink") or {}).get("ok")
                           and (x["ink"].get("ink_ratio") or 0) < 0.0015]
                    for bid in bad[:5]:
                        add("2", "有作答却没有墨迹", f"{stu} 第{n}页 {bid} 记了作答但框内几乎空白",
                            "核对裁框与读数，改 read JSON 后重跑 sheet_structure")
                    if not b.get("review_sheets"):
                        add("2", "缺逐块回看拼图", f"{stu} 第{n}页 blanks.json 没有 review_sheets",
                            "重跑 sheet_structure.py 生成 2 倍回看拼图，逐张看过再判分")
                    verdict = run_dir / "work" / "cards" / f"{stu}-p{n}-verdict.json"
                    if not verdict.is_file():
                        add("2", "没有核对卡判定", f"{stu} 第{n}页 缺 work/cards/{verdict.name}",
                            "跑 review_cards.py 出卡，逐张核对后填判定表")
                    else:
                        try:
                            vraw = read_json(verdict)
                            rows = {r["id"]: r for r in vraw.get("blanks", [])}
                        except Exception:  # noqa: BLE001
                            vraw, rows = {}, {}
                        ver = vraw.get("verifier") or {}
                        if (ver.get("kind") != "subagent" or ver.get("context") != "empty"
                                or not ver.get("id")):
                            add("2", "核对不是空上下文做的",
                                f"{stu} 第{n}页 判定表缺 verifier（kind/context/id）",
                                "判定表要由一个空上下文 subagent 按 prompts/02b-verify-cards.md 填，"
                                "主链路不许自己判")
                        pending = [x["id"] for x in b.get("blanks", [])
                                   if (rows.get(x["id"]) or {}).get("verdict") not in
                                   ("same", "fixed", "uncertain")]
                        if pending:
                            add("2", "核对卡没填完", f"{stu} 第{n}页 {len(pending)} 块没有判定",
                                "逐张看 work/cards 下的卡，把每块判成 same/fixed/uncertain")
                v = scan / stu / "verify" / f"page{n}.xml"
                if not v.is_file():
                    add("2", "没有复核记录", f"{stu} 第{n}页 缺 verify/page{n}.xml",
                        "跑 pack_verify.py --student --page")
                else:
                    try:
                        vroot = etree.parse(str(v)).getroot()
                        compared = vroot.find("meta").get("compared") or ""
                        pending = [it.get("id") for it in vroot.findall("items/item")
                                   if (it.findtext("decision") or "") in ("needs-human",
                                                                          "recheck-crop")]
                    except Exception:  # noqa: BLE001
                        compared, pending = "", []
                    if compared != "pass1-vs-pass2":
                        add("2", "复核不是两遍比出来的", f"{stu} 第{n}页 compared={compared}",
                            "补第二遍读数后重跑 sheet_structure/pack_verify")
                    for pid in pending[:5]:
                        add("2", "复核有未决块", f"{stu} 第{n}页 {pid} 未裁决",
                            "看小图裁决，写 decisions JSON 后重跑 pack_verify")
                if not (scan / stu / f"overlay-p{n}.png").is_file():
                    add("2", "没有整页叠框回看", f"{stu} 第{n}页 缺 overlay-p{n}.png",
                        "跑 merge_parts.py 与 overlay_boxes.py，看完再往下")

    # 3 判分
    if "3" in limits:
        scores = run_dir / "03-score" / "scores.json"
        if not scores.is_file():
            add("3", "判分汇总缺失", "缺 03-score/scores.json", "跑 score.py --batch <卷面标识> --report")
        else:
            try:
                data = read_json(scores)
            except Exception as exc:  # noqa: BLE001
                add("3", "判分汇总不可解析", str(exc), "重跑 score.py")
                data = {}
            errs = (data.get("checks") or {}).get("errors") or []
            for e in errs[:5]:
                add("3", "判分自检不过", e, "按报错改 score.xml，不手改 scores.json")

    # 4 归因
    if "4" in limits:
        try:
            data = read_json(run_dir / "03-score" / "scores.json")
        except Exception:  # noqa: BLE001
            data = {}
        for stu, s in (data.get("students") or {}).items():
            ap = run_dir / "04-analysis" / stu / "analysis.xml"
            if not ap.is_file():
                add("4", "没有归因", f"{stu} 缺 04-analysis/{stu}/analysis.xml",
                    "按 04-analysis.md 写归因、配题与聚类")
                continue
            errs = validate_one(ap, SCHEMA_DIR)
            for e in errs[:2]:
                add("4", "归因不合 schema", e, "按 analysis.xsd 改")
            try:
                aroot = etree.parse(str(ap)).getroot()
            except Exception:  # noqa: BLE001
                continue
            covered = set()
            for it in aroot.findall("items/item"):
                for b in (it.get("blank") or "").replace("、", ";").split(";"):
                    if b.strip():
                        covered.add(b.strip())
            missing = [b for b in s.get("wrong", []) if b not in covered]
            for b in missing[:5]:
                add("4", "错空没有归因", f"{stu} {b}", "补一条 item，带 cause/evidence/variant")
            lost_sum = 0.0
            for c in aroot.findall("items/cluster"):
                lost_sum += float(c.get("lost"))
                for b in (c.get("blanks") or "").replace("、", ";").split(";"):
                    if b.strip() and b.strip() not in covered:
                        add("4", "聚类有空没归因", f"{stu} {b.strip()}", "给该空补归因条目")
            if abs(lost_sum - float(s.get("lost", 0))) > 1e-6:
                add("4", "聚类可提分不等于失分", f"{stu} 聚类合计 {lost_sum:g}，失分 {s.get('lost')}",
                    "按逐空失分重算 cluster@lost")
            # P0：引自题库且题库该题有图的，配题必须带图
            bank = ws.resolve_bank(None)
            bank_fig: dict[tuple[str, str], int] = {}
            if bank is not None:
                for yp in sorted(bank.glob("*/paper.xml")):
                    try:
                        broot = etree.parse(str(yp)).getroot()
                    except Exception:  # noqa: BLE001
                        continue
                    for q in broot.findall("items/question"):
                        refs = [q.get("figure") or ""]
                        refs += [b.get("figure") or "" for b in q.findall("blank")]
                        bank_fig[(yp.parent.name, q.get("no"))] = sum(
                            1 for g in refs for r in g.split(";") if r.strip())
            vpat = re.compile(r"(20\d\d)\D{0,12}?Q(\d+)")
            for it in aroot.findall("items/item"):
                m = vpat.search(it.get("variant") or "")
                if not m or bank_fig.get((m.group(1), m.group(2)), 0) == 0:
                    continue
                p = it.find("practice")
                figs = [x.strip() for x in ((p.findtext("figure") or "") if p is not None else "").split(";") if x.strip()]
                if not figs:
                    add("4", "P0 配题缺图",
                        f"{stu} {it.get('blank')} 引自 {m.group(0)}（题库该题有图）却没配图",
                        "从题库复制该题图到 04-analysis/figures/，在 practice/figure 写路径")
                else:
                    miss = [f for f in figs if not (run_dir / f).is_file()]
                    if miss:
                        add("4", "P0 配题图不存在", f"{stu} {it.get('blank')} {'、'.join(miss)}",
                            "补图文件或改 practice/figure")
            # P0：聚类名必须是“知识板块＋短板”，不能是临场表现/卷面形式
            behavior = re.compile(r"空答|未作答|放弃|粗心|马虎|失误|时间不够|发挥|失守|选择题|填空题|判断题|整题|第\s*\d+\s*题|大题|题号")
            for c in aroot.findall("items/cluster"):
                name = (c.get("name") or "").strip()
                if behavior.search(name):
                    add("4", "P0 聚类用临场表现/卷面形式命名",
                        f"{stu} 聚类「{name}」",
                        "按“知识板块：短板”命名，空答按所属知识点并入相应聚类")
                elif "：" not in name and ":" not in name:
                    add("4", "P0 聚类名缺短板",
                        f"{stu} 聚类「{name}」",
                        "写成“知识板块：具体短板”，例如「实验设计：变量控制漏项」")
                if not (c.get("topics") or "").strip():
                    add("4", "聚类没有知识点", f"{stu} 聚类「{name}」", "补 cluster@topics")

            # 配题应优先题库：题库可用却全部自编，按偏差处理。
            # 两种例外：①题库是空的（没有一册 paper.xml），本来就没有题可配；
            # ②题库里只有本卷这一册（各册 paper.xml 与本卷同哈希），没有他卷题可配。
            variants = [it.get("variant") or "" for it in aroot.findall("items/item")]
            if bank is not None and bank.is_dir() and variants and all(
                    v.startswith("自编") for v in variants):
                own = run_dir / "01-paper" / "paper.xml"
                own_hash = sha256_file(own) if own.is_file() else ""
                bank_papers = sorted(bank.glob("*/paper.xml"))
                bank_is_own = bool(own_hash) and bool(bank_papers) and all(
                    sha256_file(p) == own_hash for p in bank_papers)
                if bank_papers and not bank_is_own:
                    add("4", "配题未优先题库",
                        f"{stu} 全部 {len(variants)} 条变式都是自编",
                        "按考点在题库找同考点同题型题；确实没有才自编并在 gap 写明")

    # 5 报告
    if "5" in limits:
        rep = run_dir / "05-report" / "report.xml"
        if not rep.is_file():
            add("5", "报告未装配", "缺 05-report/report.xml", "跑 build_report.py")
        htm = list((run_dir / "05-report").glob("*/report.html"))
        if not htm:
            add("5", "报告未渲染", "05-report 下没有 report.html", "跑 render_report.py --student")
        for h in htm:
            if rep.is_file() and h.stat().st_mtime + 1 < rep.stat().st_mtime:
                add("5", "报告早于装配", f"{h.name} 比 report.xml 旧",
                    "report.xml 改过就重渲染，不要拿旧 HTML 交付")
            text = h.read_text(encoding="utf-8", errors="replace")
            if "src=\"data:image" not in text and "<img" in text:
                add("5", "图片未内嵌", f"{h.name} 引用了外部图片", "按 base64 内嵌重新渲染")
            for i in ("核对", "结论", "逐问题拆解"):
                if i not in text:
                    add("5", "报告缺章节", f"{h.name} 没有「{i}」", "回 build_report 补齐三部分")

    # 6 冻结
    if "6" in limits:
        fz = run_dir / "06-review" / "freeze.json"
        if not fz.is_file():
            add("6", "未冻结", "缺 06-review/freeze.json", "跑 freeze_check.py --window 60 --interval 5")
        else:
            fr = read_json(fz)
            if fr.get("verdict") != "frozen":
                add("6", "冻结未通过", str(fr.get("verdict")),
                    "停写产物，重新冻结；期间不要跑会写文件的脚本")
            changed = []
            for rel, h in (fr.get("manifest") or {}).items():
                p = run_dir / rel
                if not p.is_file():
                    changed.append(f"删除 {rel}")
                elif sha256_file(p) != h:
                    changed.append(f"改动 {rel}")
            for c in changed[:5]:
                add("6", "定稿后被改", c, "重新冻结，之前的评审结论作废")
    return [d for d in devs if d["stage"] in limits]


def run_audit(run_dir: Path, upto: str) -> int:
    devs = audit(run_dir, upto)
    out = run_dir / "00-watchdog.md"
    lines = [f"# watchdog 审计 {now_iso()}", f"审计到阶段 {upto}，偏差 {len(devs)} 条", ""]
    if devs:
        lines.append("| 阶段 | 规则 | 偏差 | 怎么改 |")
        lines.append("| --- | --- | --- | --- |")
        for d in devs:
            lines.append(f"| {d['stage']} | {d['rule']} | {d['detail']} | {d['fix']} |")
        lines.append("")
        lines.append("结论：不通过。按「怎么改」逐条纠正后重跑本脚本。")
    else:
        lines.append("结论：通过，本阶段没有偏差。")
    # 机器审计只追加，不覆盖语义 watchdog 写的偏差表：两者都是 00-watchdog.md 的一部分
    block = "\n".join(lines)
    if out.is_file():
        prev = out.read_text(encoding="utf-8").rstrip()
        body = prev + "\n\n## 机器审计（watchdog.py --audit，只追加）\n\n" + block + "\n"
    else:
        body = ("# 00-watchdog.md\n\n语义审计（空上下文 subagent）的偏差表写在上面，"
                "机器审计只追加到末尾。\n\n" + block + "\n")
    out.write_text(body, encoding="utf-8")
    print(block)
    return 0 if not devs else 2


def heartbeat(args) -> int:
    run_dir = find_batch_dir(args.batch)
    log_path = run_dir / args.log
    log_path.parent.mkdir(parents=True, exist_ok=True)

    def say(msg: str, alert: bool = False):
        line = f"{now_iso()} {'ALERT ' if alert else ''}{msg}"
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
        print(line, flush=True)

    say(f"WATCHDOG START run={run_dir} pid={os.getpid()}")
    frozen = None
    while True:
        problems = [f"缺失 {rel}" for rel in REQUIRED if not (run_dir / rel).exists()]
        if frozen is None:
            fp = run_dir / args.freeze
            if fp.exists():
                frozen = read_json(fp)
                if frozen.get("verdict") != "frozen":
                    problems.append("冻结未通过")
                    frozen = {}
                else:
                    say(f"FROZEN {len(frozen.get('manifest', {}))} files")
        if frozen:
            for rel, h in frozen.get("manifest", {}).items():
                p = run_dir / rel
                if not p.exists():
                    problems.append(f"定稿后被删除 {rel}")
                elif hashlib.sha256(p.read_bytes()).hexdigest() != h:
                    problems.append(f"定稿后被改动 {rel}")
        for pr in problems:
            say(pr, alert=True)
        if not problems:
            say("OK 产物齐全" + ("，冻结未变" if frozen else "（未冻结）"))
        try:
            time.sleep(args.interval)
        except KeyboardInterrupt:
            say("WATCHDOG STOP (interrupt)")
            return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch")
    ap.add_argument("--audit", action="store_true", help="一次性阶段审计")
    ap.add_argument("--stage", default="6", choices=STAGES, help="审计到哪个阶段")
    ap.add_argument("--interval", type=float, default=5, help="心跳间隔（常驻模式）")
    ap.add_argument("--freeze", default="06-review/freeze.json")
    ap.add_argument("--log", default="06-review/watchdog.log")
    args = ap.parse_args()
    run_dir = find_batch_dir(args.batch)
    if args.audit:
        return run_audit(run_dir, args.stage)
    return heartbeat(args)


if __name__ == "__main__":
    raise SystemExit(main())
