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
import hashlib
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
.doc{background:var(--bg);max-width:none;margin:0 0 0 300px;padding:14mm 16mm 24mm;min-height:100vh}
.sidebar{position:fixed;left:0;top:0;bottom:0;width:300px;overflow:auto;background:#f7f7f9;border-right:1px solid var(--line);padding:8mm 5mm;font-size:9.5pt}
.sidebar h3{font-size:10pt;margin:0 0 3mm;color:var(--muted);letter-spacing:.08em}
.sidebar ul{list-style:none;margin:0 0 4mm;padding:0}
.sidebar li{margin:.4mm 0}
.sidebar a{color:#222;text-decoration:none;display:block;padding:1.2mm 2mm;border-radius:2px;line-height:1.45}
.sidebar a:hover{background:#e6e6ee}
.sidebar .lvl1 a{font-weight:700}
.sidebar .lvl2 a{padding-left:6mm;color:#444;font-size:9pt}
.sidebar .lvl3 a{padding-left:12mm;color:#555;font-size:8.5pt}
body.hide-toc .doc{margin-left:0}
body.hide-toc .sidebar{display:none}
#toc-toggle{position:fixed;left:10px;top:10px;z-index:30;width:34px;height:34px;border:1px solid var(--line);background:#fff;border-radius:4px;font-size:16pt;line-height:1;cursor:pointer;color:#333}
@media print{.sidebar,#toc-toggle{display:none}.doc{margin:0;padding:0}}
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
.ans-inline{height:4.8em;width:auto;max-width:72%;vertical-align:middle;margin:0 3px;border:0}
svg.figuse{display:block;height:52mm;width:auto;max-width:100%;margin:0 auto}
svg.figuse.wide{height:auto;width:100%;max-height:120mm}
.heat td{text-align:center;padding:1.2mm;font-size:8.5pt}
.heat .q{font-size:8pt;color:#333}
.heat .topic{font-size:7pt;color:#666;display:block}
.heat .lost{outline:1.6pt solid var(--accent);outline-offset:-2pt}
.tag{display:inline-block;font-size:8pt;padding:0 1.4mm;border:1px solid #bbb;border-radius:2px;color:#555;margin-right:1mm}
.card{border:1px solid #e3e7ee;border-radius:3px;padding:5mm 6mm;margin:0 0 6mm;background:#f7f8fa}
.card .head{display:flex;justify-content:space-between;align-items:baseline;border-bottom:1px solid #e3e7ee;padding-bottom:1.5mm;margin-bottom:2mm}
.card.cluster>.head{background:#f7f8fa;padding-top:1mm;border-bottom:2px solid #c9d2e0}
.card.cluster>.head h3{font-size:12pt}
.crumb{font-size:8.5pt;color:#6b7280;margin-top:0.5mm}
.clusterbar{display:none;position:fixed;top:0;left:300px;right:0;z-index:20;background:rgba(247,248,250,.97);border-bottom:1px solid #dde3ec;padding:2mm 8mm;font-weight:700;font-size:10.5pt;color:#33415c}
body.hide-toc .clusterbar{left:0}
@media print{.clusterbar{display:none}}
.card .score{font-size:10pt;color:var(--accent)}
.card .sub{color:var(--muted);font-size:9.5pt;margin:1mm 0 2mm}
.card .item{border:1px solid var(--line);border-left:4pt solid #8d99ae;border-radius:3px;padding:3.5mm 4mm 4mm;margin:0 0 6mm;background:#fff}
.card .item:first-of-type{margin-top:0}
.card .item h4{margin:0;font-size:11pt}
.field{margin:1.6mm 0;font-size:10pt}
.field .k{color:var(--muted);font-size:9pt}
.answer{background:#f3f8f3;border-left:3pt solid var(--ok);padding:2mm 3mm;margin:2mm 0}
.wrongbox{background:#fdf3f2;border-left:3pt solid var(--accent);padding:2mm 3mm;margin:2mm 0}
.shot{margin:2.5mm 0;text-align:center}
.shot img{max-width:100%;max-height:78mm;border:1px solid #ccc;padding:1.5mm;background:#fff}
/* 答题卡截图要能看清学生写的什么：占满行宽，不参与「统一高度」规则 */
.shot svg.figuse{width:100%;height:auto;max-height:none}
.figrow{display:flex;flex-wrap:wrap;gap:4mm;align-items:flex-end;justify-content:center;margin:2.5mm 0}
.figrow figure{margin:0;flex:0 0 auto;max-width:100%;text-align:center}
.figrow figure img{max-width:100%;max-height:70mm;border:1px solid #ccc;padding:1.5mm;background:#fff}
.figrow figcaption{font-size:9pt;color:#555;margin-top:1mm}
/* 练习题的图同样统一高度，只是给得更足一些 */
.practice svg.figuse{height:62mm}
.practice{margin-top:5mm;background:#f6f8fc;border:1px solid #dbe2ef;border-left:4pt solid #6b7c93;border-radius:3px;padding:3mm 3.5mm 3.5mm}
.practice h4{margin:0 0 2mm;color:#33415c}
.practice .stem{font-size:10pt;white-space:pre-line}
.sub-fig{margin:1.5mm 0 2.5mm 2.6em}
.practice .stem-lead{margin:0 0 1.2mm}
.pline{margin:0 0 1mm}
.practice .opt{margin:0.4mm 0;padding-left:1.35em;text-indent:-1.35em;line-height:1.65}
.qstem{white-space:pre-line}
.sub-line{margin:0.8mm 0;padding-left:1.6em;text-indent:-1.6em;line-height:1.75}
.sub-line .subno{color:var(--muted)}
.tbl{width:100%;border-collapse:collapse;margin:2mm 0;font-size:9.5pt}
.tbl th,.tbl td{border:1px solid #cfd6e0;padding:1.2mm 1.6mm;vertical-align:top}
.tbl th{background:#f1f4f9;font-weight:600;text-align:left}
.sub-opt{margin:0.5mm 0 0.5mm 2.6em;padding-left:1.35em;text-indent:-1.35em;line-height:1.7;color:#333}
.sub-opt b{color:#555}
.ans-img img{max-width:360px;width:100%;display:block;margin:4px 0;border:1px solid #d6dbe4}
.ans-img .cap{color:#6b7280;font-size:12px}
.prefill{font-style:italic;color:#1d4ed8}
.prefill-line{color:#333}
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


def fig_row(paths: list[Path]) -> str:
    """把一组图排成一行；图注优先用 figures.json 的「图 a」标号，多图时补序号。"""
    items = []
    for idx, p in enumerate(paths, start=1):
        rel = p.relative_to(run_dir).as_posix() if p.is_relative_to(run_dir) else p.name
        label = fig_labels.get(rel) or fig_labels.get(p.name) or ""
        if len(paths) > 1 and not label.startswith("图"):
            label = f"图{idx}　{label}" if label else f"图{idx}"
        cap = f"<figcaption>{fh(label)}</figcaption>" if label else ""
        items.append(f"<figure>{img_tag(p)}{cap}</figure>")
    return f"<div class='figrow'>{''.join(items)}</div>" if items else ""


def anchor_id(blank: str) -> str:
    """错题卡的锚点：空号含括号与圈码，不适合直接做 id，用哈希保证唯一且稳定。"""
    return "b" + hashlib.md5((blank or "").encode("utf-8")).hexdigest()[:8]


def heat_color(rate: float) -> str:
    rate = max(0.0, min(1.0, rate))
    # 0 分红，1 分绿
    r = int(220 - 160 * rate)
    g = int(90 + 120 * rate)
    b = int(85 + 70 * rate)
    return f"rgb({r},{g},{b})"


OPT_RE = re.compile(r"(?:^|[：:；;。\s])\s*[（(]?\s*([A-Z])\s*[.．]\s*")
PREFILL_MARK = re.compile(r"〔参考答案：([^〕]*)〕")


def with_prefill(text: str) -> str:
    """把变式题干里的「〔参考答案：…〕」渲染成斜体蓝，和预填样式一致。"""
    out, last = [], 0
    for m in PREFILL_MARK.finditer(text or ""):
        out.append(fh(text[last:m.start()]))
        out.append(f'<span class="prefill">〔参考答案：{fh(m.group(1))}〕</span>')
        last = m.end()
    out.append(fh((text or "")[last:]))
    return "".join(out)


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
        return render_inline_tables(with_prefill(t))
    # 只认「连续递增」的同一族标号（A,B,C 或 B,C,D），避免把正文里的单个字母当选项
    base = ord(keys[0])
    if [ord(k) for k in keys] != list(range(base, base + len(keys))):
        return render_inline_tables(with_prefill(t))
    lead = t[:marks[0].start(1)].rstrip("：:；;、 ")
    out = [f'<div class="stem-lead">{with_prefill(lead)}</div>'] if lead else []
    tail_start = len(t)
    for i, m in enumerate(marks):
        if i + 1 < len(marks):
            end = marks[i + 1].start(1)
        else:
            nl = t.find("\n", m.end())
            end = nl if nl != -1 else len(t)
            tail_start = end
        body = t[m.end():end].strip().rstrip("；;、 ）)")
        out.append(f'<div class="opt"><b>{m.group(1)}．</b>{with_prefill(body)}</div>')
    tail = t[tail_start:].strip("\n ")
    if tail:
        out.append(f'<div class="stem-tail">{with_prefill(tail)}</div>')
    return render_inline_tables("".join(out))


def fill_cursor(text: str, answers: list[str], start: int = 0):
    """按出现顺序填空线，返回 (html, 用掉的答案个数)。"""
    out, idx = [], start

    def repl(m):
        nonlocal idx
        if idx < len(answers):
            val = answers[idx]
            idx += 1
            return f'<span class="prefill">〔参考答案：{fh(val)}〕</span>'
        return m.group(0)

    out.append(PLACEHOLDER.sub(repl, fh(text)))
    return "".join(out), idx


def fill_keep(text: str, items: list, keep: set, state: dict | None = None):
    """按出现顺序填参考答案，keep 里的空保留横线（目标空）。

    items 是 [(blank_id, answer), ...]，顺序与本小问里空线的顺序一致；
    state 用来在「正文 + 若干选项」之间延续游标，保证每个空只填一次。
    """
    st = state if state is not None else {"i": 0}

    def repl(m):
        i = st["i"]
        if i >= len(items):
            return m.group(0)
        st["i"] = i + 1
        bid, ans = items[i]
        if bid in keep:
            return m.group(0)
        return f'<span class="prefill">〔参考答案：{fh(ans)}〕</span>'

    return PLACEHOLDER.sub(repl, fh(text))


def split_sub_html(text: str, items: list, keep: set):
    """把一个小问拆成「正文 + 若干选项」，选项各占一行；keep 里的空保留横线。"""
    marks = list(OPT_RE.finditer(text or ""))
    state = {"i": 0}
    if len(marks) < 3:
        return fill_keep(text, items, keep, state), []
    prose = (text or "")[: marks[0].start()].rstrip("　 ")
    prose_html = fill_keep(prose, items, keep, state)
    opts = []
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        body = (text or "")[m.end():end].strip().rstrip("；;、 ）)")
        opts.append((m.group(1), fill_keep(body, items, keep, state)))
    return prose_html, opts


INLINE_FIG = re.compile(r"⟦图:([^⟧]+)⟧")


def inline_figs(content: str) -> str:
    """把题干里的 ⟦图:路径⟧ 换成行内 base64 图片；路径不存在时留一行提示。"""
    def rep(m):
        rel = m.group(1).strip()
        path = Path(rel)
        if not path.is_absolute():
            path = run_dir / path
        if not path.is_file():
            return '<span class="gap">[缺图] ' + html.escape(rel) + "</span>"
        uri, w, h = data_uri(path)
        key = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
        return (f'<svg class="ans-inline" viewBox="0 0 {w} {h}"><use href="#img-{key}"/></svg>')
    return INLINE_FIG.sub(rep, content)


def practice_html(text: str, fig_html: str = "") -> str:
    """变式题干逐行输出：普通行同一缩进，选项行各占一行，图插在首次提到图/表的那一行后。"""
    out = []
    fig_done = False
    for raw in (text or "").split("\n"):
        line = raw.strip()
        if not line:
            continue
        if line == "［图］":
            out.append(fig_html or "")
            fig_done = True
            continue
        marks = list(OPT_RE.finditer(line))
        keys = [m.group(1) for m in marks]
        if len(marks) >= 3 and len(set(keys)) == len(keys) and \
                [ord(k) for k in keys] == list(range(ord(keys[0]), ord(keys[0]) + len(keys))):
            for i, m in enumerate(marks):
                end = marks[i + 1].start() if i + 1 < len(marks) else len(line)
                body = line[m.end():end].strip().rstrip("；;、 ）)")
                out.append(f'<div class="opt"><b>{m.group(1)}．</b>{inline_figs(with_prefill(body))}</div>')
            continue
        out.append(f'<div class="pline">'
                   f'{inline_figs(render_inline_tables(with_prefill(line).replace("［图］", fig_html or "")))}</div>')
        if fig_html and not fig_done and ("图" in line or "表" in line):
            out.append(fig_html)
            fig_done = True
    if fig_html and not fig_done:
        out.append(fig_html)
    return "".join(out)


def finalize_tables(html: str) -> str:
    """最后一道兜底：任何分支漏掉的「表格｜」都在这里转成 <table class="tbl">。"""
    guard = 0
    while "表格｜" in html and guard < 20:
        guard += 1
        i = html.index("表格｜")
        ends = [x for x in (html.find("。", i), html.find("\n", i), html.find("</div>", i)) if x != -1]
        j = min(ends) if ends else len(html)
        seg = html[i + len("表格｜"):j]
        rows = [r.strip() for r in seg.split("；") if r.strip()]
        if not rows or "|" not in rows[0]:
            html = html[:i] + seg + html[j:]
            continue
        head = [c.strip() for c in re.split(r"[｜|]", rows[0])]
        body = [[c.strip() for c in re.split(r"[｜|]", r)] for r in rows[1:]]
        for r in body:
            while len(r) < len(head):
                r.append("")
        parts = ['<table class="tbl"><tr>'] + [f"<th>{c}</th>" for c in head] + ["</tr>"]
        for r in body:
            parts.append("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>")
        parts.append("</table>")
        html = html[:i] + "".join(parts) + html[j:]
    return html


def read_paper(path: Path):
    root = etree.parse(str(path)).getroot()
    questions = {}
    for q in root.findall("items/question"):
        no = q.get("no")
        questions[no] = {
            "no": no, "type": q.get("type"), "points": float(q.get("points")),
            "stem": q.findtext("stem") or "",
            "options": [(o.get("key"), o.text or "", o.get("sub") or "")
                        for o in q.findall("option")],
            "page": int(q.get("page")),
            "subs": {s.get("no"): (s.text or "") for s in q.findall("sub")},
            "subfig": {s.get("no"): (s.get("figure") or "") for s in q.findall("sub")},
            "blanks": {b.get("id"): {"answer": b.findtext("answer") or "",
                                     "answerImage": (b.findtext("answerImage") or "").strip(),
                                     "points": float(b.get("points")),
                                     "topic": b.get("topic"),
                                     "prompt": b.get("prompt") or "",
                                     "figure": b.get("figure") or "",
                                     "sub": b.get("sub") or ""}
                       for b in q.findall("blank")},
            "fig": q.get("figure"),
        }
    return questions


PLACEHOLDER = re.compile(r"[＿_]{2,}")
TABLE_MARK = "表格｜"
TABLE_HEAD = re.compile(r"(?:表：|下表[：:])([^。\n]*(?:｜[^。\n]*)+)")
TABLE_SEQ = re.compile(r"(序号｜[^。\n]*；[^。\n]*)")


def _rows_to_table(rows: list[str]) -> str:
    head = [c.strip() for c in re.split(r"[｜|]", rows[0])]
    body = [[c.strip() for c in re.split(r"[｜|]", r)] for r in rows[1:]]
    for r in body:
        while len(r) < len(head):
            r.append("")
    parts = ['<table class="tbl"><tr>'] + [f"<th>{c}</th>" for c in head] + ["</tr>"]
    for r in body:
        parts.append("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>")
    parts.append("</table>")
    return "".join(parts)


def _split_rows(seg: str) -> list[str]:
    rows, buf = [], ""
    for ch in seg:
        if ch == "；":
            if buf.strip():
                rows.append(buf.strip())
            buf = ""
            continue
        buf += ch
    if buf.strip():
        rows.append(buf.strip())
    return rows


def render_inline_tables(html: str) -> str:
    """把内联表格还原成真正的表格：支持「表格｜…」与「表：…」「下表：…」。"""
    # 1) 旧标记
    if TABLE_MARK in html:
        pre, rest = html.split(TABLE_MARK, 1)
        rest, _, after = rest.partition("\n")
        rows = _split_rows(rest)
        if rows and (("｜" in rows[0]) or ("|" in rows[0])):
            return pre + _rows_to_table(rows) + (("\n" + after) if after else "")
    # 2) 题库常用「表：…｜…；…」与「见下表：…｜…」
    def repl(m):
        rows = _split_rows(m.group(1))
        if len(rows) < 1 or (("｜" not in rows[0]) and ("|" not in rows[0])):
            return m.group(0)
        return _rows_to_table(rows)

    def repl_seq(m):
        rows = _split_rows(m.group(1))
        if len(rows) < 2 or (("｜" not in rows[0]) and ("|" not in rows[0])):
            return m.group(0)
        return _rows_to_table(rows)

    html = TABLE_HEAD.sub(repl, html)
    return TABLE_SEQ.sub(repl_seq, html)


def fill_blanks(text: str, answers: list[str]) -> str:
    """把小问文本里的空线按顺序换成答案（预填用）。空线不够就把剩下的追加在后面。"""
    out, idx = [], 0

    def repl(m):
        nonlocal idx
        if idx < len(answers):
            val = answers[idx]
            idx += 1
            return f'<span class="prefill">〔参考答案：{fh(val)}〕</span>'
        return m.group(0)

    out.append(PLACEHOLDER.sub(repl, fh(text)))
    if idx < len(answers):
        out.append("　" + "；".join(f'<span class="prefill">{fh(a)}</span>'
                                     for a in answers[idx:]))
    return "".join(out)


def sub_chain_html(q: dict, target_sub: str,
                   sub_figs: dict[str, list] | None = None,
                   target_blanks: set | None = None) -> str:
    """按小问逐段输出：目标小问之前的空全部预填；目标小问内只留该卡的目标空，其余也预填。

    选择题（type=choice，只有一个 sub）也要输出这一问的设问与 A–D 选项：
    报告卡片必须能独立阅读，只印题干材料时老师看不到「问的是什么、选的是哪个」。
    选择题的 sub 通常没有空线，fill_keep 不会把答案印进设问；答案只出现在作答行。
    """
    if not q.get("subs"):
        return ""
    order = sorted(q["subs"], key=lambda s: (len(s), s))
    try:
        cut = order.index(target_sub) if target_sub in order else len(order) - 1
    except ValueError:
        cut = len(order) - 1
    per_sub: dict[str, list[tuple[str, str]]] = {}
    for bid, meta in (q["blanks"] or {}).items():
        per_sub.setdefault(meta.get("sub") or "", []).append((bid, meta["answer"]))
    rows = []
    opts_by_sub: dict[str, list[tuple[str, str]]] = {}
    for k, v, s in q.get("options") or []:
        if s:
            opts_by_sub.setdefault(s, []).append((k, v))
    for i, sno in enumerate(order):
        if i > cut:
            break
        text = q["subs"].get(sno) or ""
        # 选择题只有一个 sub 时不要加「（1）」序号，读数时像题号不像小问
        label = "" if q.get("type") == "choice" else (
            f"（{sno}）" if not text.startswith("（") else "")
        items = per_sub.get(sno, [])
        keep = set() if i < cut else (target_blanks or set())
        body, inline_opts = split_sub_html(text, items, keep)
        cls = "sub-line prefill-line" if i < cut else "sub-line"
        rows.append(f'<div class="{cls}"><span class="subno">{label}</span>'
                    f'{render_inline_tables(body)}</div>')
        for k, v in inline_opts:
            rows.append(f'<div class="opt sub-opt"><b>{k}．</b>{v}</div>')
        # 挂在这个小问上的 A–D 说法，紧跟该小问印出，避免与其他小问的选项混在一起
        for k, v in opts_by_sub.get(sno, []):
            rows.append(f'<div class="opt sub-opt"><b>{k}．</b>{fh(v)}</div>')
        # 这个小问自己的图，紧跟在该小问下面（不是全堆到最后）
        if sub_figs and sub_figs.get(sno):
            rows.append(f'<div class="sub-fig">{fig_row(sub_figs[sno])}</div>')
    return "".join(rows)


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


IMG_STORE: dict[str, tuple[str, int, int]] = {}


def data_uri(path: Path) -> tuple[str, int, int]:
    """把图片压成 base64 data URI，并按内容哈希缓存（同一张图只压一次、只写一次）。"""
    key = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    hit = IMG_STORE.get(key)
    if hit:
        return hit
    w = h = 0
    try:
        from PIL import Image
        import io
        im = Image.open(path)
        # 透明底（RGBA/LA/P）先铺白再转 RGB：直接 convert 会丢掉 alpha，
        # 透明区变黑，黑线条的答案图整张看不见。
        if im.mode in ("RGBA", "LA", "P"):
            _rgba = im.convert("RGBA")
            _bg = Image.new("RGBA", _rgba.size, (255, 255, 255, 255))
            im = Image.alpha_composite(_bg, _rgba)
        im = im.convert("RGB")
        w, h = im.size
        if im.width > 1400:
            im = im.resize((1400, int(im.height * 1400 / im.width)), Image.LANCZOS)
            w, h = im.size
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=86, optimize=True)
        data, mime = buf.getvalue(), "image/jpeg"
    except Exception:
        data, mime = path.read_bytes(), ("image/png" if path.suffix.lower() == ".png" else "image/jpeg")
    uri = "data:" + mime + ";base64," + base64.b64encode(data).decode("ascii")
    IMG_STORE[key] = (uri, w or 800, h or 600)
    return IMG_STORE[key]


def img_store_html() -> str:
    """把去重后的图片 data URI 只写一次，页面里用 <use> 引用。"""
    if not IMG_STORE:
        return ""
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" '
             'aria-hidden="true" style="position:absolute;width:0;height:0;overflow:hidden"><defs>']
    for key, (uri, w, h) in IMG_STORE.items():
        parts.append(f'<image id="img-{key}" width="{w}" height="{h}" href="{uri}"/>')
    parts.append("</defs></svg>")
    return "".join(parts)


def img_tag(path: Path) -> str:
    if not path.exists():
        return '<div class="gap">[缺图] ' + html.escape(str(path)) + "</div>"
    uri, w, h = data_uri(path)
    key = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    # 宽高只作为内在比例：显示尺寸由 CSS 统一高度决定，这里不再做 dpi 换算
    wide = (w / h) > 3.2 if h else False
    cls = "figuse wide" if wide else "figuse"
    return (f'<svg class="{cls}" viewBox="0 0 {w} {h}" '
            f'width="{w}" height="{h}"><use href="#img-{key}"/></svg>')



def split_blanks(s: str) -> list[str]:
    return [x.strip() for x in s.replace("、", ";").replace(",", ";").replace("，", ";").split(";") if x.strip()]


paper = {}
run_dir = Path(".")
fig_labels: dict[str, str] = {}
REPAIRED_LAYOUT = True


def main() -> int:
    global paper, run_dir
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
    # 单生报告里不重复写「学生」这一列，名字已经在标题与页码上
    multi = len(students) > 1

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

    # 图注：从 01-paper/figures.json 取每张图「这是什么图」，顺带取出「图 a」这样的标号
    fig_labels.clear()
    fpath = run_dir / "01-paper" / "figures.json"
    if fpath.exists():
        try:
            for rec in (read_json(fpath).get("figures", [])):
                cap = (rec.get("caption") or "").strip()
                m = re.match(r"^图\s*([a-zA-Z0-9一二三四五六七八九十])\s*[：:、]", cap)
                label = f"图 {m.group(1)}" if m else ""
                fig_labels[rec.get("file", "")] = label or cap
        except Exception:  # noqa: BLE001
            fig_labels.clear()
    # 变式图（从题库复制来的）图注
    apath = run_dir / "04-analysis" / "figures.json"
    if apath.exists():
        try:
            for rec in (read_json(apath).get("figures", [])):
                cap = (rec.get("caption") or "").strip()
                if cap:
                    fig_labels[rec.get("file", "")] = cap
        except Exception:  # noqa: BLE001
            pass

    # 左侧目录（老师随时跳转）
    cl_list = sorted(students[0]["clusters"], key=lambda x: -x["lost"]) if (focus and students) else []
    toc_clusters = "".join(
        f'<li class="lvl3"><a href="#c{i}">{html.escape(c["name"])}</a></li>'
        for i, c in enumerate(cl_list, start=1))
    sidebar = f"""<nav class="sidebar" id="toc">
<h3>目录</h3>
<ul>
<li class="lvl1"><a href="#s1">一、需要你顺手核对的地方</a></li>
<li class="lvl1"><a href="#s2">二、结论</a></li>
<li class="lvl1"><a href="#s3">三、逐问题拆解</a></li>
{toc_clusters}
</ul>
</nav>
<button id="toc-toggle" title="收起/展开目录">≡</button>"""

    # ------------------------------------------------------------ 组装
    parts = [f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=1080,initial-scale=1">
<title>{html.escape(meta.get('paper'))} 学情报告</title>
<style>{CSS}</style></head><body>
{sidebar}
<div class="clusterbar" id="clusterbar"></div>
<div class="doc">
<section class="page">
<h1>{html.escape(focus or '')}{' ' if focus else ''}学情报告</h1>
<p class="meta">{html.escape(meta.get('paper'))}</p>
<p class="meta">生成时间 {html.escape(meta.get('generated'))}　卷面满分 {full:g} 分　学生 {cls['n']} 人　采分点为按题面估值，不是官方评分细则</p>
<p class="small">本报告由逐空判分数据现算生成：总分、热力图、聚类表三处同源。截图取自答题卡精裁块，不是整页图。</p>
<p class="small">样本说明：本批仅 {cls['n']} 名学生，统计结论只描述现象，不构成班级或教师层面的普遍判断。</p>
</section>"""]

    # 识别提醒：只告诉老师「哪一空、要核对什么」，能点的直接跳到那张错题卡
    wrong_blanks = {w["blank"] for s in students for w in s["wrongs"]}
    arows = []
    for a in alerts:
        b = a["blank"]
        if b not in wrong_blanks:
            continue          # 没有扣分的空没有卡片可跳，不列
        arows.append(f"<tr><td>{html.escape(b)}</td><td>{fh(a['note'])}</td>"
                     f"<td class='small'><a href=\"#{anchor_id(b)}\">看这一空</a></td></tr>")
    alert_body = (f"<table><tr><th>空号</th><th>请核对的地方</th><th>定位</th></tr>{''.join(arows)}</table>"
                  if arows else
                  '<p class="ok">手写内容都读得清，没有需要你再确认的地方。</p>')
    parts.append(f"""<section class="page">
<h2 id="s1">一、需要你顺手核对的地方</h2>
<p>下面几处是已扣分、且两遍读数有出入的空，已经放大对照并把判分定下来。你只需要对着答题卡截图看一眼：那是不是学生写的那句话。</p>
{alert_body}
<p class="small">看不懂不影响使用——标记的空已按放大图判分，这里只是把「拿不准的地方」摊开给你抽查。</p>
</section>""")

    # 结论
    total_rows = "".join(
        (f"<tr><td>{html.escape(s['id'])}</td>" if multi else "<tr>")
        + f"<td class='num'>{s['total']:g}</td>"
        f"<td class='num'>{s['lost']:g}</td><td class='num'>{s['total'] / full:.1%}</td></tr>" for s in students)
    parts.append(f"""<section class="page">
<h2 id="s2">二、结论</h2>
<h3>总分</h3>
<table><tr>{'<th>学生</th>' if multi else ''}<th>总分</th><th>失分</th><th>得分率</th></tr>{total_rows}</table>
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
        body += (f"<tr><td>{html.escape(s['id'])}</td>{cells}</tr>" if multi
                 else f"<tr>{cells}</tr>")
    parts.append(f'<table class="heat"><tr>{"<th>学生</th>" if multi else ""}{head}</tr>{body}</table>')

    # 扣分考点（按题 × 考点，只列真正失分的考点，扣分按该考点的空算）
    parts.append(f"<h3>被扣分的考点</h3><table><tr>{'<th>学生</th>' if multi else ''}"
                 "<th>题号</th><th>考点</th><th>涉及空号</th><th>扣分</th></tr>")
    for s in students:
        for q in qnos:
            got = s["questions"].get(q, {}).get("got", 0)
            mx = s["questions"].get(q, {}).get("max", paper[q]["points"])
            if got >= mx - 1e-6:
                continue
            per_topic: dict[str, dict] = {}
            for bid, b in paper[q]["blanks"].items():
                d = s["blanks"].get(bid)
                if not d:
                    continue
                lost = round(d["max"] - d["got"], 2)
                if lost <= 1e-6:
                    continue          # 满分考点不列
                rec = per_topic.setdefault(b["topic"], {"lost": 0.0, "blanks": []})
                rec["lost"] += lost
                rec["blanks"].append(bid)
            lead = f"<td>{html.escape(s['id'])}</td>" if multi else ""
            for t, rec in sorted(per_topic.items(), key=lambda kv: -kv[1]["lost"]):
                parts.append(f"<tr>{lead}<td>{q}</td>"
                             f"<td>{html.escape(t + ' ' + topic_names.get(t, ''))}</td>"
                             f"<td class='small'>{html.escape('、'.join(rec['blanks']))}</td>"
                             f"<td class='num'>{rec['lost']:g}</td></tr>")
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
        # 满分考点不列：老师只看要补的
        if d["lost"] <= 1e-6:
            continue
        rate = d["got"] / d["max"] if d["max"] else 0
        parts.append(f"<tr><td>{html.escape(t)}</td><td>{html.escape(topic_names.get(t, ''))}</td>"
                     f"<td class='num'>{d['max']:g}</td><td class='num'>{d['got']:g}</td>"
                     f"<td class='num'>{d['lost']:g}</td><td class='num'>{rate:.1%}</td></tr>")
    parts.append("</table>")

    # 聚类表（把「接下来两周怎么练」并进来，作为一列）
    parts.append("<h3>问题聚类与可提分</h3>")
    for s in students:
        parts.append(f"<h4>{html.escape(s['id'])}（可提分合计 {sum(c['lost'] for c in s['clusters']):g} 分，总分 + 可提分 = {s['total'] + sum(c['lost'] for c in s['clusters']):g}）</h4>")
        parts.append("<table><tr><th>问题描述</th><th>涉及题号</th><th>涉及考点</th><th>涉及空号</th><th>可提分</th><th>接下来两周怎么练</th></tr>")
        for c in s["clusters"]:
            qs = sorted({s["blanks"][b]["question"] for b in c["blanks"] if b in s["blanks"]},
                        key=lambda x: int(x) if x.isdigit() else 99)
            topics = "、".join(t for t in (c["topics"] or "").split(";") if t)
            parts.append(f"<tr><td>{html.escape(c['name'])}</td>"
                         f"<td class='num'>{html.escape('、'.join('Q' + q for q in qs))}</td>"
                         f"<td class='small'>{html.escape(topics)}</td>"
                         f"<td class='small'>{html.escape('、'.join(c['blanks']))}</td>"
                         f"<td class='num'>{c['lost']:g}</td>"
                         f"<td class='small'>{fh(c['advice'])}</td></tr>")
        parts.append("</table>")
    parts.append("</section>")

    # 逐问题拆解：按问题聚类组织，一类一张卡，卡内列该类的所有错空
    parts.append('<section class="page"><h2 id="s3">三、逐问题拆解</h2>'
                 '<p>按问题聚类组织。每张卡是一类问题，卡内列出该类的错空、学生作答、参考答案、错因、答题卡截图与同类题训练。</p>')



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
            groups: list[list[dict]] = []
            index: dict[int, list[dict]] = {}
            for w in members:
                key = id(w["practice"])
                if key in index:
                    index[key].append(w)
                else:
                    index[key] = [w]
                    groups.append(index[key])
            parts.append(f"""
<div class="card cluster" id="c{ci}">
  <div class="head"><h3>{ci}. {html.escape(c["name"])}</h3>
  <span class="score">可提 {c["lost"]:g} 分</span></div>
  <p class="sub">涉及空号　{html.escape("、".join(c["blanks"]))}</p>
  {''.join(wrong_html(s, g, c["name"]) for g in groups)}
</div>""")
        rest = [w for w in s["wrongs"] if w["blank"] not in used]
        if rest:
            parts.append(f"""
<div class="card cluster">
  <div class="head"><h3>未归类</h3><span class="score">可提 {sum(w["max"] - w["got"] for w in rest):g} 分</span></div>
  {''.join(wrong_html(s, w) for w in rest)}
</div>""")
    parts.append("</section>")

    parts.append("""</div>
<script>
(function(){
  var bar = document.getElementById('clusterbar');
  var cards = [].slice.call(document.querySelectorAll('.card.cluster'));
  if (bar && cards.length) {
    var upd = function(){
      var cur = null;
      cards.forEach(function(c){
        var h = c.querySelector('.head');
        if (h && h.getBoundingClientRect().bottom <= 2) cur = c;
      });
      if (cur) {
        var h = cur.querySelector('.head h3');
        bar.textContent = h ? h.textContent : '';
        bar.style.display = 'block';
      } else {
        bar.style.display = 'none';
      }
    };
    window.addEventListener('scroll', upd, {passive: true});
    upd();
  }
  var btn = document.getElementById('toc-toggle');
  if(!btn) return;
  btn.addEventListener('click', function(e){
    e.stopPropagation();
    document.body.classList.toggle('hide-toc');
  });
})();
</script>
</body></html>""")
    body_html = finalize_tables("\n".join(parts))
    # 图片按内容哈希去重：data URI 只出现一次，页面里用 <use> 引用
    body_html = body_html.replace("</body>", img_store_html() + "</body>")
    doc_html = body_html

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

def answer_html(blank_el, prefix: str) -> str:
    """答案渲染：文本直接显示；答案是对象图时显示图。"""
    txt = (blank_el.findtext("answer") or "").strip()
    rel = (blank_el.findtext("answerImage") or "").strip()
    if rel:
        return (f'<span class="ans-img"><img src="{prefix}{rel}" alt="答案图">'
                f'<span class="cap">{txt or "答案见答案图"}</span></span>')
    return formula_html(txt)


def wrong_html(s: dict, ws, cluster_name: str = "") -> str:
    """一条归因条目一张卡：卡内并列该条目的所有空，共用题干、设问与一道同类题。"""
    if isinstance(ws, dict):
        ws = [ws]
    w0 = ws[0]
    q = data_blanks_question(w0["blank"], s)
    qq = paper[q]
    same_q = [w for w in ws if data_blanks_question(w["blank"], s) == q] or [w0]
    blanks = [w["blank"] for w in same_q]
    got = sum(w["got"] for w in same_q)
    mx = sum(w["max"] for w in same_q)
    metas = [qq["blanks"].get(b, {}) for b in blanks]
    subs = [m.get("sub") or "1" for m in metas]
    order = sorted(qq["subs"], key=lambda x: (len(x), x))
    target_sub = max(subs, key=lambda x: order.index(x) if x in order else 0) if subs else "1"
    stem = qq["stem"]
    # 题干里已经用「表：选项｜…」把四条说法列全时，不要再把 <option> 印一遍：
    # 卡上会先出现一张带 A–D 的表，紧接着又出现 A．…D．，同一组选项说两遍。
    table_opts = bool(re.search(r"表：[^。]{0,40}选项", stem or ""))
    qq_opts = [] if table_opts else qq["options"]
    # subs_html 在下面拿到 sub_figs 之后再生成（这里只是占位，避免重复计算）
    # 只有「整题共用」的选项在这里统一列出；小问选项由 sub_chain_html 逐段印
    q_opts = [(k, v) for k, v, sub in qq_opts if not sub]
    opts = "".join(f"<p class='field'><b>{k}．</b>{fh(v)}</p>" for k, v in q_opts)
    anchors = "".join(f'<span id="{anchor_id(b)}"></span>' for b in blanks)
    rows = []
    for w, meta in zip(same_q, metas):
        ans = meta.get("answer", w["answer"])
        aimg = meta.get("answerImage") or ""
        if aimg:
            p_ans = Path(aimg) if Path(aimg).is_absolute() else (run_dir / aimg)
            ans_html = (f'<span class="ans-img">{img_tag(p_ans)}'
                        f'<span class="cap">{fh(ans)}</span></span>') if p_ans.is_file() else fh(ans)
        else:
            ans_html = fh(ans)
        rows.append(
            f'<div class="wrongbox"><span class="k">学生作答（{html.escape(w["blank"])}）</span>　'
            f'{fh(w["student_answer"]) or "（空答）"}</div>'
            f'<div class="answer"><span class="k">参考答案（{html.escape(w["blank"])}）</span>　{ans_html}</div>'
            f'<div class="field"><span class="k">为什么错（{html.escape(w["blank"])}）</span>　{fh(w["why"])}</div>')
    practice = w0["practice"]
    gap = f'<p class="gap">题库缺口：{fh(w0["gap"])}</p>' if w0["gap"] else ""
    practice_fig = (practice.get("figure") or "").strip()
    pfig_html = ""
    if practice_fig:
        pfig_paths: list[Path] = []
        missing: list[str] = []
        for pf in [x.strip() for x in practice_fig.split(";") if x.strip()]:
            pp = run_dir / pf
            if not pp.exists():
                pp = PROJECT_ROOT / pf
            if pp.exists():
                pfig_paths.append(pp)
            else:
                missing.append(pf)
        if pfig_paths:
            pfig_html = fig_row(pfig_paths)
        if missing:
            pfig_html += (f"<p class='small' style='color:#b3261e'>"
                          f"变式题图缺失：{fh('、'.join(missing))}</p>")
    elif "图" in (practice.get("stem") or ""):
        pfig_html = ("<p class='small' style='color:#b3261e'>"
                     "变式题题干提到图，但没有配图；请从题库补图或改写题干。</p>")
    shots = []
    seen = set()
    for w in same_q:
        ev = w["evidence"]
        if ev and ev not in seen:
            seen.add(ev)
            shots.append(f'<div class="shot">{img_tag(run_dir / ev)}</div>')
    q_figs: list[Path] = []
    for x in (qq.get("fig") or "").split(";"):
        x = x.strip()
        if x and (run_dir / x).exists():
            q_figs.append(run_dir / x)
    sub_figs: dict[str, list[Path]] = {}
    for fv in [(qq.get("subfig") or {}).get(target_sub, "")] + [m.get("figure") or "" for m in metas]:
        for x in (fv or "").split(";"):
            x = x.strip()
            if x and (run_dir / x).exists():
                sub_figs.setdefault(target_sub, []).append(run_dir / x)
    sub_paths = {p for ps in sub_figs.values() for p in ps}
    q_figs = [p for p in q_figs if p not in sub_paths]
    for k in sub_figs:
        sub_figs[k] = list(dict.fromkeys(sub_figs[k]))
    q_fig_html = fig_row(q_figs)
    subs_html = sub_chain_html({**qq, "options": qq_opts}, target_sub, sub_figs, set(blanks))
    practice_body = practice_html(practice["stem"], pfig_html or "")
    return f"""
<div class="item" id="{anchor_id(blanks[0])}">
  {anchors}
  <div class="head"><div><h4>第 {html.escape(q)} 题　{html.escape("、".join(blanks))}</h4>
  {f'<div class="crumb">问题类型：{html.escape(cluster_name)}</div>' if cluster_name else ''}</div>
  <span class="score">得分 {got:g}/{mx:g}</span></div>
  <div class="field"><span class="k">题干</span><div class="qstem">{render_inline_tables(fh(stem))}</div></div>
  {q_fig_html}
  {f"<div class='field'><span class='k'>设问</span><div class='qstem'>{subs_html}</div></div>" if subs_html else ""}
  {f"<div class='field'><span class='k'>选项</span>{opts}</div>" if opts else ""}
  {''.join(rows)}
  {''.join(shots)}
  <div class="practice">
<h4>同类题训练（变式 {html.escape(w0["variant"])}）</h4>
{gap}
<div class="stem">{practice_body}</div>
<p class="field"><span class="k">答案</span>　{fh(practice["answer"])}</p>
<p class="sol"><span class="k">过程</span>　{fh(practice["solution"])}</p>
  </div>
</div>"""


def data_blanks_question(blank: str, s: dict) -> str:
    return s["blanks"][blank]["question"]


if __name__ == "__main__":
    raise SystemExit(main())




