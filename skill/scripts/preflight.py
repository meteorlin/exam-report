"""执行前确认：第一次跑一批活之前，先把该定的都定下来，再动手。

只做三件事：

1. 体检：版面引擎与 OCR 是否就绪，工作区能否写。
2. 定位：工作区、学科、题库、试卷、答案、学生答题卡、考点表各自的真实路径；
   能在数据目录里发现唯一候选就用它，多个候选就列出来要求显式指定。
3. 落清单：写成 `工作区/00-preflight.json`，状态 `pending`，退出码 3。
   用户逐项确认后带 `--confirm` 再跑一次，状态改 `confirmed`，清单同时复制进批次目录，
   `ingest.py` 见到 confirmed 才开工。

用法：

```bash
# 第一遍：只体检与定位，输出待确认清单，退出码 3
python skill/scripts/preflight.py --paper <试卷> --answers <答案> --scan <答题卡目录>

# 用户确认后：同一条命令加 --confirm，退出码 0
python skill/scripts/preflight.py --paper <试卷> --answers <答案> --scan <答题卡目录> --confirm
```
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import layout_paths as lp  # noqa: E402  只依赖标准库
import workspace as ws  # noqa: E402

IMG_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
DOC_EXT = {".docx", ".doc", ".pdf"}
ANSWER_HINT = ("答案", "answer", "解析")
PAPER_DIR_HINT = ("真题", "试题", "试卷", "paper", "exam")
SCAN_HINT = ("答题", "scan", "sheet")


def _images(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in IMG_EXT)


def _kind(p: Path | None) -> str:
    if p is None:
        return ""
    s = p.suffix.lower()
    if s in (".docx", ".doc"):
        return "DOCX"
    if s == ".pdf":
        return "PDF"
    return "图片目录" if p.is_dir() else "文件"


def discover(data_dir: Path) -> dict:
    """在数据目录里找候选：试卷文档、答案文档、图片卷目录、答题卡目录。"""
    out = {"documents": [], "answers": [], "image_papers": [], "scans": []}
    if not data_dir.is_dir():
        return out
    for p in sorted(data_dir.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in DOC_EXT:
            continue
        name = p.name.lower()
        if "答题" in name:
            continue
        (out["answers"] if any(k in name for k in ANSWER_HINT) else out["documents"]).append(p)
    for d in sorted(p for p in data_dir.rglob("*") if p.is_dir()):
        rel = [part.lower() for part in d.relative_to(data_dir).parts]
        if any(any(h in part for h in SCAN_HINT) for part in rel):
            continue
        if not any(any(h in part for h in PAPER_DIR_HINT) for part in rel):
            continue
        if not _images(d):
            continue
        if any(s.is_dir() and _images(s) for s in d.iterdir()):
            continue  # 里面是每生一目录的结构，属于答题卡
        out["image_papers"].append(d)
    for d in sorted(p for p in data_dir.rglob("*") if p.is_dir()):
        subs = [s for s in d.iterdir() if s.is_dir() and not s.name.startswith((".", "_"))]
        if subs and any(_images(s) for s in subs):
            out["scans"].append(d)
    out["scans"] = [d for d in out["scans"]
                    if not any(o != d and d in o.parents for o in out["scans"])]
    return out


def pick(explicit: str, cands: list[Path]) -> tuple[Path | None, list[Path]]:
    """显式优先；否则唯一候选；多个候选返回候选表，由用户点名。"""
    if explicit:
        p = Path(explicit)
        return (p if p.is_absolute() else (Path.cwd() / p).resolve()), []
    return (cands[0], []) if len(cands) == 1 else (None, list(cands))


def engine_status() -> dict:
    st = lp.status()
    out = {
        "layout": {"ready": bool(st.get("ready")), "home": str(st.get("home")),
                   "reasons": list(st.get("reasons") or [])},
        "ocr": {"ready": False, "reasons": []},
    }
    if not out["layout"]["ready"]:
        out["ocr"]["reasons"] = ["版面引擎未就绪，OCR 无法运行"]
        return out
    try:
        import ocr_setup
        ok_w, miss_w = ocr_setup.weights_ok(lp.home())
        py = lp.venv_python()
        ok_d, miss_d = ocr_setup.deps_ok(py) if py.is_file() else (False, ["venv"])
        out["ocr"] = {"ready": bool(ok_w and ok_d), "reasons": list(miss_w) + list(miss_d)}
    except Exception as exc:  # noqa: BLE001
        out["ocr"] = {"ready": False, "reasons": [f"检查失败：{exc}"]}
    return out


def write_probe(base: Path) -> tuple[bool, str]:
    """工作区能不能写：真的写一个文件再删掉，不靠只读属性猜。"""
    try:
        base.mkdir(parents=True, exist_ok=True)
        probe = base / ".write-probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True, ""
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


def scan_students(scan: Path | None) -> list[dict]:
    if not scan or not scan.is_dir():
        return []
    dirs = [d for d in sorted(scan.iterdir()) if d.is_dir()]
    if not dirs and _images(scan):
        dirs = [scan]  # 直接把学生的图片目录指进来
    out = []
    for d in dirs:
        imgs = _images(d)
        if not imgs:
            continue
        pages = [p for p in imgs if p.stem.isdigit()]
        out.append({"name": d.name, "dir": str(d), "pages": len(pages),
                    "extras": len(imgs) - len(pages)})
    return out


def build(args) -> dict:
    base = Path(args.workspace).resolve() if args.workspace else ws.root()
    data_dir = (Path(os.environ["EXAM_DATA_DIR"]).resolve() if os.environ.get("EXAM_DATA_DIR")
                else ws.PROJECT_ROOT / "data")
    found = discover(data_dir)
    subject = ws.resolve_subject(args.subject, base)
    subject_root = ws.subject_dir(subject, base)

    paper, paper_many = pick(args.paper, found["documents"] + found["image_papers"])
    # 答案取唯一候选也照常列出；卷面没定时它只是候选，等卷面定了再核对是不是同一份
    answers, answer_many = pick(args.answers, found["answers"])
    if answers is not None and paper is not None and answers.resolve() == paper.resolve():
        # 同一个文件既装卷面又装答案：登记时必须给页段
        answer_many = [answers]
        answers = None
    scan, scan_many = pick(args.scan, found["scans"])

    bank = ws.resolve_bank(args.bank, base)
    try:
        from common import resolve_topics
        topics = resolve_topics(args.topics or None, None, subject=subject)
    except Exception:  # noqa: BLE001
        topics = Path(args.topics).resolve() if args.topics else None
    topics_default = ws.topics_path(subject, base)
    legacy_topics = ws.legacy_topics_path(base)

    batch_name = ws.slug(args.batch, "") or (ws.default_batch_name(paper) if paper else "")
    batch_path = ws.batch_dir(batch_name, base) if batch_name else None
    paper_id = ws.paper_id_of_batch(batch_name) if batch_name else ""
    asset = ws.paper_dir(paper_id, base) if paper_id else None
    asset_ready = bool(asset and (asset / "paper.xml").is_file())

    engine = engine_status()
    write_ok, write_why = write_probe(base)
    students = scan_students(scan)
    ready = engine["layout"]["ready"] and engine["ocr"]["ready"]

    checks = []

    def chk(key, label, ok, detail, ask=""):
        checks.append({"key": key, "label": label, "ok": bool(ok), "detail": detail, "ask": ask})

    why = []
    if not engine["layout"]["ready"]:
        why.append("版面引擎：" + "、".join(engine["layout"]["reasons"]))
    if not engine["ocr"]["ready"]:
        why.append("OCR：" + "、".join(engine["ocr"]["reasons"]))
    chk("engine", "版面引擎与 OCR", ready, "都就绪" if ready else "；".join(why),
        "" if ready else "先部署，或确认本次只做纯文本建库")
    chk("workspace", "工作区位置", write_ok,
        str(base) if write_ok else f"{base}（不可写：{write_why}）", "" if write_ok else "换一个可写目录")
    chk("paper", "试卷与答案", bool(paper),
        f"{paper}（{_kind(paper)}）" if paper else
        ("多个候选：" + "、".join(p.name for p in paper_many[:6]) if paper_many else "未定位到"),
        "" if paper else "指出实际文件")
    chk("scan", "学生答题卡目录", bool(scan) and bool(students),
        f"{scan}（{len(students)} 名学生：" + "、".join(
            f"{s['name']} {s['pages']} 页" for s in students) + "）"
        if scan else ("多个候选：" + "、".join(str(p) for p in scan_many[:4]) if scan_many
                      else "未定位到"),
        "" if scan else "指出实际目录")
    if bank and ws.bank_years(bank):
        bank_detail = f"{bank}（已有 {ws.bank_years(bank)}）"
        bank_mode = "built"
    elif bank:
        bank_detail = f"{bank}（尚未建库）"
        bank_mode = "empty"
    else:
        bank_detail = "无"
        bank_mode = "empty"
    if args.no_bank and bank_mode != "built":
        bank_mode = "self-made"
        bank_detail += "（用户已确认本次不建库，配题全部自编）"
    chk("bank", "题库位置", bank_mode != "empty", bank_detail,
        "" if bank_mode != "empty" else
        "给出题库目录并按 01b 建库；本次确实不建库，就加 --no-bank 把这句确认记进清单")
    chk("batch", "批次目录", bool(batch_name),
        (f"{batch_path}（已存在，会并进已有学生）" if batch_path and batch_path.is_dir()
         else f"{batch_path}（将新建）") if batch_name else "未定",
        ("这个批次已有学生：同一个班补交就直接并进去，另一个班请把批次名写成 "
         "<卷面标识>__<班级>" if batch_path and batch_path.is_dir()
         else "默认取卷面文件名；换一个班用 --batch <卷面标识>__<班级>"))
    chk("paper_asset", "卷面资产", True,
        (f"{asset}（已有，本班直接复用，不再重做试卷结构化）" if asset_ready
         else f"{asset or '—'}（还没有，本班做完 01 后发布）"),
        "" if asset_ready else "同一份卷子的第二个班建成 <卷面标识>__<班级> 即可复用")

    notes = []
    # 同一份卷子已经有资产时，提醒用 `<资产名>__<班级>` 建批次，直接复用
    if paper is not None and not asset_ready:
        for ap in ws.list_papers(base):
            meta_file = ap / "asset.json"
            if not meta_file.is_file():
                continue
            try:
                src = str((json.loads(meta_file.read_text(encoding="utf-8")) or {}).get("source") or "")
            except Exception:  # noqa: BLE001
                continue
            if src and Path(src).resolve() == Path(paper).resolve():
                notes.append(f"同一份卷子已有卷面资产「{ap.name}」：批次名写成 "
                             f"{ap.name}__<班级> 就能直接复用，不再重做试卷结构化。")
                break
    if (answers is not None and not args.answer_pages
            and any(k in answers.name for k in ("含答案", "卷尾", "答案卷"))):
        notes.append("答案文件里可能同时含卷面页：登记时用 --paper-pages / --answer-pages 分开页段，"
                     "或先把这份 PDF 拆成两份。")
    if paper is not None and paper.is_dir():
        notes.append("试卷是图片目录：同一份卷子只选一种源，不用再传 PDF/DOCX。")
    if legacy_topics.is_file() and not topics_default.is_file():
        if subject == ws.DEFAULT_SUBJECT:
            notes.append(f"发现旧版 工作区/知识点/考点枚举表.csv：学科还没定，确认时迁到 "
                         f"工作区/学科/{subject}/。建议先用 --subject <学科>（如 化学）再确认。")
        else:
            notes.append(f"发现旧版 工作区/知识点/考点枚举表.csv：确认时迁到 {topics_default}。")
    elif not topics and not topics_default.is_file() and subject == ws.DEFAULT_SUBJECT:
        notes.append("学科还没定：考点表会放在 工作区/学科/未分学科/；"
                     "用 --subject <学科>（如 化学）可归到对应学科目录。")

    return {
        "version": 1,
        "status": "confirmed" if args.confirm else "pending",
        "generated_at": ws.now_iso(),
        "confirmed_at": ws.now_iso() if args.confirm else None,
        "workspace": {"path": str(base), "write_ok": write_ok,
                      "created": not (base / ws.META_NAME).is_file()},
        "engine": engine,
        "engine_ready": ready,
        "paper": {"path": str(paper) if paper else "", "kind": _kind(paper),
                  "pages": args.paper_pages or "",
                  "candidates": [str(p) for p in paper_many]},
        "answers": {"path": str(answers) if answers else "",
                    "pages": args.answer_pages or "",
                    "candidates": [str(p) for p in answer_many]},
        "scan": {"path": str(scan) if scan else "", "students": students,
                 "candidates": [str(p) for p in scan_many]},
        "bank": {"path": str(bank) if bank else "", "years": ws.bank_years(bank),
                 "mode": bank_mode},
        "subject": subject,
        "topics": {"path": str(topics) if topics else "",
                   "default": str(topics_default),
                   "legacy": str(legacy_topics) if legacy_topics.is_file() else "",
                   "migrate_to": (str(topics_default)
                                  if legacy_topics.is_file() and not topics_default.is_file()
                                  else "")},
        "knowledge": {"path": str(subject_root),
                      "exists": (subject_root / "knowledge.json").is_file()},
        "batch": {"name": batch_name, "path": str(batch_path) if batch_path else "",
                  "exists": bool(batch_path and batch_path.is_dir())},
        "checks": checks,
        "notes": notes,
    }


def _dwidth(s: str) -> int:
    """终端显示宽度：CJK 与全角算 2 列，用来对齐中文标签。"""
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in s)


def print_report(m: dict) -> None:
    def line(label: str, value: str) -> None:
        print(f"{label}{' ' * max(2, 12 - _dwidth(label))}{value}")

    def cand(paths: list[str]) -> str:
        return "多个候选：" + "、".join(Path(p).name for p in paths[:6])

    print("exam-report · 执行前确认")
    print("─" * 78)
    line("工作区", m["workspace"]["path"] if m["workspace"]["write_ok"]
         else m["workspace"]["path"] + "（不可写）")
    eng = m["engine"]
    line("版面引擎", ("就绪  " + eng["layout"]["home"]) if eng["layout"]["ready"]
         else "未就绪  " + "；".join(eng["layout"]["reasons"]))
    line("OCR", "就绪" if eng["ocr"]["ready"] else "未就绪  " + "；".join(eng["ocr"]["reasons"]))
    line("试卷", f"{m['paper']['path']}（{m['paper']['kind']}"
                + (f"，取第 {m['paper']['pages']} 页" if m["paper"].get("pages") else "") + "）"
         if m["paper"]["path"] else (cand(m["paper"]["candidates"]) if m["paper"]["candidates"] else "未定位到"))
    line("答案", (m["answers"]["path"] + (f"（取第 {m['answers']['pages']} 页）" if m["answers"].get("pages") else ""))
         if m["answers"]["path"] else (cand(m["answers"]["candidates"]) if m["answers"]["candidates"]
               else "未提供（按试卷自带答案处理）"))
    scan = m["scan"]
    line("答题卡", f"{scan['path']}（{len(scan['students'])} 名学生："
                   + "、".join(f"{s['name']} {s['pages']} 页" for s in scan["students"]) + "）"
         if scan["path"] else (cand(scan["candidates"]) if scan["candidates"] else "未定位到"))
    bank_mode = m["bank"].get("mode") or ""
    line("题库", f"{m['bank']['path']}（已有 {m['bank']['years']}）" if m["bank"]["path"] and m["bank"]["years"]
         else (f"{m['bank']['path']}（尚未建库）" if m["bank"]["path"] else "无")
         + ("　→ 本次配题全部自编（已由用户确认）" if bank_mode == "self-made" else ""))
    line("学科", m["subject"])
    line("考点表", m["topics"]["path"] or
         (m["topics"].get("default", "") + "（首次执行后生成）"))
    line("学科目录", m["knowledge"]["path"] + ("" if m["knowledge"]["exists"] else "（首次执行后生成）"))
    line("批次", (m["batch"]["path"] + ("（已存在，会并进已有学生）" if m["batch"]["exists"] else "（将新建）"))
         if m["batch"]["path"] else "未定")
    print("─" * 78)
    print("需要你确认：")
    for i, c in enumerate(m["checks"], 1):
        print(f"{i}. {c['label']}：{'就绪' if c['ok'] else '待定'} —— {c['detail']}")
        if c["ask"]:
            print(f"   {'→' if not c['ok'] else '建议'} {c['ask']}")
    if m.get("notes"):
        print("注意：")
        for n in m["notes"]:
            print(f"   · {n}")
    print("─" * 78)
    if m["status"] == "confirmed":
        print("已确认，清单写在 " + str(Path(m["workspace"]["path"]) / ws.PREFLIGHT_NAME))
    else:
        print("确认无误后执行（同一条命令加 --confirm）：")
        print("  " + confirm_command(m))
        print("有一项要改，就换掉对应参数再说一次。")


def confirm_command(m: dict) -> str:
    parts = ["python skill/scripts/preflight.py"]
    if m["paper"]["path"]:
        parts.append(f'--paper "{m["paper"]["path"]}"')
    if m["answers"]["path"]:
        parts.append(f'--answers "{m["answers"]["path"]}"')
    if m["paper"].get("pages"):
        parts.append(f'--paper-pages {m["paper"]["pages"]}')
    if m["answers"].get("pages"):
        parts.append(f'--answer-pages {m["answers"]["pages"]}')
    if m["scan"]["path"]:
        parts.append(f'--scan "{m["scan"]["path"]}"')
    if m["bank"]["path"]:
        parts.append(f'--bank "{m["bank"]["path"]}"')
    if (m["bank"].get("mode") or "") == "self-made":
        parts.append("--no-bank")
    if m["topics"]["path"]:
        parts.append(f'--topics "{m["topics"]["path"]}"')
    if m.get("subject") and m["subject"] != ws.DEFAULT_SUBJECT:
        parts.append(f'--subject "{m["subject"]}"')
    if m["batch"]["name"]:
        parts.append(f'--batch "{m["batch"]["name"]}"')
    parts.append("--confirm")
    return " ".join(parts)


def main() -> int:
    ap = argparse.ArgumentParser(description="执行前确认：体检、定位、落确认清单")
    ap.add_argument("--paper", default="", help="试卷源：图片目录、PDF 或 DOCX")
    ap.add_argument("--answers", default="", help="答案文件（PDF/DOCX）")
    ap.add_argument("--paper-pages", default="",
                    help="试卷 PDF 只取这些页（同一个 PDF 兼作答案时必填，如 1-12）")
    ap.add_argument("--answer-pages", default="",
                    help="答案 PDF 只取这些页（同一个 PDF 兼作卷面时必填，如 13-24）")
    ap.add_argument("--scan", default="", help="学生答题卡目录（每生一个子目录）")
    ap.add_argument("--bank", default="", help="题库目录，默认 工作区/题库")
    ap.add_argument("--no-bank", action="store_true",
                    help="本次不建题库、配题全部自编：需要用户明确同意，同意后写进清单的 bank.mode")
    ap.add_argument("--topics", default="", help="考点枚举表 CSV，默认 工作区/学科/<学科>/考点枚举表.csv")
    ap.add_argument("--subject", default="", help="学科名（如 化学），默认取工作区登记或 EXAM_SUBJECT")
    ap.add_argument("--batch", default="", help="批次名，默认取卷面文件名")
    ap.add_argument("--workspace", default="", help="工作区目录，默认 <项目根>/工作区")
    ap.add_argument("--confirm", action="store_true", help="用户已逐项确认，落 confirmed 清单")
    ap.add_argument("--allow-not-ready", action="store_true",
                    help="版面引擎或 OCR 未就绪也允许确认（只做纯文本建库时用）")
    ap.add_argument("--json", action="store_true", help="输出清单 JSON")
    args = ap.parse_args()

    m = build(args)

    if args.confirm and not m["workspace"]["write_ok"]:
        print_report(m)
        print("\n[未确认] 工作区不可写，换一个位置再来。")
        return 3
    if args.confirm and not m["engine_ready"] and not args.allow_not_ready:
        print_report(m)
        print("\n[未确认] 版面引擎或 OCR 未就绪：先部署；本次若只做纯文本建库，加 --allow-not-ready。")
        return 3
    if args.confirm and m["bank"]["mode"] == "empty":
        m["status"] = "pending"          # 被拦住就别在结尾写「已确认」
        print_report(m)
        print("\n[未确认] 题库还没有内容。两条路二选一：")
        print("  · 建库：把历年真题放进题库目录，按 workflow/01b-bank.md 建好再来")
        print("  · 不建库：确认本次配题全部自编后，同一条命令加 --no-bank")
        print("  这一步不能靠「确认开工」带过：没有题库，报告里的同类题训练就只能自编。")
        return 3

    base = Path(m["workspace"]["path"])
    base.mkdir(parents=True, exist_ok=True)
    if args.confirm:
        ws.ensure_layout(base, m["subject"])
        # 旧版 知识点/ 里的表在确认时迁进学科目录，清单要记迁移后的真实路径；
        # 用户显式给了表就保留显式路径，不拿学科默认表覆盖它。
        explicit_topics = (Path(args.topics).resolve()
                           if args.topics and Path(args.topics).is_file() else None)
        final_topics = explicit_topics or ws.find_topics(m["subject"], base)
        if final_topics:
            m["topics"]["path"] = str(final_topics)
        subject_root = ws.subject_dir(m["subject"], base)
        m["knowledge"]["path"] = str(subject_root)
        m["knowledge"]["exists"] = (subject_root / "knowledge.json").is_file()
        meta = ws.read_meta(base)
        meta["subject"] = m["subject"]
        meta["topics"] = m["topics"]["path"]
        meta["layout_home"] = m["engine"]["layout"]["home"]
        meta["batch"] = m["batch"]["name"]
        meta["confirmed_at"] = m["confirmed_at"]
        ws.write_meta(meta, base)
        if m["batch"]["path"]:
            bdir = Path(m["batch"]["path"])
            bdir.mkdir(parents=True, exist_ok=True)
            (bdir / "00-preflight.json").write_text(
                json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
    (base / ws.PREFLIGHT_NAME).write_text(json.dumps(m, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
    if args.json:
        print(json.dumps(m, ensure_ascii=False, indent=2))
    else:
        print_report(m)
    return 0 if m["status"] == "confirmed" else 3


if __name__ == "__main__":
    raise SystemExit(main())
