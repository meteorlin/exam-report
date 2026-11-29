"""输入登记与转换：登记工作区批次，枚举答题卡图片与试卷 PDF，PDF 转图。

规矩：只读用户给的输入；产物只写工作区批次目录，不再建时间戳目录。
用法：python ingest.py --batch <卷面标识> --paper-source <试卷> --scan-source <答题卡目录>
     （同一份卷子再登记一批学生时，用同一个 --batch，学生并进已有批次）
"""
from __future__ import annotations

import argparse
import json
import platform
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from PIL import Image, __version__ as PIL_VERSION  # noqa: E402

import workspace as ws  # noqa: E402
import paper_asset  # noqa: E402
from common import (DATA_DIR, PROJECT_ROOT, PROJECT_ROOT as ROOT, log, now_iso, resolve_topics,
                    sha256_file, stage, write_json, iter_images)  # noqa: E402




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
    """数据目录里发现唯一试卷源；发现不了就要求显式传 --paper-source。"""
    base = DATA_DIR
    docs: list[Path] = []
    for p in sorted(base.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in (".docx", ".doc", ".pdf"):
            continue
        name = p.name.lower()
        if "答题" in name or any(k in name for k in ("答案", "answer", "解析")):
            continue
        docs.append(p)
    if len(docs) == 1:
        return docs[0]
    img_dirs = []
    for d in sorted(p for p in base.rglob("*") if p.is_dir()):
        if not any(h in str(d.relative_to(base)).lower() for h in ("真题", "试题", "试卷")):
            continue
        imgs = iter_images(d)
        if imgs and not any(s.is_dir() and iter_images(s) for s in d.iterdir()):
            img_dirs.append(d)
    if len(img_dirs) == 1:
        return img_dirs[0]
    raise SystemExit("未指定 --paper-source，数据目录下也找不到唯一试卷（多个候选时请显式指定）")


def default_scan_source() -> Path:
    """数据目录里发现唯一的答题卡目录（每生一个子目录）。"""
    cands = []
    for d in sorted(p for p in DATA_DIR.rglob("*") if p.is_dir()):
        subs = [s for s in d.iterdir() if s.is_dir() and not s.name.startswith((".", "_"))]
        if subs and any(iter_images(s) for s in subs):
            cands.append(d)
    cands = [d for d in cands if not any(o != d and d in o.parents for o in cands)]
    if len(cands) == 1:
        return cands[0]
    raise SystemExit("未指定 --scan-source，数据目录下也找不到唯一答题卡目录（data/答题情况/<年份>）")


def resolve_batch(arg: str | None, default_name: str) -> Path:
    """批次目录：绝对路径直用，相对路径优先按当前目录解析，否则当作工作区里的批次名。"""
    if arg:
        p = Path(arg)
        if p.is_absolute():
            return p
        for cand in (Path.cwd() / p, PROJECT_ROOT / p):
            if cand.exists():
                return cand
        return ws.batch_dir(str(p))
    return ws.batch_dir(default_name)


def load_preflight() -> dict:
    """读执行前确认清单；没有或没确认过就退回 preflight 这一步。"""
    p = ws.preflight_path()
    if not p.is_file():
        raise SystemExit(
            "还没有执行前确认。先跑：\n"
            f"  {sys.executable} {Path(__file__).with_name('preflight.py')} "
            "--paper <试卷> --answers <答案> --scan <答题卡目录>\n"
            "把清单给用户逐项确认，确认后加 --confirm 再跑一次，然后回来登记输入。")
    try:
        m = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise SystemExit(f"执行前确认清单不可解析：{p}（{exc}）")
    if m.get("status") != "confirmed":
        raise SystemExit(
            f"执行前确认清单还是 pending：{p}\n"
            "把清单给用户逐项确认，确认后带 --confirm 重跑 preflight.py。")
    return m


def check_batch_confirmed(manifest: dict, batch_name: str) -> None:
    """确认过的批次名与这次要建的不一致时停下，不悄悄换名字。"""
    want = (manifest.get("batch") or {}).get("name") or ""
    if want and batch_name and want != batch_name:
        raise SystemExit(
            f"确认的批次是「{want}」，这次要建「{batch_name}」。\n"
            f"换批次名就重新确认一次；要为这一批单独登记，先重跑 preflight.py --batch {batch_name}。")


def merge_inputs(run_dir: Path, inputs: dict) -> dict:
    """同一批次再登记一批学生时并进已有 inputs.json，不覆盖先前的学生。"""
    old_path = run_dir / "01-paper" / "inputs.json"
    if not old_path.is_file():
        return inputs
    try:
        old = json.loads(old_path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return inputs
    old_pages = [p.get("sha256") for p in (old.get("paper") or {}).get("pages") or []]
    new_pages = [p["sha256"] for p in inputs["paper"]["pages"]]
    if old_pages and old_pages != new_pages:
        raise SystemExit(
            "这个批次已经登记过另一份卷面（页数或内容不同）。\n"
            "一份卷子一个批次：换卷面请用新的 --batch <卷面标识>；"
            "换的是同一份卷子的页图，就先删掉该批次的 01-paper/ 再登记。")
    old_students = old.get("students") or {}
    merged = dict(old_students)
    added, updated = [], []
    for name, entry in inputs["students"].items():
        (updated if name in merged else added).append(str(name))
        merged[name] = entry
    keep = [n for n in old_students if n not in inputs["students"]]
    inputs["students"] = merged
    if old.get("paper", {}).get("answer_pages") and not inputs["paper"]["answer_pages"]:
        inputs["paper"]["answer_pages"] = old["paper"]["answer_pages"]
        inputs["paper"]["conversions"] = old["paper"].get("conversions") or []
    log(run_dir, f"[ingest] 并进已有批次：新增学生 {added or '无'}，更新 {updated or '无'}，"
                 f"保留既有 {keep or '无'}")
    return inputs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch", default="",
                    help="批次名或批次目录，默认取卷面文件名；旧写法 --run 仍可传")
    ap.add_argument("--dpi", type=int, default=150)
    ap.add_argument("--paper-source",
                    help="试卷源：图片、PDF 或 DOCX；不给则从默认数据目录发现唯一候选")
    ap.add_argument("--answers-source", action="append", default=[],
                    help="答案 PDF/DOCX，可重复；不给则用试卷目录下的 PDF")
    ap.add_argument("--scan-source",
                    help="答题卡目录；不给则从默认数据目录发现唯一年份目录")
    ap.add_argument("--paper-pages", default="",
                    help="试卷 PDF 只取这些页，如 1-12；同一个 PDF 兼作答案时必填")
    ap.add_argument("--answer-pages", default="",
                    help="答案 PDF 只取这些页，如 13-24；同一个 PDF 兼作卷面时必填")
    ap.add_argument("--topics", default="",
                    help="考点枚举表 CSV（放哪都行）；登记进批次的 00-topics.json，score/verify_pack 直接取")
    ap.add_argument("--subject", default="", help="学科名，默认取确认清单或工作区登记")
    ap.add_argument("--force", action="store_true",
                    help="跳过执行前确认清单（只给回归测试用，正式交付不得用）")
    ap.add_argument("--no-reuse-paper", action="store_true",
                    help="即使工作区里已有这份卷子的资产，也重新转换卷面与答案")
    args = ap.parse_args()

    manifest = {} if args.force else load_preflight()
    confirmed_name = (manifest.get("batch") or {}).get("name") or ""
    subject = ws.resolve_subject((manifest.get("subject") or args.subject) or "", ws.root())

    # 确认过的输入直接沿用：试卷、答题卡、答案与页段都不必在 ingest 再写一遍
    if manifest:
        if not args.paper_source:
            args.paper_source = (manifest.get("paper") or {}).get("path") or ""
        if not args.scan_source:
            args.scan_source = (manifest.get("scan") or {}).get("path") or ""
        if not args.answers_source:
            apath = (manifest.get("answers") or {}).get("path") or ""
            if apath:
                args.answers_source = [apath]
        if not args.paper_pages:
            args.paper_pages = (manifest.get("paper") or {}).get("pages") or ""
        if not args.answer_pages:
            args.answer_pages = (manifest.get("answers") or {}).get("pages") or ""
        if not args.topics:
            args.topics = (manifest.get("topics") or {}).get("path") or ""

    data_paper = Path(args.paper_source) if args.paper_source else default_paper_source()
    data_scan = Path(args.scan_source) if args.scan_source else default_scan_source()
    if not data_paper.is_absolute():
        data_paper = PROJECT_ROOT / data_paper
    if not data_scan.is_absolute():
        data_scan = PROJECT_ROOT / data_scan
    if not data_paper.exists() or not data_scan.exists():
        raise SystemExit(f"输入目录不完整: {data_paper} / {data_scan}")

    if args.batch:
        batch_name = ws.slug(args.batch, "")
    else:
        batch_name = confirmed_name or ws.default_batch_name(data_paper)
    if manifest:
        check_batch_confirmed(manifest, batch_name)
    run_dir = resolve_batch(args.batch, batch_name)
    run_dir.mkdir(parents=True, exist_ok=True)
    if manifest:
        write_json(run_dir / "00-preflight.json", manifest)

    # 复用卷面资产：同一份卷子的第二个班不再重做试卷结构化与答案转图
    paper_id = ws.slug(ws.paper_id_of_batch(batch_name), "")
    reuse = None
    if paper_id and not args.no_reuse_paper:
        reuse = paper_asset.copy_into_batch(run_dir, paper_id)
        if reuse:
            log(run_dir, f"[ingest] 复用卷面资产：{paper_id}（{reuse['sha256'][:12]}），"
                         f"跳过卷面与答案的重新转换")

    topics_file = (Path(args.topics) if args.topics and Path(args.topics).is_file()
                   else ws.find_topics(subject))
    write_json(run_dir / "00-workspace.json", {
        "workspace": str(ws.root()),
        "subject": subject,
        "bank": str(ws.resolve_bank(None) or ws.bank_dir()),
        "knowledge": str(ws.subject_dir(subject)),
        "topics": str(topics_file or ws.topics_path(subject)),
        "batch": run_dir.name,
        "paper_id": paper_id,
    })
    write_json(run_dir / "00-manifest.json", {
        "version": 1,
        "batch": run_dir.name,
        "paper_id": paper_id,
        "subject": subject,
        "paper": {
            "asset": str(ws.paper_dir(paper_id)) if paper_id else "",
            "sha256": reuse["sha256"] if reuse else "",
            "reused": bool(reuse),
        },
        "bank": {
            "path": str(ws.resolve_bank(None) or ws.bank_dir()),
            "years": ws.bank_years(ws.resolve_bank(None)),
        },
        "topics": {
            "path": str(topics_file) if topics_file else "",
            "sha256": sha256_file(topics_file) if topics_file else "",
        },
        "inputs": {
            "paper_source": str(data_paper),
            "scan_source": str(data_scan),
            "students": sorted(p.name for p in data_scan.iterdir() if p.is_dir()),
        },
        "created_at": now_iso(),
    })

    metrics: dict = {}
    with stage(run_dir, "ingest", metrics):
        paper_pages = parse_pages(args.paper_pages)
        answer_pages_sel = parse_pages(args.answer_pages)
        paper_base = DATA_DIR
        if reuse:
            paper_images = []
        elif data_paper.is_file():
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
        pdfs = [] if reuse else (
            [(Path(p) if Path(p).is_absolute() else PROJECT_ROOT / p) for p in args.answers_source]
            if args.answers_source
            else (sorted(p for p in data_paper.glob("*.pdf") if p.is_file())
                  if data_paper.is_dir() else []))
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

        if reuse:
            # 卷面与答案都来自资产：沿用当时登记的页图，只换学生
            paper_section = dict(reuse.get("paper_inputs") or {})
            paper_section.setdefault("dir", reuse.get("paper_id", ""))
            paper_section.setdefault("pages", [])
            paper_section.setdefault("answer_pages", [])
            paper_section.setdefault("conversions", [])
            paper_section.setdefault("dropped_tail_pages", [])
            inputs = {"paper": paper_section,
                      "students": {name: student_entry(imgs) for name, imgs in scans.items()}}
        else:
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
        inputs = merge_inputs(run_dir, inputs)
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
            "paper_reused": bool(reuse),
        }
        write_json(run_dir / "00-env.json", env)

        # 考点枚举表是用户资产，按学科放在 工作区/学科/<学科>/；登记一份，下游不必再猜路径。
        # 没显式给时按 EXAM_TOPICS > 学科目录 > 旧版目录/项目根 CSV 找。
        tpath = resolve_topics(args.topics or None, run_dir, subject=subject)
        if tpath:
            registered = None
            for base, label in ((ws.root(), "工作区"), (PROJECT_ROOT, "项目根")):
                try:
                    registered = str(Path(tpath).resolve().relative_to(base)).replace("\\", "/")
                    break
                except ValueError:
                    continue
            registered = registered or str(tpath)
            write_json(run_dir / "00-topics.json", {
                "path": registered,
                "sha256": sha256_file(tpath),
                "registered_at": now_iso(),
            })
            log(run_dir, f"[ingest] 考点枚举表登记: {registered}")

        if reuse:
            paper_section = inputs["paper"]
            log(run_dir, f"[ingest] 卷面 {len(paper_section.get('pages') or [])} 页、"
                         f"答案 {len(paper_section.get('answer_pages') or [])} 页沿用卷面资产，"
                         f"本批没有重新转图")
        else:
            log(run_dir, f"[ingest] 卷面 {len(paper_images)} 页, 答案 {len(answer_pages)} 页 "
                         f"(答案 PDF {len(pdfs)} 个, dpi={args.dpi})")
        if (paper_pages or answer_pages_sel) and not reuse:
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
