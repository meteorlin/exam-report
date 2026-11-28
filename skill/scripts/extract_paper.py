"""试卷源解析：同一份卷子只选一种源，DOCX/DOC > 可解析 PDF > 扫描 PDF/图片。

DOCX 直接读文字/表格/内嵌图片；PDF 先读文字层，页图只服务图表与回看；
只有文字层缺失的扫描件或图片才走 OCR。不要同时把 DOCX、PDF、图片都跑一遍。


用法：
  python extract_paper.py --source <paper.docx> --out 工作区/批次/<卷面标识>/01-paper
  python extract_paper.py --source <paper.pdf> --out 工作区/批次/<卷面标识>/01-paper
  python extract_paper.py --source <page.jpg> --out 工作区/批次/<卷面标识>/01-paper

产出：
  01-paper/paper.txt        PDF/DOCX 的原生文字；图片输入不生成
  01-paper/page-images/     PDF 页图（图表裁图与回看用）；DOCX 为内嵌图片
  01-paper/source.json      输入类型、文字来源、页数、图片数、是否走 OCR
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from PIL import Image

ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / "data"


def run(cmd: list[str]) -> int:
    return subprocess.run(cmd, capture_output=True).returncode


def pdf_text(pdf: Path, out: Path) -> tuple[str, int]:
    txt = out / "paper.txt"
    tool = shutil.which("pdftotext")
    if not tool:
        return "", 0
    run([tool, "-layout", str(pdf), str(txt)])
    if not txt.exists():
        return "", 0
    text = txt.read_text(encoding="utf-8", errors="replace")
    return text, len(re.findall(r"[\u4e00-\u9fff]", text))


def pdf_pages(pdf: Path, out: Path, dpi: int) -> list[Path]:
    tool = shutil.which("pdftoppm")
    if not tool:
        return []
    d = out / "page-images"
    d.mkdir(parents=True, exist_ok=True)
    run([tool, "-r", str(dpi), "-png", str(pdf), str(d / "p")])
    return sorted(d.glob("p-*.png"))


def docx_text(docx: Path, out: Path) -> tuple[str, int, list[Path]]:
    from docx import Document

    doc = Document(str(docx))
    lines: list[str] = []
    for p in doc.paragraphs:
        if p.text.strip():
            lines.append(p.text.strip())
    for ti, table in enumerate(doc.tables, 1):
        lines.append(f"[表 {ti}]")
        for row in table.rows:
            lines.append(" | ".join(c.text.strip() for c in row.cells))
    text = "\n".join(lines)
    (out / "paper.txt").write_text(text, encoding="utf-8")
    imgs = out / "page-images"
    imgs.mkdir(parents=True, exist_ok=True)
    n = 0
    for rel in doc.part.rels.values():
        if "image" not in rel.reltype:
            continue
        part = rel.target_part
        ext = Path(part.partname).suffix or ".png"
        (imgs / f"docx-{n:02d}{ext}").write_bytes(part.blob)
        n += 1
    return text, len(re.findall(r"[\u4e00-\u9fff]", text)), sorted(imgs.glob("docx-*"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--dpi", type=int, default=150)
    args = ap.parse_args()

    src = Path(args.source)
    if not src.is_absolute():
        src = ROOT / src
    out = Path(args.out)
    if not out.is_absolute():
        out = ROOT / out
    out.mkdir(parents=True, exist_ok=True)

    suffix = src.suffix.lower()
    info = {"source": str(src), "kind": "", "text_chars": 0, "pages": 0, "images": 0, "ocr": True}
    if suffix in (".docx", ".doc"):
        text, chars, imgs = docx_text(src, out)
        info.update({"kind": "docx", "text_chars": chars, "images": len(imgs), "ocr": False})
    elif suffix == ".pdf":
        text, chars = pdf_text(src, out)
        pages = pdf_pages(src, out, args.dpi)
        info.update({"kind": "pdf", "text_chars": chars, "pages": len(pages), "images": len(pages),
                     "ocr": chars < 80 * max(1, len(pages))})
    elif suffix in (".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff"):
        info.update({"kind": "image", "pages": 1, "images": 1, "ocr": True})
    else:
        raise SystemExit(f"不支持的试卷源: {src}")

    (out / "source.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
