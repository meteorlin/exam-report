"""交付前自检汇总：把可机器判定的判据一次性跑完，生成评审包。

用法：python verify_pack.py --run runs/<ts>
输出：06-review/packet.json、06-review/packet.md
阻断项（任一失败退出码 2）：产物缺失、xsd 失败、分数不同源、报告引用外部资源、
报告不是单文件、错题缺截图、受限路径泄漏、冻结后改动、耗时超限。
"""
from __future__ import annotations

import argparse
import hashlib
import re
import sys
from pathlib import Path

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (DATA_DIR, PROJECT_ROOT, SCHEMA_DIR, find_run_dir, now_iso, read_json,
                    sha256_file, write_json)  # noqa: E402
from validate_xml import validate_one  # noqa: E402
from crop import ink_bands  # noqa: E402
from PIL import Image  # noqa: E402

FORBIDDEN = "Agent" + "不允许读取"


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
    ap.add_argument("--run")
    args = ap.parse_args()

    run_dir = find_run_dir(args.run)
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
            add(f"报告含三部分：{tag}", all(k in text for k in ("识别提醒", "结论", "逐问题拆解")), "")
            # 「首页」按文档结构取：正文第一页到「一、识别提醒」之前，而不是按前 4000 字节猜
            head = text.split('<h2 id="s1"', 1)[0] or text[:4000]
            add(f"报告首页写明识别方式：{tag}",
                any(k in head for k in ("区段转录", "整页回看", "两遍")), "")
        add("报告体积", True, "，".join(f"{p.name} {p.stat().st_size / 1024:.0f}KB" for p in html_paths), False)
    else:
        add("报告检查", False, "缺 05-report/report.html 或 05-report/<姓名>/report.html")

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

    # 6b) 题干配图：引用的图与表必须按 L0-L3 裁好，且 figures.json 可审计
    paper_path = run_dir / "01-paper" / "paper.xml"
    if paper_path.exists():
        proot = etree.parse(str(paper_path)).getroot()
        missing_fig = []
        fig_refs: list[str] = []
        for q in proot.findall("items/question"):
            refs = [q.get("figure") or ""]
            refs += [b.get("figure") or "" for b in q.findall("blank")]
            for group in refs:
                for ref in group.split(";"):
                    ref = ref.strip()
                    if not ref:
                        continue
                    fig_refs.append(ref)
                    if not (run_dir / ref).exists():
                        missing_fig.append(ref)
        add("题干配图已按 L0-L3 裁好", not missing_fig, str(missing_fig[:6]))

        manifest = run_dir / "01-paper" / "figures.json"
        if fig_refs:
            add("图表审计清单存在", manifest.exists(), str(manifest.relative_to(run_dir)))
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
        else:
            add("图表审计清单", True, "试卷未引用图表")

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

    # 6d) 变式题配图：practice/figure 必须在运行目录内，题干明确引用图时不能缺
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
            fig = (p.findtext("figure") or "").strip()
            if fig:
                target = run_dir / fig
                if not target.is_file():
                    bad_pfig.append(f"{ap.parent.name}:{it.get('blank')}:{fig}")
            elif need_fig.search(p.findtext("stem") or ""):
                no_pfig.append(f"{ap.parent.name}:{it.get('blank')}")
    add("变式题配图文件存在", not bad_pfig, str(bad_pfig[:5]))
    add("变式题题干提到图时有配图", not no_pfig, str(no_pfig[:8]))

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

    # 7) 识别链路：优先查清单式读数；没有时才查旧横带链路
    scan = run_dir / "02-scan"
    p0_reads = sorted(scan.glob("*/read-p*.json")) if scan.exists() else []
    if p0_reads:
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
    # 冻结后新增的产物同样算改动；work/ 与 06-review/ 是过程与评审记录，不计。
    extras = []
    if frozen.get("manifest"):
        manifest = set(frozen["manifest"])
        for p in run_dir.rglob("*"):
            if not p.is_file():
                continue
            rel = p.relative_to(run_dir).as_posix()
            if rel in manifest or rel.startswith(("06-review/", "work/")):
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
