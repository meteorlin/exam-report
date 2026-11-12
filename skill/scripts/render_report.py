"""报告渲染：report.xml + scores.json + paper.xml + analysis.xml -> 单文件 HTML。

- 图片 base64 内嵌，样式内联，断网可读。
- 数字全部从 scores.json 现算，并与 report.xml 的 @total/@lost、聚类可提分逐项回验。
- 三部分顺序固定：识别提醒、结论、逐问题拆解；整份报告是连续长页，不分页。
用法：python render_report.py --run runs/<ts> [--out 05-report/report.html]
退出码：0 通过；2 一致性检查失败（不静默改数）。
"""
from __future__ import annotations

import argparse
import base64
import html
import re
import sys
from pathlib import Path

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import PROJECT_ROOT, find_run_dir, formula_html as fh, log, read_json, write_json  # noqa: E402

CSS = """
:root{--ink:#1d1d1f;--muted:#666;--line:#d8d8dc;--bg:#fff;--accent:#b3261e;--ok:#1b5e20;--soft:#f6f6f8}
*{box-sizing:border-box}
body{margin:0;background:#ececef;color:var(--ink);font-family:"Source Han Serif SC","Songti SC","SimSun","Microsoft YaHei",serif;line-height:1.75}
.doc{background:var(--bg);max-width:210mm;margin:10mm auto;padding:16mm 15mm 22mm;box-shadow:0 1px 8px rgba(0,0,0,.12)}
.page{background:transparent;width:auto;min-height:0;margin:0;padding:0;box-shadow:none}
.page+.page{margin-top:6mm}
h1{font-size:24pt;margin:0 0 4mm;letter-spacing:.06em}
h2{font-size:16pt;margin:9mm 0 4mm;padding-bottom:2mm;border-bottom:1.4pt solid var(--ink)}
h3{font-size:12.5pt;margin:0 0 2mm}
h4{font-size:10.5pt;margin:3mm 0 1mm;color:#333}
p{margin:1.2mm 0}
.meta{color:var(--muted);font-size:9.5pt}
.banner{background:#fff4e5;border-left:4pt solid #e08a00;padding:3mm 4mm;margin:4mm 0;font-size:10pt}
.banner b{color:#8a4b00}
table{width:100%;border-collapse:collapse;font-size:9.5pt;margin:2mm 0 4mm}
th,td{border:1px solid var(--line);padding:1.6mm 1.8mm;vertical-align:top}
th{background:var(--soft);font-weight:600;text-align:left}
td.num{text-align:right;font-variant-numeric:tabular-nums}
.heat td{text-align:center;padding:1.2mm;font-size:8.5pt}
.heat .q{font-size:8pt;color:#333}
.heat .topic{font-size:7pt;color:#666;display:block}
.heat .lost{outline:1.6pt solid var(--accent);outline-offset:-2pt}
.tag{display:inline-block;font-size:8pt;padding:0 1.4mm;border:1px solid #bbb;border-radius:2px;color:#555;margin-right:1mm}
.card{border:1px solid var(--line);border-radius:2px;padding:5mm 6mm;margin:0 0 6mm;background:#fff}
.card .head{display:flex;justify-content:space-between;align-items:baseline;border-bottom:1px solid var(--line);padding-bottom:1.5mm;margin-bottom:2mm}
.card .score{font-size:10pt;color:var(--accent)}
.card .sub{color:var(--muted);font-size:9.5pt;margin:1mm 0 2mm}
.card .item{border-top:1px dashed #ccc;margin-top:3mm;padding-top:3mm}
.card .item:first-of-type{border-top:0;margin-top:0;padding-top:0}
.card .item h4{margin:0;font-size:11pt}
.field{margin:1.6mm 0;font-size:10pt}
.field .k{color:var(--muted);font-size:9pt}
.answer{background:#f3f8f3;border-left:3pt solid var(--ok);padding:2mm 3mm;margin:2mm 0}
.wrongbox{background:#fdf3f2;border-left:3pt solid var(--accent);padding:2mm 3mm;margin:2mm 0}
.shot{margin:2.5mm 0;text-align:center}
.shot img{max-width:100%;max-height:78mm;border:1px solid #ccc;padding:1.5mm;background:#fff}
.practice{margin-top:3mm;border-top:1px dashed #bbb;padding-top:2.5mm}
.practice .stem{font-size:10pt}
.practice .stem-lead{margin:0 0 1.2mm}
.practice .opt{margin:0.4mm 0;padding-left:1.35em;text-indent:-1.35em;line-height:1.65}
.qstem{white-space:pre-line}
.practice .sol{font-size:9.5pt;color:#222;white-space:pre-line}
.gap{color:#8a4b00;font-size:9pt}
.toc{font-size:10pt;color:var(--muted);line-height:1.7;margin:2mm 0 1mm}
.toc>b{color:var(--ink);font-weight:600;display:block;margin-bottom:0.8mm}
.toc ul{list-style:none;margin:0;padding:0}
.toc>ul>li{margin:0.2mm 0}
.toc>ul>li>a{white-space:nowrap}
.toc a{color:var(--accent);text-decoration:none}
.toc a:hover{text-decoration:underline}
.toc .toc-sub{list-style:decimal;margin:0.6mm 0 1mm 5mm;padding-left:7mm}
.toc .toc-sub li{margin:0.2mm 0}
h2[id],div[id]{scroll-margin-top:8mm}
.small{font-size:8.5pt;color:var(--muted)}
.ok{color:var(--ok)}
.bad{color:var(--accent)}
.split{page-break-before:auto}
@media print{body{background:#fff}.doc{margin:0;box-shadow:none;max-width:none;padding:0}.card{break-inside:avoid}@page{size:A4;margin:14mm}}
"""


def heat_color(rate: float) -> str:
    rate = max(0.0, min(1.0, rate))
    # 0 分红，1 分绿
    r = int(220 - 160 * rate)
    g = int(90 + 120 * rate)
    b = int(85 + 70 * rate)
    return f"rgb({r},{g},{b})"


OPT_RE = re.compile(r"(?:^|[：:；;])\s*([A-Z])\s*[.．、]\s*")


def stem_html(text: str) -> str:
    """题干里的选项标号拆成独立行，其余文字照抄。

    analysis 的 practice/stem 是一个自由字符串，选项写在里面时会被
    排成一段连排。这里按段首或「：」「；」后面的「标号＋标点」断行，只在标号
    至少三个、连续递增且不重复时才拆（A,B,C 或 B,C,D 都算）。标号只取大写字母，
    不对选项个数与字母范围做假设；正文里单独出现的字母不会被拆。
    返回的是可直接嵌入 div 的 HTML 片段。
    """
    t = (text or "").strip()
    marks = list(OPT_RE.finditer(t))
    keys = [m.group(1) for m in marks]
    if len(marks) < 3 or len(set(keys)) != len(keys):
        return fh(t)
    # 只认「连续递增」的同一族标号（A,B,C 或 B,C,D），避免把正文里的单个字母当选项
    base = ord(keys[0])
    if [ord(k) for k in keys] != list(range(base, base + len(keys))):
        return fh(t)
    lead = t[:marks[0].start(1)].rstrip("：:；;、 ")
    out = [f'<div class="stem-lead">{fh(lead)}</div>'] if lead else []
    for i, m in enumerate(marks):
        end = marks[i + 1].start(1) if i + 1 < len(marks) else len(t)
        body = t[m.end():end].strip().rstrip("；;、 ")
        out.append(f'<div class="opt"><b>{m.group(1)}．</b>{fh(body)}</div>')
    return "".join(out)


def read_paper(path: Path):
    root = etree.parse(str(path)).getroot()
    questions = {}
    for q in root.findall("items/question"):
        no = q.get("no")
        questions[no] = {
            "no": no, "type": q.get("type"), "points": float(q.get("points")),
            "stem": q.findtext("stem") or "",
            "options": [(o.get("key"), o.text or "") for o in q.findall("option")],
            "page": int(q.get("page")),
            "blanks": {b.get("id"): {"answer": b.findtext("answer") or "",
                                     "points": float(b.get("points")),
                                     "topic": b.get("topic"),
                                     "prompt": b.get("prompt") or "",
                                     "figure": b.get("figure") or ""}
                       for b in q.findall("blank")},
            "fig": q.get("figure"),
        }
    return questions


def read_practice(run_dir: Path, student: str) -> dict[str, dict]:
    path = run_dir / "04-analysis" / student / "analysis.xml"
    out = {}
    if not path.exists():
        return out
    root = etree.parse(str(path)).getroot()
    for it in root.findall("items/item"):
        p = it.find("practice")
        data = {
            "cause": it.get("cause"), "variant": it.get("variant"), "gap": it.get("gap"),
            "evidence": it.get("evidence"),
            "stem": p.findtext("stem") if p is not None else "",
            "answer": p.findtext("answer") if p is not None else "",
            "solution": p.findtext("solution") if p is not None else "",
            "figure": p.findtext("figure") if p is not None else "",
        }
        for b in split_blanks(it.get("blank") or ""):
            out[b] = data
    return out


def img_tag(path: Path) -> str:
    if not path.exists():
        return '<div class="gap">[缺图] ' + html.escape(str(path)) + "</div>"
    # 报告内嵌图按显示宽度二倍导出，转 JPEG 控制单文件体积；原图不动。
    try:
        from PIL import Image
        import io
        im = Image.open(path).convert("RGB")
        if im.width > 1400:
            im = im.resize((1400, int(im.height * 1400 / im.width)), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=86, optimize=True)
        data, mime = buf.getvalue(), "image/jpeg"
    except Exception:
        data, mime = path.read_bytes(), ("image/png" if path.suffix.lower() == ".png" else "image/jpeg")
    b64 = base64.b64encode(data).decode("ascii")
    return f'<img alt="答题卡截图" src="data:{mime};base64,{b64}">'


def split_blanks(s: str) -> list[str]:
    return [x.strip() for x in s.replace("、", ";").replace(",", ";").replace("，", ";").split(";") if x.strip()]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run")
    ap.add_argument("--out", default="05-report/report.html")
    ap.add_argument("--student", help="只渲染该学生的单生报告，输出到 --out")
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()

    run_dir = find_run_dir(args.run)
    scores = read_json(run_dir / "03-score" / "scores.json")
    paper = read_paper(run_dir / "01-paper" / "paper.xml")
    rep_path = run_dir / "05-report" / "report.xml"
    rep = etree.parse(str(rep_path)).getroot()
    meta = rep.find("meta")
    full = float(meta.get("full"))
    errors: list[str] = []

    if abs(full - scores["paper"]["full"]) > 1e-6:
        errors.append(f"report full={full} != scores full={scores['paper']['full']}")

    alerts: list[dict] = []
    students: list[dict] = []
    for st in rep.findall("items/student"):
        sid = st.get("id")
        if sid not in scores["students"]:
            errors.append(f"report 中的学生 {sid} 不在 scores")
            continue
        data = scores["students"][sid]
        if abs(float(st.get("total")) - data["total"]) > 1e-6:
            errors.append(f"{sid}: report total={st.get('total')} != 计算 {data['total']}")
        if abs(float(st.get("lost")) - data["lost"]) > 1e-6:
            errors.append(f"{sid}: report lost={st.get('lost')} != 计算 {data['lost']}")
        clusters = []
        covered = []
        for c in st.findall("cluster"):
            blanks = split_blanks(c.get("blanks"))
            lost_calc = round(sum(data["blanks"][b]["max"] - data["blanks"][b]["got"] for b in blanks if b in data["blanks"]), 2)
            if abs(lost_calc - float(c.get("lost"))) > 1e-6:
                errors.append(f"{sid} 聚类 {c.get('name')}: lost={c.get('lost')} != 计算 {lost_calc}")
            bad = [b for b in blanks if b not in data["blanks"]]
            if bad:
                errors.append(f"{sid} 聚类 {c.get('name')}: 未知空 {bad}")
            covered.extend(blanks)
            clusters.append({"id": c.get("id"), "name": c.get("name"), "topics": c.get("topics"),
                             "blanks": blanks, "lost": float(c.get("lost")), "advice": c.get("advice")})
        if sorted(covered) != sorted(data["wrong"]):
            errors.append(f"{sid}: 聚类覆盖的空与错题不一致 覆盖{len(covered)} 错题{len(data['wrong'])} "
                          f"多{set(covered)-set(data['wrong'])} 缺{set(data['wrong'])-set(covered)}")
        lost_sum = round(sum(c["lost"] for c in clusters), 2)
        if abs(lost_sum - data["lost"]) > 1e-6:
            errors.append(f"{sid}: 聚类可提分合计 {lost_sum} != 失分 {data['lost']}")
        if abs(data["total"] + lost_sum - full) > 1e-6:
            errors.append(f"{sid}: 总分+可提分 != {full}")
        for a in st.findall("alert"):
            alerts.append({"student": sid, "topic": a.get("topic"), "blank": a.get("blank"),
                           "block": a.get("block"), "note": a.get("note")})
        practice = read_practice(run_dir, sid)
        wrongs = []
        for w in st.findall("wrong"):
            bid = w.get("blank")
            got, mx = float(w.get("got")), float(w.get("max"))
            if bid not in data["blanks"]:
                errors.append(f"{sid}: 错题 {bid} 不在空表")
                continue
            if got >= mx - 1e-6:
                errors.append(f"{sid} {bid}: 满分题不得进错题归因")
            if abs(mx - data["blanks"][bid]["max"]) > 1e-6:
                errors.append(f"{sid} {bid}: 分值 {mx} != 卷面 {data['blanks'][bid]['max']}")
            if abs(got - data["blanks"][bid]["got"]) > 1e-6:
                errors.append(f"{sid} {bid}: got {got} != 判分 {data['blanks'][bid]['got']}")
            pr = practice.get(bid)
            if pr is None:
                errors.append(f"{sid} {bid}: 缺归因与配题")
                pr = {"stem": "", "answer": "", "solution": "", "variant": "none", "gap": "缺"}
            wrongs.append({"blank": bid, "topic": w.get("topic") or data["blanks"][bid]["topic"],
                           "got": got, "max": mx, "student_answer": w.get("student_answer") or "",
                           "answer": w.get("answer") or paper[data["blanks"][bid]["question"]]["blanks"].get(bid, {}).get("answer", ""),
                           "why": w.get("why") or "", "evidence": w.get("evidence") or pr.get("evidence") or "",
                           "variant": w.get("variant") or pr.get("variant") or "none",
                           "gap": w.get("gap") or pr.get("gap") or "", "practice": pr})
        if sorted(w["blank"] for w in wrongs) != sorted(data["wrong"]):
            errors.append(f"{sid}: wrong 列表与失分空不一致")
        students.append({"id": sid, "total": data["total"], "lost": data["lost"],
                         "questions": data["questions"], "blanks": data["blanks"],
                         "topics": data["topics"], "clusters": clusters, "wrongs": wrongs})

    focus = args.student
    if focus:
        alerts = [a for a in alerts if a["student"] == focus]
        if not any(s["id"] == focus for s in students):
            errors.append(f"报告中没有学生 {focus}")
        students = [s for s in students if s["id"] == focus]

    summ = rep.find("items/summary")
    cls = scores["class"]
    if summ is not None:
        if int(summ.get("students")) != cls["n"]:
            errors.append("summary 人数不一致")
        if abs(float(summ.get("avg")) - cls["avg"]) > 1e-6:
            errors.append(f"summary avg={summ.get('avg')} != {cls['avg']}")

    if errors:
        for e in errors:
            print("[一致性检查失败]", e, file=sys.stderr)

    qnos = sorted(paper, key=lambda s: int(s) if s.isdigit() else 99)
    topic_names = scores["paper"]["topics"]

    # ------------------------------------------------------------ 组装
    parts = [f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(meta.get('paper'))} 学情报告</title>
<style>{CSS}</style></head><body>
<div class="doc">
<section class="page">
<h1>{html.escape(focus or '')}{' ' if focus else ''}学情报告</h1>
<p class="meta">{html.escape(meta.get('paper'))}</p>
<p class="meta">生成时间 {html.escape(meta.get('generated'))}　卷面满分 {full:g} 分　学生 {cls['n']} 人　采分点为按题面估值，不是官方评分细则</p>
<div class="banner"><b>识别方式：</b>题块与空号清单由 OCR 与 paper.xml 生成，主链路只按清单读文本；两遍独立读数比文本，清单覆盖对账兜住漏空，OCR 候选只做交叉提示。有疑虑的空全部列入下方「识别提醒」，附读法与截图供老师复核。识别只写图上看得见的内容，判分与识别分文件存放。</div>
<nav class="toc"><b>目录</b>
<ul class="toc-main">
<li><a href="#s1">一、识别提醒</a></li>
<li><a href="#s2">二、结论</a></li>
<li><a href="#s3">三、逐问题拆解</a>
<ul class="toc-sub">{''.join(f'<li><a href="#c{i}">{html.escape(c["name"])}</a></li>' for i, c in enumerate(sorted(students[0]["clusters"], key=lambda x: -x["lost"]), start=1)) if focus and students else ''}</ul>
</li>
<li><a href="#s4">四、接下来两周怎么练</a></li>
</ul>
</nav>
<p class="small">本报告由逐空判分数据现算生成：总分、热力图、聚类表三处同源。截图取自答题卡精裁块，不是整页图。</p>
<p class="small">样本说明：本批仅 {cls['n']} 名学生，统计结论只描述现象，不构成班级或教师层面的普遍判断。</p>
</section>"""]

    # 识别提醒
    rows = "".join(
        f"<tr><td>{html.escape(a['student'])}</td><td>{html.escape(a['topic'])}</td>"
        f"<td>{html.escape(a['blank'])}</td><td>{html.escape(a['block'])}</td>"
        f"<td>{html.escape(a['note'])}</td></tr>" for a in alerts)
    alert_body = (f"<table><tr><th>学生</th><th>考点</th><th>空号</th><th>块 id</th><th>不确定点与处置</th></tr>{rows}</table>"
                  if alerts else
                  '<p class="ok">本批逐块转录与整页回看一致，未发现需人工确认的块。识别仍建议老师抽查手写量大的空（见各题截图）。</p>')
    parts.append(f"""<section class="page">
<h2 id="s1">一、识别环节的提醒</h2>
<p>下列位置识别不可靠或裁图有切边，已逐条裁决并写清位置；答题卡截图见对应错题卡。核对只改判分与归因，不改识别原文。</p>
{alert_body}
<p class="small">两遍独立读数比的是文本，框由题块固定；清单覆盖查漏空，OCR 候选查分歧。两遍一致仍存疑的位置在「识别提醒」里单列，交老师复核。</p>
</section>""")

    # 结论
    total_rows = "".join(
        f"<tr><td>{html.escape(s['id'])}</td><td class='num'>{s['total']:g}</td>"
        f"<td class='num'>{s['lost']:g}</td><td class='num'>{s['total'] / full:.1%}</td></tr>" for s in students)
    parts.append(f"""<section class="page">
<h2 id="s2">二、结论</h2>
<h3>总分</h3>
<table><tr><th>学生</th><th>总分</th><th>失分</th><th>得分率</th></tr>{total_rows}</table>
<p class="meta">全班平均 {cls['avg']:g} 分，最高 {cls['max']:g}，最低 {cls['min']:g}，样本 {cls['n']} 人。</p>
<h3>按题号热力图</h3>
<p class="small">格内为原始得分（得分/满分），颜色深浅表示得分率；红框表示该题有扣分。题号下标注该题考点编号，扣分考点另见下表。</p>
""")

    # 热力图（学生 × 题号）
    head = "".join(f"<th class='q'>Q{q}<span class='topic'>{html.escape(paper[q]['blanks'][next(iter(paper[q]['blanks']))]['topic'])}</span></th>" for q in qnos)
    body = ""
    for s in students:
        cells = ""
        for q in qnos:
            got = s["questions"].get(q, {}).get("got", 0)
            mx = s["questions"].get(q, {}).get("max", paper[q]["points"])
            rate = got / mx if mx else 0
            lost = " lost" if got < mx - 1e-6 else ""
            cells += (f"<td class='{lost.strip()}' style='background:{heat_color(rate)}' "
                      f"title='得分率 {rate:.0%}'>{got:g}/{mx:g}</td>")
        body += f"<tr><td>{html.escape(s['id'])}</td>{cells}</tr>"
    parts.append(f'<table class="heat"><tr><th>学生</th>{head}</tr>{body}</table>')

    # 扣分考点（按题）
    parts.append("<h3>被扣分的考点</h3><table><tr><th>学生</th><th>题号</th><th>考点</th><th>扣分</th></tr>")
    for s in students:
        for q in qnos:
            got = s["questions"].get(q, {}).get("got", 0)
            mx = s["questions"].get(q, {}).get("max", paper[q]["points"])
            if got < mx - 1e-6:
                topics_q = sorted({b["topic"] for b in paper[q]["blanks"].values()})
                parts.append(f"<tr><td>{html.escape(s['id'])}</td><td>{q}</td>"
                             f"<td>{html.escape('、'.join(t + ' ' + topic_names.get(t, '') for t in topics_q))}</td>"
                             f"<td class='num'>{mx - got:g}</td></tr>")
    parts.append("</table>")

    # 考点聚合
    parts.append("<h3>按考点聚合</h3><table><tr><th>考点</th><th>名称</th><th>满分</th><th>得分</th><th>失分</th><th>得分率</th></tr>")
    topic_total: dict[str, dict] = {}
    for s in students:
        for t, d in s["topics"].items():
            topic_total.setdefault(t, {"max": 0, "got": 0, "lost": 0})
            topic_total[t]["max"] += d["max"]
            topic_total[t]["got"] += d["got"]
            topic_total[t]["lost"] += d["lost"]
    for t, d in sorted(topic_total.items(), key=lambda kv: -(kv[1]["lost"])):
        rate = d["got"] / d["max"] if d["max"] else 0
        parts.append(f"<tr><td>{html.escape(t)}</td><td>{html.escape(topic_names.get(t, ''))}</td>"
                     f"<td class='num'>{d['max']:g}</td><td class='num'>{d['got']:g}</td>"
                     f"<td class='num'>{d['lost']:g}</td><td class='num'>{rate:.1%}</td></tr>")
    parts.append("</table>")

    # 聚类表
    parts.append("<h3>问题聚类与可提分</h3>")
    for s in students:
        parts.append(f"<h4>{html.escape(s['id'])}（可提分合计 {sum(c['lost'] for c in s['clusters']):g} 分，总分 + 可提分 = {s['total'] + sum(c['lost'] for c in s['clusters']):g}）</h4>")
        parts.append("<table><tr><th>问题描述</th><th>涉及题号</th><th>涉及空号</th><th>可提分</th></tr>")
        for c in s["clusters"]:
            parts.append(f"<tr><td>{html.escape(c['name'])}</td><td>{html.escape(c['topics'])}</td>"
                         f"<td class='small'>{html.escape('、'.join(c['blanks']))}</td>"
                         f"<td class='num'>{c['lost']:g}</td></tr>")
        parts.append("</table>")
    parts.append("</section>")

    # 逐问题拆解：按问题聚类组织，一类一张卡，卡内列该类的所有错空
    parts.append('<section class="page"><h2 id="s3">三、逐问题拆解</h2>'
                 '<p>按问题聚类组织。每张卡是一类问题，卡内列出该类的错空、学生作答、标准答案、错因、答题卡截图与同类题训练。</p>')

    def wrong_html(s: dict, w: dict) -> str:
        q = data_blanks_question(w["blank"], s)
        qq = paper[q]
        blank_meta = qq["blanks"].get(w["blank"], {})
        prompt = blank_meta.get("prompt") or ""
        stem = qq["stem"]
        if qq["type"] != "choice" and prompt and prompt not in stem:
            stem = stem + "\n" + prompt
        opts = "".join(f"<p class='field'><b>{k}．</b>{fh(v)}</p>" for k, v in qq["options"])
        blank_answer = blank_meta.get("answer", w["answer"])
        practice = w["practice"]
        gap = f'<p class="gap">题库缺口：{fh(w["gap"])}</p>' if w["gap"] else ""
        practice_fig = (practice.get("figure") or "").strip()
        pfig_html = ""
        if practice_fig:
            pp = run_dir / practice_fig
            if not pp.exists():
                pp = PROJECT_ROOT / practice_fig
            if pp.exists():
                pfig_html = (f"<div class='shot'>{img_tag(pp)}</div>"
                             "<div class='small'>变式题配图</div>")
            else:
                pfig_html = (f"<p class='small' style='color:#b3261e'>"
                             f"变式题配图缺失：{fh(practice_fig)}</p>")
        elif "图" in (practice.get("stem") or ""):
            pfig_html = ("<p class='small' style='color:#b3261e'>"
                         "变式题题干提到图，但没有配图；请从题库补图或改写题干。</p>")
        evidence = run_dir / w["evidence"] if w["evidence"] else Path("__missing__")
        fig_text = qq["stem"] + prompt + " ".join(v for _, v in qq["options"])
        need_fig = ("图" in fig_text) or ("如下" in qq["stem"]) or ("下列" in fig_text and "关系" in fig_text)
        fig_html = ""
        fig_attr = blank_meta.get("figure") or qq.get("fig") or ""
        figs = [x for x in (fig_attr or "").split(";") if x.strip()]
        available = [run_dir / x.strip() for x in figs if (run_dir / x.strip()).exists()]
        if available:
            fig_html = ("".join(f"<div class='shot'>{img_tag(p)}</div>" for p in available)
                        + "<div class='small'>题干引用的图与表</div>")
        elif need_fig and fig_attr:
            fig_html = ("<p class='small' style='color:#b3261e'>题干图未按 L0 到 L3 裁好，报告不完整，需补裁后再交付</p>")
        return f"""
<div class="item">
  <div class="head"><h4>第 {html.escape(q)} 题　{html.escape(w["blank"])}</h4>
  <span class="score">得分 {w["got"]:g}/{w["max"]:g}</span></div>
  <div class="field"><span class="k">题干</span><div class="qstem">{fh(stem)}</div></div>
  {f"<div class='field'><span class='k'>选项</span>{opts}</div>" if opts else ""}
  {fig_html}
  <div class="wrongbox"><span class="k">学生作答</span>　{fh(w["student_answer"]) or "（空答）"}</div>
  <div class="answer"><span class="k">标准答案</span>　{fh(blank_answer)}</div>
  <div class="field"><span class="k">为什么错</span>　{fh(w["why"])}</div>
  <div class="shot">{img_tag(evidence)}</div>
  <div class="practice">
    <h4>同类题训练（变式 {html.escape(w["variant"])}）</h4>
    <div class="stem">{stem_html(practice["stem"])}</div>
    {pfig_html}
    <p class="field"><span class="k">答案</span>　{fh(practice["answer"])}</p>
    <p class="sol"><span class="k">过程</span>　{fh(practice["solution"])}</p>
    {gap}
  </div>
</div>"""

    for s in students:
        if focus and s["id"] != focus:
            continue
        parts.append(f'<p class="meta">{html.escape(s["id"])}：总分 {s["total"]:g}/{full:g}，失分 {s["lost"]:g}，错空 {len(s["wrongs"])} 个。</p>')
        by_blank = {w["blank"]: w for w in s["wrongs"]}
        used: set[str] = set()
        clusters = sorted(s["clusters"], key=lambda c: -c["lost"])
        for ci, c in enumerate(clusters, start=1):
            members = [by_blank[b] for b in c["blanks"] if b in by_blank and b not in used]
            if not members:
                continue
            for b in c["blanks"]:
                used.add(b)
            parts.append(f"""
<div class="card cluster" id="c{ci}">
  <div class="head"><h3>{ci}. {html.escape(c["name"])}</h3>
  <span class="score">可提 {c["lost"]:g} 分</span></div>
  <p class="sub">涉及空号　{html.escape("、".join(c["blanks"]))}</p>
  <p class="sub">练习建议　{fh(c["advice"])}</p>
  {''.join(wrong_html(s, w) for w in members)}
</div>""")
        rest = [w for w in s["wrongs"] if w["blank"] not in used]
        if rest:
            parts.append(f"""
<div class="card cluster">
  <div class="head"><h3>未归类</h3><span class="score">可提 {sum(w["max"] - w["got"] for w in rest):g} 分</span></div>
  {''.join(wrong_html(s, w) for w in rest)}
</div>""")
        if s["clusters"]:
            tips = "".join(
                f"<li><b>{html.escape(c['name'])}</b>（可提 {c['lost']:g} 分）：{fh(c['advice'])}</li>"
                for c in clusters)
            parts.append(f'<h2 id="s4">四、接下来两周怎么练</h2><ul>{tips}</ul>')
    parts.append("</section>")

    parts.append("</div></body></html>")
    doc_html = "\n".join(parts)

    out = run_dir / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(doc_html, encoding="utf-8")
    log(run_dir, f"[report] {out.relative_to(run_dir)} {out.stat().st_size / 1024:.0f}KB 学生 {len(students)} 错空 {sum(len(s['wrongs']) for s in students)}")
    print(f"报告: {out} ({out.stat().st_size / 1024:.0f} KB)")
    print(f"学生 {len(students)}，错空 {sum(len(s['wrongs']) for s in students)}，识别提醒 {len(alerts)} 条")
    if errors:
        print(f"[一致性检查失败] {len(errors)} 条", file=sys.stderr)
        return 2
    print("[一致性检查通过] 总分/热力图/聚类同源，总分+可提分=满分")
    return 0


def data_blanks_question(blank: str, s: dict) -> str:
    return s["blanks"][blank]["question"]


if __name__ == "__main__":
    raise SystemExit(main())



