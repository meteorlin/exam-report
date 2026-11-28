"""输入登记与转换：枚举 data 下的图片与试卷 PDF，PDF 转图，登记尺寸/哈希/环境。

规矩：只读 data；答题卡目录内除图片外的文件不参与识别。
用法：python ingest.py --run runs/<ts>
"""
from __future__ import annotations

import argparse
import platform
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from PIL import Image, __version__ as PIL_VERSION  # noqa: E402

from common import (DATA_DIR, PROJECT_ROOT, PROJECT_ROOT as ROOT, log, now_iso, sha256_file,
                    stage, write_json, iter_images)  # noqa: E402




def find_tool(*names: str) -> str | None:
    for name in names:
        p = shutil.which(name)
        if p:
            return p
    return None


def parse_pages(spec: str | None) -> list[int] | None:
    """把 "13-24" 或 "1-12,20" 解析成页码列表；不给就返回 None（整本）。"""
    if not spec:
        return None
    out: list[int] = []
    for part in str(spec).split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            out.extend(range(int(a), int(b) + 1))
        else:
            out.append(int(part))
    return out or None


def pdf_to_png(pdf: Path, out_dir: Path, dpi: int = 150,
               pages: list[int] | None = None) -> list[Path]:
    """PDF 转页图；pages 给页码（1 基）时只转这一段。

    同一个 PDF 既装试卷又装答案时，必须按页段分别转图，否则答案页会被
    当成卷面页登记（见 00-run.md 的「同一份 PDF 兼作卷面与答案」）。
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    tool = find_tool("pdftoppm")
    if tool:
        cmd = [tool, "-r", str(dpi), "-png"]
        contiguous = pages and pages == list(range(min(pages), max(pages) + 1))
        if contiguous:
            cmd += ["-f", str(min(pages)), "-l", str(max(pages))]
        cmd += [str(pdf), str(out_dir / "p")]
        subprocess.run(cmd, capture_output=True)
        found = sorted(out_dir.glob("p-*.png"))
        if pages and not contiguous:
            keep = {f"p-{i:02d}.png" for i in pages}
            keep |= {f"p-{i}.png" for i in pages}
            for p in found:
                if p.name not in keep:
                    p.unlink(missing_ok=True)
            found = sorted(out_dir.glob("p-*.png"))
        if found:
            return found
    gs = find_tool("gswin64c", "gswin32c", "gs")
    if gs:
        subprocess.run([gs, "-dNOPAUSE", "-dBATCH", "-sDEVICE=png16m", f"-r{dpi}",
                        f"-sOutputFile={out_dir / 'p-%02d.png'}", str(pdf)], capture_output=True)
        found = sorted(out_dir.glob("p-*.png"))
        if pages:
            keep = {f"p-{i:02d}.png" for i in pages} | {f"p-{i}.png" for i in pages}
            for p in found:
                if p.name not in keep:
                    p.unlink(missing_ok=True)
            found = sorted(out_dir.glob("p-*.png"))
        return found
    raise SystemExit("找不到 PDF 转图工具（pdftoppm 或 ghostscript）")


def rel_display(p: Path, base: Path) -> str:
    try:
        return str(p.relative_to(base)).replace("\\", "/")
    except ValueError:
        return str(p).replace("\\", "/")


def describe_images(paths: list[Path], base: Path) -> list[dict]:
    out = []
    for p in paths:
        with Image.open(p) as im:
            w, h = im.size
            mode = im.mode
        out.append({
            "path": rel_display(p, base),
            "width": w,
            "height": h,
            "mode": mode,
            "bytes": p.stat().st_size,
            "sha256": sha256_file(p),
        })
    return out


def student_entry(imgs: list[Path]) -> dict:
    """把学生目录里的图分成「整页」与「补充图」两类。

    整页按文件名纯数字排序，页序就是数字；其余（例如 18-6-2绘图.png）只作
    某一问的补充裁图，不占页序、不参与分页。识别阶段按 pages 逐页跑。
    """
    pages, extras = [], []
    for p in imgs:
        (pages if p.stem.isdigit() else extras).append(p)
    pages.sort(key=lambda p: int(p.stem))
    page_list = describe_images(pages, DATA_DIR)
    for i, item in enumerate(page_list, start=1):
        item["page"] = i
    return {
        "images": describe_images(imgs, DATA_DIR),
        "pages": page_list,
        "extras": describe_images(extras, DATA_DIR),
    }


def default_paper_source() -> Path:
    """默认数据目录下发现唯一试卷源；发现不了就要求显式传 --paper-source。"""
    base = DATA_DIR / "真题"
    if base.is_dir():
        docs = [p for p in base.iterdir()
                if p.suffix.lower() in (".docx", ".doc") and "答案" not in p.name]
        if len(docs) == 1:
            return docs[0]
        pdfs = [p for p in base.iterdir()
                if p.suffix.lower() == ".pdf" and "答案" not in p.name]
        if len(pdfs) == 1:
            return pdfs[0]
    img_base = DATA_DIR / "试题"
    if img_base.is_dir():
        dirs = [p for p in img_base.iterdir() if p.is_dir() and iter_images(p)]
        if len(dirs) == 1:
            return dirs[0]
    raise SystemExit("未指定 --paper-source，默认数据目录下也找不到唯一试卷（data/真题 或 data/试题/<年份>）")


def default_scan_source() -> Path:
    """默认数据目录下发现唯一年份的答题卡目录。"""
    base = DATA_DIR / "答题情况"
    if base.is_dir():
        dirs = [p for p in base.iterdir() if p.is_dir() and any(p.glob("*/"))]
        if len(dirs) == 1:
            return dirs[0]
    raise SystemExit("未指定 --scan-source，默认数据目录下也找不到唯一年份的答题卡（data/答题情况/<年份>）")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--dpi", type=int, default=150)
    ap.add_argument("--paper-source",
                    help="试卷源：图片、PDF 或 DOCX；不给则从默认数据目录发现唯一候选")
    ap.add_argument("--answers-source", action="append", default=[],
                    help="答案 PDF，可重复；不给则用试卷目录下的 PDF")
    ap.add_argument("--scan-source",
                    help="答题卡目录；不给则从默认数据目录发现唯一年份目录")
    ap.add_argument("--paper-pages", default="",
                    help="试卷 PDF 只取这些页，如 1-12；同一个 PDF 兼作答案时必填")
    ap.add_argument("--answer-pages", default="",
                    help="答案 PDF 只取这些页，如 13-24；同一个 PDF 兼作卷面时必填")
    ap.add_argument("--topics", default="",
                    help="考点枚举表 CSV（放哪都行）；登记进 run 的 00-topics.json，score/verify_pack 直接取")
    args = ap.parse_args()

    run_dir = Path(args.run)
    if not run_dir.is_absolute():
        run_dir = PROJECT_ROOT / run_dir
    run_dir.mkdir(parents=True, exist_ok=True)

    data_paper = Path(args.paper_source) if args.paper_source else default_paper_source()
    data_scan = Path(args.scan_source) if args.scan_source else default_scan_source()
    if not data_paper.is_absolute():
        data_paper = PROJECT_ROOT / data_paper
    if not data_scan.is_absolute():
        data_scan = PROJECT_ROOT / data_scan
    if not data_paper.exists() or not data_scan.exists():
        raise SystemExit(f"输入目录不完整: {data_paper} / {data_scan}")

    metrics: dict = {}
    with stage(run_dir, "ingest", metrics):
        paper_pages = parse_pages(args.paper_pages)
        answer_pages_sel = parse_pages(args.answer_pages)
        paper_base = DATA_DIR
        if data_paper.is_file():
            if data_paper.suffix.lower() == ".pdf":
                paper_images = pdf_to_png(data_paper, run_dir / "01-paper" / "pages",
                                          args.dpi, paper_pages)
                paper_base = run_dir
            elif data_paper.suffix.lower() in (".docx", ".doc"):
                extractor = Path(__file__).with_name("extract_paper.py")
                subprocess.run([sys.executable, str(extractor), "--source", str(data_paper),
                                "--out", str(run_dir / "01-paper")], check=False)
                paper_images = sorted((run_dir / "01-paper" / "page-images").glob("docx-*"))
                paper_base = run_dir
            else:
                paper_images = [data_paper]
                paper_base = data_paper.parent
        else:
            paper_images = iter_images(data_paper)
        if args.answers_source:
            pdfs = [(Path(p) if Path(p).is_absolute() else PROJECT_ROOT / p) for p in args.answers_source]
        else:
            pdfs = sorted(p for p in data_paper.glob("*.pdf") if p.is_file()) if data_paper.is_dir() else []
        # 同一个 PDF 既当卷面又当答案时，必须按页段分开转图；否则答案页会被
        # 静默算成卷面页（旧的尾页去重只在「卷面页数 > 答案页数」时触发）。
        same = [p for p in pdfs if data_paper.is_file()
                and p.resolve() == data_paper.resolve()]
        if same and not (paper_pages and answer_pages_sel):
            raise SystemExit(
                "检测到试卷源与答案源是同一个文件：\n"
                f"  {data_paper}\n"
                f"  这段 PDF 里的页段必须显式分开，否则答案页会被当成卷面页登记。\n"
                f"  两种做法任选：\n"
                f"    1) 用 --paper-pages 1-12 --answer-pages 13-24 指定页段（推荐）；\n"
                f"    2) 先用 pdfseparate/pdfunite（或 qpdf --pages）把答案段抽成单独 PDF，"
                f"再用 --answers-source 指向它。")
        scans = {}
        for student_dir in sorted(p for p in data_scan.iterdir() if p.is_dir()):
            scans[student_dir.name] = iter_images(student_dir)

        answer_pages: list[Path] = []
        conversions = []
        for pdf in pdfs:
            out_dir = run_dir / "01-paper" / "answers"
            pages = pdf_to_png(pdf, out_dir, args.dpi, answer_pages_sel)
            answer_pages.extend(pages)
            conversions.append({
                "pdf": rel_display(pdf, DATA_DIR),
                "pages": len(pages),
                "page_selection": args.answer_pages or "全部",
                "dpi": args.dpi,
                "tool": "pdftoppm",
                "output": str(out_dir.relative_to(run_dir)).replace("\\", "/"),
            })

        # 试卷 PDF 若在答案 PDF 之后又贴了一遍答案页，尾部重复页不算卷面。
        # 判据用哈希相等，不靠页数猜；去掉的页记进日志与 inputs.dropped_tail_pages。
        # 注意：两边都给了页段时不会再出现这种情况；这里保留给「卷面 PDF 自带答案尾页」的旧用法。
        dropped: list[str] = []
        if answer_pages and len(paper_images) > len(answer_pages):
            paper_hash = [sha256_file(p) for p in paper_images]
            answer_hash = [sha256_file(p) for p in answer_pages]
            if paper_hash[-len(answer_hash):] == answer_hash:
                cut = paper_images[-len(answer_pages):]
                dropped = [p.name for p in cut]
                for p in cut:
                    p.unlink(missing_ok=True)
                paper_images = paper_images[:-len(answer_pages)]
                if not paper_images:
                    raise SystemExit("尾页去重后卷面页为空：检查 --paper-pages 是否把整本都当成答案尾页了")

        inputs = {
            "paper": {
                "dir": (str(data_paper.relative_to(DATA_DIR)).replace("\\", "/")
                        if DATA_DIR in data_paper.parents else str(data_paper)),
                "pages": describe_images(paper_images, paper_base),
                "answer_pages": describe_images(answer_pages, run_dir),
                "conversions": conversions,
                "dropped_tail_pages": dropped,
            },
            "students": {
                name: student_entry(imgs) for name, imgs in scans.items()
            },
        }
        write_json(run_dir / "01-paper" / "inputs.json", inputs)

        env = {
            "platform": platform.platform(),
            "python": sys.version,
            "pillow": PIL_VERSION,
            "project_root": str(ROOT),
            "tools": {
                "pdftoppm": find_tool("pdftoppm"),
                "ghostscript": find_tool("gswin64c"),
            },
            "input_pdf": [c["pdf"] for c in conversions],
            "paper_pages": len(paper_images),
            "answer_pages": len(answer_pages),
            "input_images": sum(len(v["images"]) for v in inputs["students"].values()) + len(paper_images),
            "students": list(inputs["students"].keys()),
        }
        write_json(run_dir / "00-env.json", env)

        # 考点枚举表是用户资产，放哪都行；登记一份，下游不必再猜路径
        if args.topics:
            tpath = Path(args.topics)
            if not tpath.is_absolute():
                tpath = PROJECT_ROOT / tpath
            if not tpath.is_file():
                raise SystemExit(f"--topics 指向的文件不存在: {tpath}")
            try:
                registered = str(tpath.resolve().relative_to(PROJECT_ROOT)).replace("\\", "/")
            except ValueError:
                registered = str(tpath.resolve())
            write_json(run_dir / "00-topics.json", {
                "path": registered,
                "sha256": sha256_file(tpath),
                "registered_at": now_iso(),
            })
            log(run_dir, f"[ingest] 考点枚举表登记: {registered}")

        log(run_dir, f"[ingest] 卷面 {len(paper_images)} 页, 答案 {len(answer_pages)} 页 "
                     f"(答案 PDF {len(pdfs)} 个, dpi={args.dpi})")
        if paper_pages or answer_pages_sel:
            log(run_dir, f"[ingest] 按页段转图：卷面 {args.paper_pages or '全部'}、"
                         f"答案 {args.answer_pages or '全部'}；同一 PDF 兼作卷面与答案时必须显式给页段")
        if dropped:
            log(run_dir, f"[ingest] 试卷 PDF 末尾 {len(dropped)} 页与答案页哈希相同，按答案页处理，"
                         f"不重复计入卷面: {dropped[0]}..{dropped[-1]}")
        for name, v in inputs["students"].items():
            page_paths = [i["path"] for i in v["pages"]]
            extra_paths = [i["path"] for i in v["extras"]]
            log(run_dir, f"[ingest] 学生 {name}: 整页 {len(page_paths)} 张 {page_paths}; "
                         f"补充图 {len(extra_paths)} 张 {extra_paths}")

    print(f"输入登记完成: {run_dir / '01-paper' / 'inputs.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
