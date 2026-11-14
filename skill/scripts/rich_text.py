"""把题库文本渲染成可读 HTML：公式转上下标，内联表格还原成 <table>。

报告渲染（render_report.py）与两个管理页面共用这一份实现，避免同一段文字在
三处长得不一样。表格标记沿用题库既有写法：`表格｜…`、`表：…｜…`、`序号｜…；…`。
"""
from __future__ import annotations

import re

from common import formula_html

PLACEHOLDER = re.compile(r"[＿_]{2,}")
TABLE_MARK = "表格｜"
TABLE_HEAD = re.compile(r"(?:表：|下表[：:])([^。\n]*(?:｜[^。\n]*)+)")
TABLE_SEQ = re.compile(r"(序号｜[^。\n]*；[^。\n]*)")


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


def render_inline_tables(html: str) -> str:
    """把内联表格还原成真正的表格：支持「表格｜…」与「表：…」「下表：…」。"""
    if TABLE_MARK in html:
        pre, rest = html.split(TABLE_MARK, 1)
        rest, _, after = rest.partition("\n")
        rows = _split_rows(rest)
        if rows and (("｜" in rows[0]) or ("|" in rows[0])):
            return pre + _rows_to_table(rows) + (("\n" + after) if after else "")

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


def rich(text: str) -> str:
    """公式与表格一起处理。先转公式（顺带转义），再认表格标记。"""
    return render_inline_tables(formula_html(text or ""))
