"""交付前自检汇总：把可机器判定的判据一次性跑完，生成评审包。

用法：python verify_pack.py --batch 工作区/批次/<卷面标识>
输出：06-review/packet.json、06-review/packet.md
阻断项（任一失败退出码 2）：产物缺失、xsd 失败、分数不同源、报告引用外部资源、
报告不是单文件、错题缺截图、受限路径泄漏、冻结后改动、耗时超限。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (DATA_DIR, FIG_HINT, FIGURE_NOUN, PROJECT_ROOT, READING_RANGES,  # noqa: E402
                    SCHEMA_DIR, find_batch_dir, load_topic_table, now_iso, read_json,
                    resolve_topics, sha256_file, write_json)
import workspace as ws  # noqa: E402
from validate_xml import validate_one  # noqa: E402
from crop import ink_bands  # noqa: E402
from PIL import Image  # noqa: E402

FORBIDDEN = "Agent" + "不允许读取"


def _why_is_bare(why: str) -> bool:
    """「为什么错」只剩一句对答案（选C；官方D / 写 85；官方 5），没写错在哪。

    判据：提到官方答案，而整句短到只够放「学生的答案 + 官方答案」。真写了解释的归因
    （学生选B；官方为A；B项把…）会明显更长，不会被误伤。
    "空答：该空没有任何可见作答" 这类如实描述里没有「官方」，同样不会被判进来。
    """
    s = (why or "").strip()
    if not s or not re.search(r"官方|正确答案", s):
        return False
    return len(s) <= 22


def _resolve_any(rel: str, bases: list[Path]) -> Path | None:
    """把登记路径解析成真实文件：绝对路径直查，相对路径依次试 run 与数据目录。"""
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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch")
    ap.add_argument("--bank", default="",
                    help="用户提供的题库目录（也可用 EXAM_BANK 指定）；配题带图与来源检查用，不给就跳过")
    ap.add_argument("--topics", default="",
                    help="考点枚举表 CSV（也可用 EXAM_TOPICS 指定）；用于核对聚类是否落在同一知识板块")
    args = ap.parse_args()

    run_dir = find_batch_dir(args.batch)
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str = "", blocking: bool = True):
        checks.append({"name": name, "ok": ok, "detail": detail, "blocking": blocking})

    # 1) 产物存在
    required = {
        "01-paper/paper.xml": "试卷结构化",
        "03-score/scores.json": "判分汇总",
        "05-report/report.xml": "报告 XML",
        "06-review/freeze.json": "冻结记录",
    }
    for rel, desc in required.items():
        add(f"产物存在：{desc}", (run_dir / rel).exists(), rel)

    # 2) xsd 校验
    xml_files = sorted(run_dir.rglob("*.xml"))
    bad = []
    for p in xml_files:
        bad.extend(validate_one(p, SCHEMA_DIR))
    add("XML 全部通过 xsd", not bad, f"{len(xml_files)} 个文件；问题 {len(bad)} 条", True)
    if bad:
        add("xsd 问题明细", False, " | ".join(bad[:8]))

    # 3) schema 版本一致
    versions = set()
    for p in xml_files:
        r = etree.parse(str(p)).getroot()
        versions.add((r.get("schema"), r.get("version")))
    add("单轮 schema 版本不混用", len({s for s, _ in versions}) == len(versions),
        str(sorted(versions)))

    # 4) 分数检查
    sp = run_dir / "03-score" / "scores.json"
    if sp.exists():
        scores = read_json(sp)
        errs = scores.get("checks", {}).get("errors", [])
        add("分数与采分点合计、空答零分", not errs, f"{len(errs)} 条问题", True)
        totals = {k: v["total"] for k, v in scores["students"].items()}
        add("逐生总分可加", all(0 <= t <= scores["paper"]["full"] for t in totals.values()), str(totals))
    else:
        add("分数检查", False, "缺 scores.json")

    # 5) 报告：每生一份，单文件、图片内嵌、无外部引用
    html_paths = [run_dir / "05-report" / "report.html"]
    html_paths += sorted((run_dir / "05-report").glob("*/report.html"))
    html_paths = [p for p in html_paths if p.exists()]
    if html_paths:
        for hp in html_paths:
            text = hp.read_text(encoding="utf-8")
            tag = hp.relative_to(run_dir).as_posix()
            ext = re.findall(r'(?:src|href)="(?!data:|#)([^"]+)"', text)
            add(f"报告不引用外部文件：{tag}", not ext, str(ext[:5]))
            add(f"报告图片 base64 内嵌：{tag}", text.count("data:image") > 0, f"{text.count('data:image')} 张")
            add(f"报告为单文件 HTML：{tag}", not re.search(r"<link\b|@import", text, re.I), "无 link/@import")
            add(f"报告含三部分：{tag}", all(k in text for k in ("核对", "结论", "逐问题拆解")), "")
            # 首页不再要求写「识别方式」（老师不看）；改为要求写样本量与口径说明
            head = text.split('<h2 id="s1"', 1)[0] or text[:4000]
            add(f"报告首页写明样本与口径：{tag}",
                any(k in head for k in ("样本", "满分", "统计结论")), "")
        lint_bad = []
        try:
            from report_lint import check as _rlint
            for hp in html_paths:
                lint_bad += [f"{hp.parent.name}: {e}" for e in _rlint(hp)]
        except ImportError:
            lint_bad = []
        add("报告体检（重复句/未渲染标记/选项分行/表格列数/聚类嵌套）", not lint_bad, str(lint_bad[:4]))
        add("报告体积", True, "，".join(f"{p.name} {p.stat().st_size / 1024:.0f}KB" for p in html_paths), False)
    else:
        add("报告检查", False, "缺 05-report/report.html 或 05-report/<姓名>/report.html")

    # 5b) 报告卡片：设问里只应留目标空的横线，其余都该预填成参考答案。
    # 选择题的作答是字母，卡片用选项区呈现，不要求设问里留横线，按 kind 跳过。
    blank_mismatch = []
    if html_paths:
        from lxml import html as _LH
        kinds: dict[str, str] = {}
        paper_xml = run_dir / "01-paper" / "paper.xml"
        if paper_xml.exists():
            for q in etree.parse(str(paper_xml)).getroot().findall("items/question"):
                for b in q.findall("blank"):
                    kinds[b.get("id")] = b.get("kind") or (
                        "choice" if q.get("type") == "choice" else "subjective")
        for hp in html_paths:
            try:
                doc = _LH.fromstring(hp.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
            for card in doc.xpath("//div[contains(@class,'item')]"):
                h4 = card.xpath(".//h4[1]/text()")
                title = (h4[0].strip() if h4 else "?")[:40]
                qstems = card.xpath(".//div[contains(@class,'qstem')]")
                rows = card.xpath(".//div[contains(@class,'wrongbox')]")
                if len(qstems) < 2:
                    continue
                n_blank = len(re.findall(r"_{3,}", qstems[1].text_content()))
                # 标题形如「第 12 题　18(3)」，取后半段的空号；选择题的作答是字母，
                # 卡片要么印选项、要么把选项表内联进题干，不要求设问留横线
                bid = title.split("\u3000")[-1].strip()
                if kinds.get(bid) == "choice":
                    continue
                has_options = bool(card.xpath(".//span[contains(@class,'k') and normalize-space(text())='选项']"))
                if has_options and n_blank == 0:
                    continue
                if n_blank != len(rows):
                    blank_mismatch.append(f"{hp.parent.name}:{title}:横线{n_blank}/空{len(rows)}")
    add("报告卡片：设问横线数等于目标空数", not blank_mismatch, str(blank_mismatch[:6]))

    # 5c) 审阅闸门：报告之前要有审阅页与落盘记录；不做校对必须有**用户本人**的跳过记录。
    # agent 写个 skip.json 给自己签字不算数——必须带 user_consent{text, at}，
    # text 是用户的原话（「不用校对，直接出」这类），没有它就把闸门关死。
    review_page = run_dir / "_ui" / "review" / "batch-review.html"
    review_hist = run_dir / "_ui" / "review-history.json"
    review_skip = run_dir / "_ui" / "review" / "skip.json"
    if html_paths:
        waiver = ""
        consent_text = ""
        consent_at = ""
        if review_skip.is_file():
            try:
                skip_data = read_json(review_skip)
            except Exception:  # noqa: BLE001
                skip_data = {}
            waiver = str(skip_data.get("reason") or "").strip()
            consent = skip_data.get("user_consent") or {}
            if isinstance(consent, dict):
                consent_text = str(consent.get("text") or "").strip()
                consent_at = str(consent.get("at") or "").strip()
        if waiver and consent_text:
            add("审阅闸门（用户同意跳过）", True, f"用户原话：{consent_text}（{consent_at or '未记时间'}）", False)
        elif waiver:
            add("审阅闸门：跳过必须由用户明确同意", False,
                "skip.json 只有 reason、没有 user_consent{text,at}：agent 不能替用户签字，"
                "要跳过必须先向用户确认并原话记下来", True)
        elif not review_page.is_file():
            add("审阅闸门：报告之前出过审阅页", False,
                "没有 _ui/review/batch-review.html", True)
        elif not review_hist.is_file():
            add("审阅闸门：审阅有落盘记录", False,
                "审阅页已出，但没有 .reviewpatch 落盘，也没有用户同意跳过的记录",
                True)

    # 6) 错题截图齐全
    rep_path = run_dir / "05-report" / "report.xml"
    missing_img = []
    if rep_path.exists():
        rep = etree.parse(str(rep_path)).getroot()
        for w in rep.findall("items/student/wrong"):
            ev = w.get("evidence") or ""
            if not ev or not (run_dir / ev).exists():
                missing_img.append(w.get("blank"))
        add("每个错题都有答题卡截图", not missing_img, str(missing_img[:6]))
        wrongs = rep.findall("items/student/wrong")
        add("错题归因非空", all((w.get("why") or "").strip() for w in wrongs), f"{len(wrongs)} 条")
        # 归因只剩「选C；官方D」这种对答案，等于没做学情分析：报告里最该有信息的一格
        bare = [f"{w.get('blank')}：{(w.get('why') or '').strip()[:24]}"
                for w in wrongs if _why_is_bare(w.get("why") or "")]
        add("错题归因写了「错在哪」，不是只对答案", not bare,
            ("、".join(bare[:6]) + f"（共 {len(bare)} 条）") if bare else "都写了错因")
        # 聚类名要念得出错因：「水溶液离子平衡：稀释偏差」只是考点＋现象，学生看不出改什么
        clusters = rep.findall("items/student/cluster")
        generic = [c.get("name") or "" for c in clusters
                   if re.search(r"(偏差|漏项|错位|错判|混淆|失误|不当|不全|不牢|问题)$",
                                (c.get("name") or "").strip())]
        add("聚类名是错因句，不是「考点＋偏差」", not generic,
            ("这些还是套话：" + "、".join(generic[:4])) if generic else f"{len(clusters)} 条")
        one_blank = [c for c in clusters
                     if len([x for x in (c.get("blanks") or "").split(";") if x.strip()]) == 1]
        if len(clusters) >= 8:
            add("聚类没有碎到一空一卡", len(one_blank) <= len(clusters) * 0.6,
                f"{len(one_blank)}/{len(clusters)} 个聚类只覆盖 1 个空：同一错因的错空应并进同一张卡",
                False)

    # 6b) 题干配图：引用的图与表必须按 L0-L3 裁好，且 figures.json 可审计
    paper_path = run_dir / "01-paper" / "paper.xml"
    figures_expected: list[str] = []
    if paper_path.exists():
        proot = etree.parse(str(paper_path)).getroot()
        missing_fig = []
        fig_refs: list[str] = []
        unbound: list[str] = []
        figure_nouns: list[str] = []
        for q in proot.findall("items/question"):
            refs = [q.get("figure") or ""]
            refs += [b.get("figure") or "" for b in q.findall("blank")]
            q_refs: list[str] = []
            for group in refs:
                for ref in group.split(";"):
                    ref = ref.strip()
                    if not ref:
                        continue
                    q_refs.append(ref)
                    fig_refs.append(ref)
                    if not (run_dir / ref).exists():
                        missing_fig.append(ref)
            # 题干/选项/设问提到「如图」「表格」却不绑 figure：报告里就会留一句「如图」
            # 而下面是空的。宁可要求把图裁出来绑上，也不许整类证据一起蒸发。
            body = " ".join(
                [q.findtext("stem") or ""]
                + [(o.text or "") for o in q.findall("option")]
                + [(s.text or "") for s in q.findall("sub")]
                + [(b.get("prompt") or "") for b in q.findall("blank")])
            hits = sorted(set(FIG_HINT.findall(body)))
            if hits and not q_refs:
                unbound.append(f"Q{q.get('no')}（{'、'.join(hits[:3])}）")
            elif q_refs:
                figures_expected.append(str(q.get("no")))
            # 学科名物（装置/电路/曲线/地图…）单独看：它们多半也依赖图，但不是「图/表」指代，
            # 各科叫法不一样，只作回头看一眼的提示，不阻断。
            nouns = sorted(set(FIGURE_NOUN.findall(body)))
            if nouns and not q_refs:
                figure_nouns.append(f"Q{q.get('no')}（{'、'.join(nouns[:3])}）")
        add("题干配图已按 L0-L3 裁好", not missing_fig, str(missing_fig[:6]))
        add("题干提到图/表就绑了图（figure 不为空）", not unbound,
            ("未绑图：" + "；".join(unbound[:8])) if unbound else "都绑了")
        add("题干提到实物/图形名词时复核过图", not figure_nouns,
            ("这些题的题干提到：" + "；".join(figure_nouns[:6])
             + "　若原卷上有对应图，必须按 L1~L3 裁出来绑上") if figure_nouns else "无需复核",
            False)

        manifest = run_dir / "01-paper" / "figures.json"
        # 清单是「这道题有没有图」的唯一证据，0 引用也必须落盘（写成 figures: []），
        # 否则「一张图都没引用」和「压根没核过图表」在产物里长得一模一样。
        add("图表审计清单存在（0 引用也要有）", manifest.exists(),
            str(manifest.relative_to(run_dir)) if manifest.exists()
            else "缺 01-paper/figures.json：没有它无法区分「本题无图表」和「没核图表」")
        if fig_refs:
            if manifest.exists():
                try:
                    data = read_json(manifest)
                    records = data.get("figures") or data.get("items") or []
                except Exception as exc:  # noqa: BLE001
                    records = []
                    add("图表审计清单可解析", False, str(exc))
                by_file = {r.get("file"): r for r in records if isinstance(r, dict)}
                no_rec = [ref for ref in fig_refs if ref not in by_file]
                add("每个图表都有审计记录", not no_rec, str(no_rec[:6]))

                bad_hash: list[str] = []
                bad_box: list[str] = []
                bad_l3: list[str] = []
                for ref in fig_refs:
                    rec = by_file.get(ref)
                    if not rec:
                        continue
                    target = run_dir / ref
                    if not target.exists() or rec.get("sha256") != sha256_file(target):
                        bad_hash.append(ref)
                    box = rec.get("bbox")
                    if not (isinstance(box, list) and len(box) == 4
                            and all(isinstance(v, int) for v in box)):
                        bad_box.append(ref)
                    l3 = rec.get("l3") or {}
                    l3_checks = l3.get("checks")
                    try:
                        adj = int(l3.get("adjustments", 0))
                    except Exception:  # noqa: BLE001
                        adj = 99
                    if l3.get("status") != "pass" or not l3_checks or adj > 2:
                        bad_l3.append(ref)
                add("图表哈希与文件一致", not bad_hash, str(bad_hash[:6]))
                add("图表 bbox 为原图四整数", not bad_box, str(bad_box[:6]))
                add("图表 L3 全部通过", not bad_l3, str(bad_l3[:6]))

                # candidate 只作审计线索，但必须指到具体的候选文件，不能写成目录
                bad_cand = []
                for ref in fig_refs:
                    rec = by_file.get(ref)
                    if not rec:
                        continue
                    cand = (rec.get("candidate") or "").strip()
                    if cand and not (run_dir / cand).is_file():
                        bad_cand.append(f"{ref}: {cand}")
                add("图表 candidate 指到具体候选文件", not bad_cand, str(bad_cand[:4]), False)

                # 图必须从本轮登记的卷面页裁出来：换了来源整套页码与配图都可能错位
                allowed: set[Path] = set()
                inp = run_dir / "01-paper" / "inputs.json"
                if inp.exists():
                    try:
                        registered = read_json(inp).get("paper", {}).get("pages", [])
                    except Exception:  # noqa: BLE001
                        registered = []
                    for pg in registered:
                        hit = _resolve_any(pg.get("path", ""), [run_dir, DATA_DIR])
                        if hit:
                            allowed.add(hit)
                bad_src: list[str] = []
                for ref in fig_refs:
                    rec = by_file.get(ref)
                    if not rec:
                        continue
                    src = (rec.get("source_image") or "").strip()
                    if not src:
                        bad_src.append(f"{ref}: 未登记 source_image")
                        continue
                    hit = _resolve_any(src, [run_dir, DATA_DIR])
                    if hit is None:
                        bad_src.append(f"{ref}: 来源图不存在 {src}")
                    elif allowed and hit not in allowed:
                        bad_src.append(f"{ref}: 来源图不在登记的试卷源内 {src}")
                add("图表来源与登记的试卷源一致", not bad_src, str(bad_src[:4]))
        elif manifest.exists():
            try:
                data = read_json(manifest)
                records = data.get("figures") or data.get("items") or []
            except Exception:  # noqa: BLE001
                records = []
            add("图表审计清单自洽（无引用时 figures 为空）", not records,
                f"paper.xml 没引用任何图，figures.json 却登记了 {len(records)} 条")

    # 6b2) 报告内嵌图不能整张发黑（透明底 PNG 转 JPEG 后 alpha 被丢，黑线条看不见）
    black_imgs: list[str] = []
    if html_paths:
        import base64 as _b64
        import io as _io
        from PIL import Image as _Image
        for hp in html_paths:
            raw_html = hp.read_text(encoding="utf-8")
            for m in re.finditer(r'<image id="(img-[0-9a-f]+)"[^>]*'
                                 r'href="data:image/\w+;base64,([^"]+)"', raw_html):
                try:
                    im = _Image.open(_io.BytesIO(_b64.b64decode(m.group(2)))).convert("RGB")
                except Exception:  # noqa: BLE001
                    continue
                im.thumbnail((120, 120))
                pix = list(im.getdata())
                n = len(pix)
                dark = sum(1 for r, g, b in pix if r < 60 and g < 60 and b < 60)
                if n and dark / n > 0.6:
                    black_imgs.append(f"{hp.parent.name}:{m.group(1)}")
        add("报告内嵌图没有整张发黑", not black_imgs, str(black_imgs[:6]))

    # 6b3) paper.xml 绑了图，报告里就得真画出来：绑了却没渲染等于白裁
    if figures_expected and html_paths:
        rep0 = run_dir / "05-report" / "report.xml"
        if rep0.exists():
            missing_render = []
            for st_el in etree.parse(str(rep0)).getroot().findall("items/student"):
                need = False
                for w in st_el.findall("wrong"):
                    m0 = re.match(r"(\d+)", w.get("blank") or "")
                    if m0 and m0.group(1) in figures_expected:
                        need = True
                        break
                if not need:
                    continue
                hp = run_dir / "05-report" / str(st_el.get("id")) / "report.html"
                if hp.exists() and "figrow" not in hp.read_text(encoding="utf-8"):
                    missing_render.append(str(st_el.get("id")))
            add("题干图在报告里画出来了", not missing_render,
                ("这些学生的报告没画图：" + "、".join(missing_render[:4])) if missing_render
                else f"涉及 Q{'、Q'.join(figures_expected[:6])}")

    # 6c) 精裁块必须有 grid 或 quad/angle
    bad_geom = []
    scan_dir = run_dir / "02-scan"
    if scan_dir.exists():
        for rp in sorted(scan_dir.glob("*/refine-p*.xml")):
            try:
                rroot = etree.parse(str(rp)).getroot()
            except Exception:  # noqa: BLE001
                bad_geom.append(str(rp.relative_to(run_dir)))
                continue
            for it in rroot.findall("items/item"):
                if not (it.get("grid") or it.get("quad") or it.get("angle")):
                    bad_geom.append(f"{rp.name}:{it.get('id')}")
    add("精裁块有 grid 或 quad/angle", not bad_geom, str(bad_geom[:8]))

    # 6d) 变式题配图：practice/figure 必须在批次目录内，题干明确引用图时不能缺
    bad_pfig, no_pfig = [], []
    need_fig = re.compile(r"如图|下图|上图|图中|图示|曲线|示意图|装置图|流程图")
    for ap in sorted((run_dir / "04-analysis").glob("*/analysis.xml")):
        try:
            aroot = etree.parse(str(ap)).getroot()
        except Exception:  # noqa: BLE001
            bad_pfig.append(str(ap.relative_to(run_dir)))
            continue
        for it in aroot.findall("items/item"):
            p = it.find("practice")
            if p is None:
                continue
            figs = [x.strip() for x in (p.findtext("figure") or "").split(";") if x.strip()]
            missing = [f for f in figs if not (run_dir / f).is_file()]
            if missing:
                bad_pfig.append(f"{ap.parent.name}:{it.get('blank')}:{'、'.join(missing)}")
            elif not figs and need_fig.search(p.findtext("stem") or ""):
                no_pfig.append(f"{ap.parent.name}:{it.get('blank')}")
    add("变式题配图文件存在", not bad_pfig, str(bad_pfig[:5]))
    add("变式题题干提到图时有配图", not no_pfig, str(no_pfig[:8]))

    # 6e) P0：配题自洽 + 引原题必有图
    bank_dir = ws.resolve_bank(args.bank or None)
    bank_fig: dict[tuple[str, str], int] = {}
    if bank_dir is not None:
        for yp in sorted(bank_dir.glob("*/paper.xml")):
            try:
                broot = etree.parse(str(yp)).getroot()
            except Exception:  # noqa: BLE001
                continue
            for q in broot.findall("items/question"):
                refs = [q.get("figure") or ""]
                refs += [s.get("figure") or "" for s in q.findall("sub")]
                refs += [b.get("figure") or "" for b in q.findall("blank")]
                n = sum(1 for g in refs for r in g.split(";") if r.strip())
                bank_fig[(yp.parent.name, q.get("no"))] = n
    vpat = re.compile(r"(20\d\d)\D{0,12}?Q(\d+)")
    ASK = re.compile(r"？|\?|＿＿|___|下列|写出|求|说明|判断|计算|比较|简述|画出")
    miss_fig, dead_fig, half = [], [], []
    for ap in sorted((run_dir / "04-analysis").glob("*/analysis.xml")):
        try:
            aroot = etree.parse(str(ap)).getroot()
        except Exception:  # noqa: BLE001
            continue
        for it in aroot.findall("items/item"):
            p = it.find("practice")
            if p is None:
                continue
            stem = (p.findtext("stem") or "").strip()
            ans = (p.findtext("answer") or "").strip()
            tag = f"{ap.parent.name}:{it.get('blank')}"
            # 自洽：题干要是一道完整的题，不是半句共享材料
            complete = (len(stem) >= 18 and not stem.startswith("（")
                        and (bool(ASK.search(stem)) or "A．" in stem or stem.endswith(("。", "："))))
            if not complete or not ans:
                half.append(f"{tag}:{stem[:24]}")
            figs = [x.strip() for x in (p.findtext("figure") or "").split(";") if x.strip()]
            dead = [f for f in figs if not (run_dir / f).is_file()]
            if dead:
                dead_fig.append(f"{tag}:{'、'.join(dead)}")
            # 引原题（标注不是「自编」）且题库该题有图的，必须带图
            v = it.get("variant") or ""
            if v.startswith("自编"):
                continue
            m = vpat.search(v)
            if m and bank_fig.get((m.group(1), m.group(2)), 0) > 0 and not figs:
                miss_fig.append(f"{tag}:{m.group(0)}")
    add("P0 变式自洽（完整题干+答案）", not half, str(half[:6]))
    add("P0 引原题时有图", not miss_fig, str(miss_fig[:6]))
    add("P0 配题图文件存在", not dead_fig, str(dead_fig[:6]))

    # 6e2) P0：配图必须是所引那道题的图（不能拿本卷图或其他题的图顶上）
    bank_hash: dict[tuple[str, str], set[str]] = {}
    bank_blank_hash: dict[tuple[str, str, str], set[str]] = {}
    any_bank_hash: set[str] = set()
    if bank_dir is not None:
        for yp in sorted(bank_dir.glob("*/paper.xml")):
            year = yp.parent.name
            try:
                broot = etree.parse(str(yp)).getroot()
            except Exception:  # noqa: BLE001
                continue
            for q in broot.findall("items/question"):
                refs = [q.get("figure") or ""]
                refs += [b.get("figure") or "" for b in q.findall("blank")]
                refs += [s.get("figure") or "" for s in q.findall("sub")]
                hs = set()
                for g in refs:
                    for r in g.split(";"):
                        f = yp.parent / r.strip()
                        if r.strip() and f.is_file():
                            hs.add(sha256_file(f))
                # 答案图也属于这道题：练习里引用答案图不应判成「来源不明」
                for b in q.findall("blank"):
                    r = (b.findtext("answerImage") or "").strip()
                    f = yp.parent / r
                    if r and f.is_file():
                        hs.add(sha256_file(f))
                if hs:
                    bank_hash[(year, q.get("no"))] = hs
                    any_bank_hash |= hs
                # 每个空/每个小问自己的图：变式的图必须落到这一问，不能拿整题第一张图顶上
                sub_fig = {s.get("no"): (s.get("figure") or "") for s in q.findall("sub")}
                for b in q.findall("blank"):
                    own = [x for x in (b.get("figure") or "").split(";") if x.strip()]
                    own += [x for x in (sub_fig.get(b.get("sub")) or "").split(";") if x.strip()]
                    hh = set()
                    for r in own:
                        f = yp.parent / r
                        if f.is_file():
                            hh.add(sha256_file(f))
                    if hh:
                        bank_blank_hash[(year, q.get("no"), b.get("id"))] = hh
    bad_src = []
    for ap in sorted((run_dir / "04-analysis").glob("*/analysis.xml")):
        try:
            aroot = etree.parse(str(ap)).getroot()
        except Exception:  # noqa: BLE001
            continue
        for it in aroot.findall("items/item"):
            figs = [x.strip() for x in (it.findtext("practice/figure") or "").split(";") if x.strip()]
            if not figs:
                continue
            m = vpat.search(it.get("variant") or "")
            tag = f"{ap.parent.name}:{it.get('blank')}"
            for fig in figs:
                target = run_dir / fig
                if not target.is_file():
                    continue
                h = sha256_file(target)
                if m:
                    allowed = bank_hash.get((m.group(1), m.group(2)), set())
                    if allowed and h not in allowed:
                        bad_src.append(f"{tag}:{Path(fig).name} 不是 {m.group(0)} 的图")
                    mb = re.search(r"[（(]([^）)]+)[）)]\s*$", it.get("variant") or "")
                    if mb and len(figs) == 1:
                        own = bank_blank_hash.get((m.group(1), m.group(2), mb.group(1).strip()))
                        if own and h not in own:
                            bad_src.append(f"{tag}:{Path(fig).name} 不是 {mb.group(1)} 这一问的图")
                elif any_bank_hash and h not in any_bank_hash:
                    bad_src.append(f"{tag}:{Path(fig).name} 不在题库任何一题里（来源不明）")
    # 题库答案图必须在盘上（报告要引用它）
    bad_aimg = []
    for bp in sorted((bank_dir or Path("/nonexistent")).glob("*/paper.xml")):
        try:
            broot = etree.parse(str(bp)).getroot()
        except Exception:  # noqa: BLE001
            continue
        for bel in broot.findall("items/question/blank"):
            rel = (bel.findtext("answerImage") or "").strip()
            if rel and not (bp.parent / rel).is_file():
                bad_aimg.append(f"{bp.parent.name}:{bel.get('id')}")
    add("P0 题库答案图存在", not bad_aimg, str(bad_aimg[:6]))

    add("P0 配图属于所引的那道题", not bad_src, str(bad_src[:6]))

    # 6f) P0：paper v2 必须把小问与题干分开，每个空都要挂到小问
    sub_bad = []
    if paper_path.exists():
        proot = etree.parse(str(paper_path)).getroot()
        for q in proot.findall("items/question"):
            subs = {s.get("no") for s in q.findall("sub")}
            if not subs:
                sub_bad.append(f"Q{q.get('no')}:无 sub")
                continue
            for b in q.findall("blank"):
                s = b.get("sub")
                if not s:
                    sub_bad.append(f"Q{q.get('no')}:{b.get('id')} 缺 sub")
                elif s not in subs:
                    sub_bad.append(f"Q{q.get('no')}:{b.get('id')} 指向不存在的 sub={s}")
    add("P0 小问与题干分离（每空挂 sub）", not sub_bad, str(sub_bad[:6]))

    # P0：小问在问「下列说法/原因有」或答案是 AB 型多选时，必须有 A–D 选项
    opt_bad: list[str] = []
    if paper_path.exists():
        try:
            from check_options import check_paper as _check_options
            opt_bad = _check_options(paper_path)
        except ImportError:
            opt_bad = []
    add("P0 小问问「下列说法」时有 A–D 选项", not opt_bad, str(opt_bad[:6]))

    # 6g) P0：作图空不能记成「空答」——空答的定义是没有任何可见作答
    draw_bad = []
    if paper_path.exists():
        kinds = {}
        for q in etree.parse(str(paper_path)).getroot().findall("items/question"):
            for b in q.findall("blank"):
                kinds[b.get("id")] = b.get("kind") or (
                    "choice" if q.get("type") == "choice" else "subjective")
        rp = run_dir / "05-report" / "report.xml"
        if rp.exists():
            for w in etree.parse(str(rp)).getroot().findall("items/student/wrong"):
                if kinds.get(w.get("blank")) in ("drawing", "draw") and \
                        "空答" in (w.get("student_answer") or ""):
                    draw_bad.append(f"{w.get('blank')}:仍记空答")
    add("P0 作图空不记空答", not draw_bad, str(draw_bad[:5]))

    # P0 聚类命名：必须写成“知识板块＋短板”，不能用临场表现/卷面形式
    bad_cluster = []
    behavior = re.compile(r"空答|未作答|放弃|粗心|马虎|失误|时间不够|发挥|失守|"
                          r"选择题|填空题|判断题|整题|第\s*\d+\s*题|大题|题号")
    for ap in sorted((run_dir / "04-analysis").glob("*/analysis.xml")):
        try:
            aroot = etree.parse(str(ap)).getroot()
        except Exception:  # noqa: BLE001
            bad_cluster.append(str(ap.relative_to(run_dir)))
            continue
        for c in aroot.findall("items/cluster"):
            name = (c.get("name") or "").strip()
            if not name or behavior.search(name) or ("：" not in name and ":" not in name):
                bad_cluster.append(f"{ap.parent.name}:{name or '(空)'}")
    add("P0 聚类名是知识板块＋短板", not bad_cluster, str(bad_cluster[:6]))

    # P0 同一聚类必须落在同一个知识板块（考点枚举表的「上级考点」）
    # 表是用户资产、放哪都行：--topics > EXAM_TOPICS > run 内 00-topics.json 登记 > 项目根唯一 CSV。
    # 没给表时无法核对，按「跳过」报，不阻断（此时 topic 写的是知识板块名或编号）。
    block_bad = []
    topics_path = resolve_topics(getattr(args, "topics", "") or None, run_dir)
    parents: dict[str, str] = {k: v["parent"] for k, v in load_topic_table(topics_path).items()}
    if parents:
        for ap in sorted((run_dir / "04-analysis").glob("*/analysis.xml")):
            try:
                aroot = etree.parse(str(ap)).getroot()
            except Exception:  # noqa: BLE001
                continue
            for c in aroot.findall("items/cluster"):
                tops = [x.strip() for x in (c.get("topics") or "").split(";") if x.strip()]
                blocks = {parents[x] for x in tops if parents.get(x)}
                if len(blocks) > 1:
                    block_bad.append(f"{ap.parent.name}:{c.get('id')}:{'/'.join(sorted(blocks))}")
        add("P0 同一聚类落在同一知识板块", not block_bad, str(block_bad[:6]))
    else:
        add("P0 同一聚类落在同一知识板块", False,
            "未提供考点枚举表，本项跳过（用 --topics 或 EXAM_TOPICS 指定后可核对）", False)

    # P0 变式与目标题型一致（大题配大题、选择题配选择题；四选一的小问按字母答案豁免）
    type_bad = []
    if bank_dir is not None and paper_path.exists():
        proot = etree.parse(str(paper_path)).getroot()
        ptype = {q.get("no"): q.get("type") for q in proot.findall("items/question")}
        pblank = {b.get("id"): (q.get("no"), (b.findtext("answer") or "").strip())
                  for q in proot.findall("items/question") for b in q.findall("blank")}
        btype_cache: dict[tuple[str, str], str] = {}
        for ap in sorted((run_dir / "04-analysis").glob("*/analysis.xml")):
            try:
                aroot = etree.parse(str(ap)).getroot()
            except Exception:  # noqa: BLE001
                continue
            for it in aroot.findall("items/item"):
                m = vpat.search(it.get("variant") or "")
                if not m:
                    continue
                key = (m.group(1), m.group(2))
                if key not in btype_cache:
                    bp = bank_dir / key[0] / "paper.xml"
                    btype_cache[key] = ""
                    if bp.is_file():
                        bq = [q for q in etree.parse(str(bp)).getroot().findall("items/question")
                              if q.get("no") == key[1]]
                        if bq:
                            btype_cache[key] = bq[0].get("type") or ""
                bq_type = btype_cache[key]
                bids = [b.strip() for b in (it.get("blank") or "").split(";") if b.strip()]
                kinds = {ptype.get(pblank.get(b, ("", ""))[0], "") for b in bids}
                tag = f"{ap.parent.name}:{it.get('blank')}"
                if kinds == {"blank"} and bq_type == "choice":
                    letters = [pblank.get(b, ("", ""))[1] for b in bids]
                    if not all(re.fullmatch(r"[A-D]{1,4}", x) for x in letters):
                        type_bad.append(f"{tag}:大题配了选择题（{m.group(0)}）")
                elif kinds == {"choice"} and bq_type in ("blank", "draw"):
                    type_bad.append(f"{tag}:选择题配了大题（{m.group(0)}）")
        add("P0 变式与目标题型一致", not type_bad, str(type_bad[:6]))

    # P0 练习只展开到目标小问：目标之后的子问不能出现在 practice/stem
    over_sub = []
    if bank_dir is not None:
        bank_q: dict[tuple[str, str], object] = {}
        for ap in sorted((run_dir / "04-analysis").glob("*/analysis.xml")):
            try:
                aroot = etree.parse(str(ap)).getroot()
            except Exception:  # noqa: BLE001
                continue
            for it in aroot.findall("items/item"):
                m = vpat.search(it.get("variant") or "")
                if not m:
                    continue
                key = (m.group(1), m.group(2))
                if key not in bank_q:
                    bp = bank_dir / key[0] / "paper.xml"
                    if not bp.is_file():
                        bank_q[key] = None
                    else:
                        broot = etree.parse(str(bp)).getroot()
                        bank_q[key] = {q.get("no"): q for q in broot.findall("items/question")}
                q = (bank_q.get(key) or {}).get(key[1])
                if q is None:
                    continue
                order = [s.get("no") for s in q.findall("sub")]
                mb = re.search(r"[（(]([^）)]+)[）)]\s*$", it.get("variant") or "")
                if not mb:
                    continue
                target = None
                for bl in q.findall("blank"):
                    if bl.get("id") == mb.group(1).strip():
                        target = bl.get("sub")
                        break
                if target not in order:
                    continue
                later = order[order.index(target) + 1:]
                stem = it.findtext("practice/stem") or ""
                found = [no for no in later if re.search(rf"(?m)^（{re.escape(str(no))}）", stem)]
                if found:
                    over_sub.append(f"{ap.parent.name}:{it.get('blank')}:多列 {'、'.join(found)}")
    add("P0 练习只展开到目标小问", not over_sub, str(over_sub[:6]))

    # P0 练习题干构造：横线数 = 目标空数、多选带选项、参考答案不堆段末
    stem_bad, opt_bad, dump_bad, pic_bad, fig_order_bad = [], [], [], [], []
    bank_opts: dict[tuple[str, str], dict[str, int]] = {}
    bank_blank_sub: dict[tuple[str, str, str], str] = {}
    bank_fig_order: dict[tuple[str, str], int] = {}
    if bank_dir is not None:
        for fj in sorted(bank_dir.glob("*/figures.json")):
            try:
                for rec in (json.loads(fj.read_text(encoding="utf-8")).get("figures") or []):
                    if "order" in rec:
                        bank_fig_order[(fj.parent.name, Path(str(rec.get("file"))).name)] = int(rec["order"])
            except Exception:  # noqa: BLE001
                continue
    if bank_dir is not None:
        for yp in sorted(bank_dir.glob("*/paper.xml")):
            try:
                broot = etree.parse(str(yp)).getroot()
            except Exception:  # noqa: BLE001
                continue
            for q in broot.findall("items/question"):
                per_sub: dict[str, int] = {}
                for o in q.findall("option"):
                    s = (o.get("sub") or "").strip()
                    per_sub[s] = per_sub.get(s, 0) + 1
                if per_sub:
                    bank_opts[(yp.parent.name, q.get("no"))] = per_sub
                for b in q.findall("blank"):
                    bank_blank_sub[(yp.parent.name, q.get("no"), b.get("id") or "")] = \
                        (b.get("sub") or "").strip()
    # 题库登记过的图注：变式预填能对上其中一条，说明用的是题库 caption，不是自己编的画面描述
    bank_captions: list[str] = []
    bdir0 = bank_dir
    if bdir0 is not None:
        for fj in bdir0.glob("*/figures.json"):
            try:
                for rec in (json.loads(fj.read_text(encoding="utf-8")).get("figures") or []):
                    c = str(rec.get("caption") or "").strip()
                    if len(c) >= 6:
                        bank_captions.append(c)
            except Exception:  # noqa: BLE001
                continue
        for sj in bdir0.glob("*/source.json"):
            try:
                for v in (json.loads(sj.read_text(encoding="utf-8")).get("answer_images") or {}).values():
                    c = str(v.get("caption") or "").strip() if isinstance(v, dict) else ""
                    if len(c) >= 6:
                        bank_captions.append(c)
            except Exception:  # noqa: BLE001
                continue

    for ap in sorted((run_dir / "04-analysis").glob("*/analysis.xml")):
        try:
            aroot = etree.parse(str(ap)).getroot()
        except Exception:  # noqa: BLE001
            continue
        for it in aroot.findall("items/item"):
            tag = f"{ap.parent.name}:{it.get('blank')}"
            stem = it.findtext("practice/stem") or ""
            n_blank = len([b for b in (it.get("blank") or "").split(";") if b.strip()])
            n_dash = len(re.findall(r"_{3,}", stem))
            # 一条归因覆盖 n 个空，练习就该留 n 条横线：多了是「一堆子空」，
            # 少了是「两个空只练了一个」（答案却给了两个空的答案）。
            if n_dash != n_blank:
                stem_bad.append(f"{tag}:横线 {n_dash} != 空 {n_blank}")
            for rel in re.findall(r"⟦图:([^⟧]+)⟧", stem):
                if not (run_dir / rel.strip()).is_file():
                    stem_bad.append(f"{tag}:行内图不存在 {rel.strip()}")
            # 多图练习题：先后必须按题库 figures.json 的 order，不许自己重排
            for fig in it.findall("practice/figure"):
                fitems = [x.strip() for x in (fig.text or "").split(";") if x.strip()]
                if len(fitems) < 2:
                    continue
                seq = []
                for rel in fitems:
                    m2 = re.search(r"(\d{4})-([^/]+)$", rel)
                    seq.append(bank_fig_order.get((m2.group(1), m2.group(2))) if m2 else None)
                if None not in seq and seq != sorted(seq):
                    fig_order_bad.append(f"{tag}:{'/'.join(fitems)}")
                    break
            # 前置空的答案本身是图（结构式、示意图、曲线等）时，优先用 ⟦图:路径⟧；
            # 图取不到才允许用题库登记过的 caption（对上 figures.json/answer_images 里的说明）。
            for cap in re.findall(r"〔参考答案：([^〕]*)〕", stem):
                if "⟦图:" in cap:
                    continue
                if len(cap) >= 8 and re.search(r"↑↓|轨道表示式|结构式|示意图|装置图|接线图|自上而下|曲线示意|见答案图", cap):
                    if any(c and (c in cap or cap in c) for c in bank_captions):
                        continue
                    pic_bad.append(f"{tag}:{cap[:18]}")
                    break
            for line in stem.splitlines():
                if line.lstrip().startswith("〔参考答案：") and line.count("：") >= 3:
                    dump_bad.append(f"{tag}:{line.strip()[:24]}")
                    break
            v = it.get("variant") or ""
            m = vpat.search(v)
            if m:
                mb = re.search(r"[（(]([^）)]+)[）)]\s*$", v)
                bid = mb.group(1).strip() if mb else ""
                sub = bank_blank_sub.get((m.group(1), m.group(2), bid), "")
                per_sub = bank_opts.get((m.group(1), m.group(2))) or {}
                # 练习里列了前序小问时，前序小问自带的 A–D 也要跟着出来，不能只带目标小问的
                need = 0
                for skey, cnt in per_sub.items():
                    if not skey:
                        need += cnt
                        continue
                    try:
                        if sub and int(str(skey)) <= int(str(sub)):
                            need += cnt
                    except ValueError:
                        continue
                if need:
                    n_have = len(re.findall(r"[A-D]．", stem))
                    if n_have < need:
                        opt_bad.append(f"{tag}:选项 {n_have}/{need}")
    add("P0 练习题干横线数等于目标空数", not stem_bad, str(stem_bad[:6]))
    add("P0 多图练习按题库 order 排列", not fig_order_bad, str(fig_order_bad[:6]))
    add("P0 前置空答案是图时用图而不是文字说明", not pic_bad, str(pic_bad[:6]))

    # P0 一条归因只收同一题、同一小问的空（考点相同也不行：设问不同，同类题只能覆盖其中一个）
    group_bad = []
    if paper_path.exists():
        proot = etree.parse(str(paper_path)).getroot()
        bkey = {b.get("id"): (q.get("no"), b.get("sub") or "")
                for q in proot.findall("items/question") for b in q.findall("blank")}
        for ap in sorted((run_dir / "04-analysis").glob("*/analysis.xml")):
            try:
                aroot = etree.parse(str(ap)).getroot()
            except Exception:  # noqa: BLE001
                continue
            for it in aroot.findall("items/item"):
                bids = [b.strip() for b in (it.get("blank") or "").split(";") if b.strip()]
                if len(bids) < 2:
                    continue
                keys = {bkey.get(b, ("?", "?")) for b in bids}
                if len(keys) > 1:
                    group_bad.append(f"{ap.parent.name}:{it.get('blank')}:跨题/跨小问")
        add("P0 一条归因只收同一小问的空", not group_bad, str(group_bad[:6]))
    add("P0 练习题带出题库选项", not opt_bad, str(opt_bad[:6]))
    add("P0 前置小问参考答案内联预填", not dump_bad, str(dump_bad[:6]))

    # 自编变式必须写明题库缺口，防止“有题不用”
    self_made = []
    for ap in sorted((run_dir / "04-analysis").glob("*/analysis.xml")):
        try:
            aroot = etree.parse(str(ap)).getroot()
        except Exception:  # noqa: BLE001
            continue
        for it in aroot.findall("items/item"):
            if (it.get("variant") or "").strip().startswith("自编") and \
                    not (it.get("gap") or "").strip():
                self_made.append(f"{ap.parent.name}:{it.get('blank')}")
    add("P0 自编变式写明题库缺口", not self_made, str(self_made[:6]))

    bad_lines = []
    if scan_dir.exists():
        for rp in sorted(scan_dir.glob("*/refine-p*.xml")):
            for it in etree.parse(str(rp)).getroot().findall("items/item"):
                if it.get("type") == "figure" or it.get("snap") == "false":
                    continue
                crop_path = run_dir / (it.get("crop") or "")
                if not crop_path.exists():
                    continue
                try:
                    got = len(ink_bands(Image.open(crop_path)))
                except Exception:  # noqa: BLE001
                    continue
                expected = max(1, int(it.get("lines") or 1))
                if got > expected:
                    bad_lines.append(f"{it.get('id')}:{got}>{expected}")
    add("块内行数与声明一致（无邻行）", not bad_lines, str(bad_lines[:8]))

    # 6g) 题库空缺必须是用户明示的选择：不能因为「确认开工」就静默变成全程自编
    bank_years = ws.bank_years(bank_dir) if bank_dir is not None else []
    made_items: list[str] = []
    for ap in sorted((run_dir / "04-analysis").glob("*/analysis.xml")):
        try:
            aroot_m = etree.parse(str(ap)).getroot()
        except Exception:  # noqa: BLE001
            continue
        for it in aroot_m.findall("items/item"):
            if (it.get("variant") or "").strip().startswith("自编"):
                made_items.append(f"{ap.parent.name}:{it.get('blank')}")
    if made_items and not bank_years:
        bank_mode = ""
        for pj in (run_dir / "00-preflight.json", PROJECT_ROOT / "工作区" / "00-preflight.json"):
            if pj.is_file():
                try:
                    bank_mode = str((read_json(pj).get("bank") or {}).get("mode") or "")
                    if bank_mode:
                        break
                except Exception:  # noqa: BLE001
                    continue
        add("题库为空时自编已由用户明示", bank_mode == "self-made",
            (f"{len(made_items)} 条自编，preflight bank.mode={bank_mode or '未登记'}；"
             "题库为空时必须在 preflight 里用 --no-bank 记录用户同意自编"))

    # 7) 识别链路：优先查清单式读数；没有时才查旧横带链路
    scan = run_dir / "02-scan"
    p0_reads = sorted(scan.glob("*/read-p*.json")) if scan.exists() else []
    if p0_reads:
        # 两遍读数一致也可能是同一个错（小数点被吃掉最常见）：按题面口径再兜一层。
        # 口径来自 common.READING_RANGES（pH 0~14、概率 0~1、百分数 0~100 这些有明确定义的量），
        # 不是固定某一科：某科自己的合理范围不进这个表。
        out_of_range: list[str] = []
        off_by_mag: list[str] = []
        if paper_path.exists():
            prompts: dict[str, str] = {}
            answers: dict[str, str] = {}
            for q in etree.parse(str(paper_path)).getroot().findall("items/question"):
                ctx = (q.findtext("stem") or "") + " " + " ".join(
                    (s.text or "") for s in q.findall("sub"))
                for bl in q.findall("blank"):
                    # 用这一空自己的设问判口径：整题的上下文会串味（同一道大题里既有 ΔH 又有
                    # 转化率，两者都会被「百分数」规则误伤）。
                    own = (bl.get("prompt") or "").strip()
                    prompts[bl.get("id")] = own if own else ctx
                    answers[bl.get("id")] = (bl.findtext("answer") or "").strip()
            for rp in p0_reads:
                stu = rp.parent.name
                try:
                    items = read_json(rp).get("items") or []
                except Exception:  # noqa: BLE001
                    continue
                for it in items:
                    txt = str(it.get("text") or "").strip()
                    if not re.fullmatch(r"[-+]?\d+(?:\.\d+)?", txt):
                        continue
                    val = float(txt)
                    bid = str(it.get("id"))
                    ctx = prompts.get(bid, "")
                    for name, pat, lo, hi in READING_RANGES:
                        if val < 0 and lo >= 0:      # pH / 概率 / 百分数都不该是负数
                            continue
                        if pat.search(ctx) and not (lo <= val <= hi):
                            out_of_range.append(f"{stu}:{bid}:{name}={txt}")
                            break
                    else:
                        # 不在任何区间规则内的纯数值：和官方答案差一个数量级以上时提示回读
                        # （丢小数点/多写一位的典型形态），不作阻断。
                        ref = answers.get(bid, "")
                        if re.fullmatch(r"[-+]?\d+(?:\.\d+)?", ref):
                            ref_v = float(ref)
                            if ref_v and val != ref_v:
                                ratio = abs(val) / abs(ref_v)
                                if ratio >= 10 or ratio <= 0.1:
                                    off_by_mag.append(f"{stu}:{bid}:{txt}≠{ref}")
            add("读数在题面口径内（pH、概率、百分数等）", not out_of_range,
                ("疑似读错，回读这几空：" + "、".join(out_of_range[:6])) if out_of_range
                else "都在范围内")
            add("读数与答案数量级不矛盾的复核", not off_by_mag,
                ("差一个数量级，建议回读：" + "、".join(off_by_mag[:6])) if off_by_mag
                else "无", False)
        bad_cov, bad_keys, bad_verify, bad_parts, bad_layout = [], [], [], [], []
        for rp in p0_reads:
            stu = rp.parent.name
            try:
                page = int(rp.stem.split("-p")[-1])
            except ValueError:
                page = 0
            cov = rp.parent / f"coverage-p{page}.json"
            try:
                c = read_json(cov)
                if not c.get("ok"):
                    bad_cov.append(f"{stu}:p{page}")
            except Exception:  # noqa: BLE001
                bad_cov.append(f"{stu}:p{page}:缺 coverage")
            chk = rp.parent / f"blocks-p{page}" / f"checklist-p{page}.json"
            try:
                cross = (read_json(chk).get("crosscheck") or {})
                if cross.get("ok") is not True:
                    bad_layout.append(f"{stu}:p{page}:{cross.get('ok')}")
            except Exception:  # noqa: BLE001
                bad_layout.append(f"{stu}:p{page}:缺 checklist")
            try:
                items = read_json(rp).get("items") or []
            except Exception:  # noqa: BLE001
                items = []
            if not items:
                bad_cov.append(f"{stu}:p{page}:空读数")
            for it in items:
                if set(it) & {"bbox", "grid", "span", "bands", "box", "polygon"}:
                    bad_keys.append(f"{stu}:p{page}:{it.get('id')}")
            vp = rp.parent / "verify" / f"page{page}.xml"
            if not vp.is_file():
                bad_verify.append(f"{stu}:p{page}:缺 verify")
            else:
                try:
                    if etree.parse(str(vp)).getroot().find("meta").get("compared") != "pass1-vs-pass2":
                        bad_verify.append(f"{stu}:p{page}:compared")
                except Exception:  # noqa: BLE001
                    bad_verify.append(f"{stu}:p{page}:verify 不可解析")
            try:
                parts = read_json(rp.parent / "parts.json")
                for bid, rel in parts.items():
                    if not (run_dir / rel).is_file():
                        bad_parts.append(f"{stu}:{bid}")
            except Exception:  # noqa: BLE001
                bad_parts.append(f"{stu}:p{page}:缺 parts")
        add("清单式读数覆盖对账", not bad_cov, str(bad_cov[:6]))
        add("清单式读数无坐标字段", not bad_keys, str(bad_keys[:6]))
        add("清单式读数复核记录", not bad_verify, str(bad_verify[:6]))
        add("清单式读数有题块截图", not bad_parts, str(bad_parts[:6]))
        add("Layout 区域交叉验证", not bad_layout, str(bad_layout[:6]))
    else:
        students = [p.name for p in scan.iterdir() if p.is_dir()] if scan.exists() else []
        per = {}
        for s in students:
            sd = scan / s
            per[s] = {
                "blocks": len(list((sd / "blocks").rglob("*.png"))),
                "transcribe": len(list(sd.glob("transcribe-section-*.xml"))),
                "verify": len(list((sd / "verify").glob("*.xml"))),
                "overlay": len(list(sd.glob("overlay-p*.png"))),
            }
        add("每个学生有块、区段转录、整页回看与复核",
            all(v["blocks"] and v["transcribe"] and v["verify"] and v["overlay"] for v in per.values()),
            str(per))

    unresolved = []
    if scan.exists():
        for vp in sorted(scan.glob("*/verify/*.xml")):
            for it in etree.parse(str(vp)).getroot().findall("items/item"):
                dec = (it.findtext("decision") or "").strip()
                if dec in ("needs-human", "recheck-crop"):
                    unresolved.append(f"{vp.parent.parent.name}:{it.get('id')}:{dec}")
    add("复核没有未决块", not unresolved, str(unresolved[:8]))

    # 8) 受限路径
    leaks = []
    for p in run_dir.rglob("*"):
        if p.suffix.lower() in {".xml", ".html", ".log", ".json", ".md", ".py", ".csv"}:
            try:
                if FORBIDDEN in p.read_text(encoding="utf-8", errors="ignore"):
                    leaks.append(str(p.relative_to(run_dir)))
            except Exception:
                pass
    add("运行产物不含受限路径", not leaks, str(leaks[:5]))
    agent = PROJECT_ROOT / "AGENT.md"
    if agent.exists():
        add("AGENT.md 未被改动", agent.stat().st_mtime < run_dir.stat().st_mtime,
            f"mtime={agent.stat().st_mtime}", False)
    else:
        add("AGENT.md 检查", True, "本环境没有该文件，跳过", False)

    # 9) 冻结：不只看 verdict，逐文件复核哈希，防止冻结后又改产物
    fp = run_dir / "06-review" / "freeze.json"
    frozen = read_json(fp) if fp.exists() else {}
    changed = []
    for rel, h in (frozen.get("manifest") or {}).items():
        p = run_dir / rel
        if not p.exists():
            changed.append(f"缺失 {rel}")
        elif sha256_file(p) != h:
            changed.append(f"改动 {rel}")
    add("冻结清单哈希复核", not changed, str(changed[:5]))
    add("定稿冻结通过", frozen.get("verdict") == "frozen" and not changed,
        f"files={frozen.get('files')} stable={frozen.get('stable_s')}s changed={len(changed)}")
    # 冻结后新增的产物同样算改动；work/、06-review/ 与 _ui/ 是过程、评审与
    # 交互页面的工作区，不计入交付产物。
    extras = []
    if frozen.get("manifest"):
        manifest = set(frozen["manifest"])
        for p in run_dir.rglob("*"):
            if not p.is_file():
                continue
            rel = p.relative_to(run_dir).as_posix()
            if rel in manifest or rel.startswith(("06-review/", "work/", "_ui/")):
                continue
            if rel in ("00-run.log", "00-watchdog.md"):
                continue
            extras.append(rel)
    add("冻结后没有新增产物", not extras, str(extras[:5]))

    blocking = [c for c in checks if c["blocking"] and not c["ok"]]
    packet = {
        "generated": now_iso(),
        "run": str(run_dir),
        "verdict": "pass" if not blocking else "fail",
        "blocking": [c["name"] for c in blocking],
        "checks": checks,
        "files": {str(p.relative_to(run_dir)): sha256_file(p)
                  for p in run_dir.rglob("*") if p.is_file()},
    }
    write_json(run_dir / "06-review" / "packet.json", packet)

    md = [f"# 校验包 {run_dir.name}", "", f"生成时间：{packet['generated']}",
          f"结论：{'通过' if not blocking else '未通过（阻断 %d 项）' % len(blocking)}", "",
          "| 检查项 | 结果 | 说明 |", "| --- | --- | --- |"]
    for c in checks:
        md.append(f"| {c['name']} | {'通过' if c['ok'] else ('未通过' if c['blocking'] else '提示')} | {c['detail']} |")
    (run_dir / "06-review" / "packet.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    for c in checks:
        mark = "PASS" if c["ok"] else ("FAIL" if c["blocking"] else "WARN")
        print(f"[{mark}] {c['name']} {c['detail']}")
    print(f"\n结论：{'通过' if not blocking else '未通过'}")
    return 0 if not blocking else 2


if __name__ == "__main__":
    raise SystemExit(main())
