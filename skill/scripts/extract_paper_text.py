# -*- coding: utf-8 -*-
"""把一份试卷的「题目区 + 答案区」摊成纯文本，供模型直接读并产出 paper.xml。

分工（这是本 skill 的硬规矩）：
- 脚本只负责抽文本、标出图片所在位置，不做任何语义判断；
- 模型读这份文本，产出 paper v2（题干、小问、空、每个空的答案），
  并自行判断「多出来的子空」与「答案条目」怎么对应——对齐是语义活，不交给正则；
- 脚本只校验结构（`validate_xml.py`）与资源（图/答案图是否落盘）。

用法：
  python skill/scripts/extract_paper_text.py --source data/真题/某卷.docx --out work/paper-text.txt

输出格式：
  【题目区】
  1．……⟦图⟧
  （1）……
  【答案区】
  【Q1】1. C
"""
from __future__ import annotations

import argparse
import hashlib
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from docx import Document  # noqa: E402
from docx.oxml.ns import qn  # noqa: E402

from answer_region import parse_answers, save_image, to_prompt_text  # noqa: E402

ANS_MARK = re.compile(r"参考答案|答案与解析|^【1题答案】$")


def docx_blocks(path: Path, fig_dir: Path | None) -> list[str]:
    """按文档顺序取段落与表格；图片就地导出并标 ⟦图:文件名⟧。

    表格要单独遍历（doc.paragraphs 不含表格），单元格里若是图也一并导出——
    很多卷子的「已知条件表」（Ksp、速率数据）整张是图片，漏了就丢条件。
    """
    doc = Document(str(path))
    rels = {rid: rel for rid, rel in doc.part.rels.items() if "image" in rel.reltype}
    seen: dict[str, str] = {}
    n = 0

    def mark(el) -> str:
        nonlocal n
        rid = (el.get(qn("r:id")) or el.get(qn("r:embed"))
               or el.get("{urn:schemas-microsoft-com:office:office}relid"))
        rel = rels.get(rid or "")
        blob = rel.target_part.blob if rel is not None else b""
        key = hashlib.sha256(blob).hexdigest()[:16] if blob else ""
        if key and key in seen:
            return f"⟦图:{seen[key]}⟧"
        n += 1
        if rel is not None and fig_dir is not None:
            ext = Path(rel.target_part.partname).suffix or ".png"
            saved = save_image(blob, fig_dir / f"doc-{n:03d}{ext}")
            seen[key] = saved.name
            return f"⟦图:{saved.name}⟧"
        return "⟦图⟧"

    out: list[str] = []
    for p in doc.paragraphs:
        parts = []
        for el in p._p.iter():
            if el.tag in (qn("w:t"), qn("m:t")):
                parts.append(el.text or "")
            elif el.tag in ("{urn:schemas-microsoft-com:vml}imagedata",
                            "{http://schemas.openxmlformats.org/drawingml/2006/main}blip"):
                parts.append(mark(el))
        line = "".join(parts).strip()
        if line:
            out.append(line)
    for tb in getattr(doc, "tables", []):
        for row in tb.rows:
            cells = []
            for c in row.cells:
                inner = []
                for el in c._tc.iter():
                    if el.tag in (qn("w:t"), qn("m:t")):
                        inner.append(el.text or "")
                    elif el.tag in ("{urn:schemas-microsoft-com:vml}imagedata",
                                    "{http://schemas.openxmlformats.org/drawingml/2006/main}blip"):
                        inner.append(mark(el))
                cells.append("".join(inner).strip())
            line = " | ".join(c for c in cells if c)
            if line:
                out.append(f"表格｜{line}")
    return out


def pdf_lines(path: Path) -> list[str]:
    """PDF 文字层按词框坐标重建阅读顺序（双栏按页中线分左右栏）。"""
    xhtml = "{http://www.w3.org/1999/xhtml}"
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "b.xml"
        subprocess.run(["pdftotext", "-bbox-layout", str(path), str(out)],
                       capture_output=True)
        raw = out.read_text(encoding="utf-8", errors="replace") if out.exists() else ""
    if not raw:
        return []
    from lxml import etree
    root = etree.fromstring(raw.encode("utf-8"))
    lines: list[str] = []
    for page in root.iter(xhtml + "page"):
        mid = float(page.get("width") or 0) / 2
        left, right = [], []
        for line in page.iter(xhtml + "line"):
            text = "".join((w.text or "") for w in line.iter(xhtml + "word")).strip()
            if not text:
                continue
            try:
                x0, x1 = float(line.get("xMin")), float(line.get("xMax"))
                y = float(line.get("yMin"))
            except (TypeError, ValueError):
                continue
            (left if x1 <= mid + 8 else right if x0 >= mid - 8 else left).append((y, x0, text))
        lines += [t for _, _, t in sorted(left)]
        lines += [t for _, _, t in sorted(right)]
    return lines


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True, help="试卷文件（.docx 优先，其次 .pdf）")
    ap.add_argument("--out", required=True)
    ap.add_argument("--fig-dir", default="", help="答案区/题干里的图导出到这个目录")
    ap.add_argument("--question-source", choices=["docx", "pdf", "auto"], default="docx",
                    help="题目区取哪个源：docx（默认，稳妥）/ pdf（单栏 PDF 更准）/ auto")
    args = ap.parse_args()
    src = Path(args.source)
    if not src.is_file():
        raise SystemExit(f"源文件不存在: {src}")

    if src.suffix.lower() == ".pdf":
        lines = pdf_lines(src)
        body = "\n".join(lines)
        text = f"【题目区】\n{body}\n\n【答案区】\n（该 PDF 无答案区；若另有答案文件，用 --source 再跑一次）\n"
    else:
        fig_dir = Path(args.fig_dir) if args.fig_dir else None
        if fig_dir:
            fig_dir.mkdir(parents=True, exist_ok=True)
        blocks = docx_blocks(src, fig_dir)
        cut = next((i for i, x in enumerate(blocks) if ANS_MARK.search(x.strip())), len(blocks))
        qtext_lines = blocks[:cut]
        # 题目区优先用同目录 PDF 的文字层：DOCX 里的公式/专业符号常以 OLE 对象给出，
        # 只留一个「⟦图:doc-027.png⟧」模型读不出式子；PDF 文字层里式子就是文本。
        sibling = src.with_suffix(".pdf")
        use_pdf = args.question_source == "pdf" or (
            args.question_source == "auto" and sibling.is_file())
        if use_pdf and sibling.is_file():
            pdf_text = "\n".join(pdf_lines(sibling))
            if len(pdf_text) > 200:
                extras = [x for x in qtext_lines
                          if x.startswith("表格｜") or re.fullmatch(r"(⟦图:[^⟧]+⟧)+", x.strip())]
                qtext = ("（题目区取自同目录 PDF 文字层，公式为文本；下列表格/图来自同卷 DOCX）\n"
                         + pdf_text + "\n\n【题目区补充（DOCX 表格与图）】\n" + "\n".join(extras))
            else:
                qtext = "\n".join(qtext_lines)
        else:
            qtext = "\n".join(qtext_lines)
        atext = "\n".join(blocks[cut:]) or "（该文件没有答案区；若答案在另一个文件里，用 --source 单独跑一次）"
        text = f"【题目区】\n{qtext}\n\n【答案区】\n{atext}\n"

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"写出 {out}（{len(text)} 字）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
