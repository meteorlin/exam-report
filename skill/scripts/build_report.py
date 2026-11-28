"""把判分、归因、聚类与识别差异装配成 report.xml（按 report schema），再由 render 渲染。

数字全部来自 scores.json；叙述来自 score/analysis 的已校验 XML。
用法：python build_report.py --batch 工作区/批次/<卷面标识>
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parent))
import practice_io  # noqa: E402
from common import SCHEMA_DIR, find_batch_dir, log, read_json, write_json  # noqa: E402
from validate_xml import validate_one  # noqa: E402

STUDENT_DIRS = ["02-scan", "03-score", "04-analysis"]


def blank_list(s: str) -> list[str]:
    return [x.strip() for x in s.replace("、", ";").replace(",", ";").replace("，", ";").split(";") if x.strip()]


def compose_why(cause: str, reason: str) -> str:
    """「为什么错」的取数顺序：`analysis.xml` 的 cause 是正文，`score.xml` 的 reason 只作补充。

    score.xml 的 reason 是判分依据（选择题就是「选C；官方D」），本身不含错因；早先把它排在
    cause 前面，报告里的归因就被压成一句对答案，analysis 写好的解释整段丢掉。
    reason 里只挑给分口径类的信息（半步分、空答、扣分点）追加在后面。
    """
    cause = (cause or "").strip()
    reason = (reason or "").strip()
    if not cause:
        return reason or "见截图"
    if reason and reason not in cause and len(reason) > 6:
        if any(k in reason for k in ("给一半", "给结构分", "给仪器分", "空答", "扣", "未写", "只给")):
            return f"{cause}（判分口径：{reason}）"
    return cause


def load_refine(run_dir: Path, student: str) -> dict[str, dict]:
    out = {}
    for p in sorted((run_dir / "02-scan" / student).glob("refine-p*.xml")):
        root = etree.parse(str(p)).getroot()
        for it in root.findall("items/item"):
            for b in blank_list(it.get("blank") or ""):
                out[b] = {"block": it.get("id"), "crop": it.get("crop"), "type": it.get("type"),
                          "page": p.stem.replace("refine-p", "")}
    return out


def load_pass1(run_dir: Path, student: str) -> dict[str, str]:
    """区段转录：一段一份 transcribe-section-*.xml，按空 id 汇总成逐块文本。"""
    out = {}
    for p in sorted((run_dir / "02-scan" / student).glob("transcribe-section-*.xml")):
        root = etree.parse(str(p)).getroot()
        for it in root.findall("items/item"):
            t = it.findtext("text") or ""
            out[it.get("id")] = t.strip()
    return out


def load_reads(run_dir: Path, student: str) -> dict[str, str]:
    """清单式读数的逐空文本；没有 refine 块时直接取 read-p*.json。"""
    out = {}
    for p in sorted((run_dir / "02-scan" / student).glob("read-p*.json")):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        for it in data.get("items") or []:
            text = str(it.get("text") or "").strip()
            out[str(it.get("id"))] = text if not it.get("empty") else ""
    return out


def load_alerts(run_dir: Path, student: str, blocks: dict[str, dict],
                blank_topic: dict[str, str]) -> list[dict]:
    """给老师看的「请顺手核对」清单。

    只写：哪一空、两次读法差在哪、最后按什么算、建议看一眼什么。不写 resolved/flag 这类
    内部术语，也不暴露块 id；同一空只出一条（verifY 与 OCR 提示合并）。
    """
    raw: dict[str, dict] = {}
    parts: dict[str, str] = {}
    parts_file = run_dir / "02-scan" / student / "parts.json"
    if parts_file.is_file():
        try:
            parts = read_json(parts_file)
        except Exception:  # noqa: BLE001
            parts = {}

    def block_of(bid: str) -> str:
        p = parts.get(bid) or ""
        return Path(p).stem if p else bid

    def take(blank: str, note: str) -> None:
        if not blank or blank in raw:
            return
        raw[blank] = {"topic": blank_topic.get(blank, ""), "blank": blank,
                      "block": block_of(blank), "note": note}

    def brief(s: str, n: int = 160) -> str:
        s = (s or "").strip().replace("\n", " ")
        if len(s) <= n:
            return s
        cut = s[:n]
        # 别把公式截在半截：H_ / ^{ 这种残尾在页面上就是坏字符
        for bad in ("^{", "_{", "_"):
            k = cut.rfind(bad)
            if k > n - 12:
                cut = cut[:k]
        return cut.rstrip("_^{ ") + "…"

    for p in sorted((run_dir / "02-scan" / student / "verify").glob("*.xml")):
        root = etree.parse(str(p)).getroot()
        for it in root.findall("items/item"):
            if it.get("consistent") != "false":
                continue
            bid = (it.get("id") or "").strip()
            if bid not in blank_topic:
                continue
            texts = it.findall("text")
            a = (texts[0].text or "").strip() if len(texts) > 0 else ""
            b = (texts[1].text or "").strip() if len(texts) > 1 else ""
            reason = (it.findtext("reason") or "").strip()
            adopted = ""
            if "已裁决采用「" in reason:
                adopted = reason.split("已裁决采用「", 1)[1].split("」", 1)[0]
            if a and b and a != b:
                # 两次读法真的不一样：把两个读法都摆出来，老师一眼能判断该保留哪个
                note = (f"这一空两次读法不同（模型「{brief(a, 24)}」／软件「{brief(b, 24)}」），"
                        f"已按放大图裁决，按「{brief(adopted or a, 60)}」计分。请对着截图看一眼。")
            elif adopted:
                note = (f"这一空已按放大图裁决，按「{brief(adopted, 60)}」计分。"
                        f"请对着截图看一眼是不是这个答案。")
            else:
                note = "这一空两次读数对不上、也没有裁决记录，已按放大图核对计分。请对照截图确认。"
            take(bid, note)

    for p in sorted((run_dir / "02-scan" / student).glob("transcribe-section-*.xml")):
        root = etree.parse(str(p)).getroot()
        for it in root.findall("items/item"):
            bids = [b for b in blank_list(it.get("blank") or "") if b in blank_topic]
            for f in it.findall("flag"):
                txt = (f.text or "").strip()
                if "OCR" in txt:
                    note = f"这一空软件读法与人工读数不一致（{brief(txt, 30)}），已按图核对计分。请顺手看一眼截图。"
                else:
                    note = "这一空两遍读法有出入，已按图核对计分。请顺手看一眼截图。"
                for bid in bids or [it.get("id")]:
                    take(bid, note)

    order = {b: i for i, b in enumerate(blank_topic)}
    return sorted(raw.values(), key=lambda a: order.get(a["blank"], 999))


def extract_answer(block_text: str, blank: str, block_blanks: list[str],
                   option_keys: list[str] | None = None) -> str:
    """从块文本里取出该空的作答。单空块直接取全文；多空块按小问标号或行序对齐。

    option_keys 是这道题在 paper.xml 里的选项键（<option key="…">），由数据传入；
    传了就用它判断这一格写的是不是某个选项，不假定选项字母的范围与个数。
    """
    import re
    text = block_text.strip()
    if not text:
        return "（空答）"
    lines = [x.strip() for x in text.splitlines() if x.strip()]

    if blank.isdigit():
        keys = [k for k in (option_keys or []) if k]
        pat = "|".join(re.escape(k) for k in keys) if keys else "[A-Z]"
        m = re.search(rf"(?<!\d){re.escape(blank)}\s*({pat})", text)
        if m:
            return m.group(1)
        # 横带转录通常只写选项本身、不带题号；整格就是一项时直接认。
        # 只回选项本身，不拼题号——卡片标题已经有题号，拼上去会读成「4B」。
        if keys and text in keys:
            return text
        if not keys and re.fullmatch(r"[A-Z]", text):
            return text
        return "（空答）"

    if len(block_blanks) <= 1:
        return "（空答）" if ("（空白）" in text and len(text) < 20) else " / ".join(lines)[:120]

    m = re.search(r"[（(](\d+)[）)]\s*([①-⑩])?", blank)
    label = m.group(2) if (m and m.group(2)) else None
    body = None
    if label:
        for line in lines:
            if line.startswith(label) or line.startswith(f"({label})") or line.startswith(f"（{label}）"):
                body = line
                break
    if body is None and m:
        num = m.group(1)
        for line in lines:
            if line.startswith(f"（{num}）") or line.startswith(f"({num})"):
                body = line
                break
    if body is not None:
        if "（空白）" in body:
            return "（空答）"
        cut = len(label) if label and body.startswith(label) else 0
        tail = body[cut:].strip()
        if blank.endswith("-2") and not any(s in tail for s in ("=", "→", "⇌")):
            return "（空答）"
        parts = [p for p in re.split(r"\s+", tail) if p]
        if len(parts) >= 2 and not any(s in tail for s in ("=", "→", "⇌")):
            if blank.endswith("-1"):
                return parts[0][:120]
            if blank.endswith("-2"):
                return parts[-1][:120]
        return body[:120]

    segs = [s for s in re.split(r"\n|\s{2,}", text) if s.strip()]
    if len(segs) >= len(block_blanks):
        idx = block_blanks.index(blank)
        return segs[idx][:120]
    return "（空答）"


def load_parts(run_dir: Path, student: str) -> dict[str, str]:
    """逐空小图映射：refine 里的 part 经 crop.py parts 生成，报告逐空取证用。"""
    path = run_dir / "02-scan" / student / "parts.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def load_score_reasons(run_dir: Path, student: str) -> dict[str, str]:
    root = etree.parse(str(run_dir / "03-score" / student / "score.xml")).getroot()
    out: dict[str, list[str]] = {}
    for it in root.findall("items/item"):
        r = (it.findtext("reason") or it.get("basis") or "").strip()
        if r:
            out.setdefault(it.get("blank"), []).append(r)
    return {b: "；".join(dict.fromkeys(rs)) for b, rs in out.items()}


def load_practice_override(run_dir: Path, student: str) -> dict[str, dict]:
    """04-analysis/<学生>/practice.json 存在时按空覆盖 analysis.xml 里的变式。

    重配题只写这一份文件，不重写 analysis.xml，cause 与判分都不会被顺手改掉。
    """
    return practice_io.load_override(run_dir, student)


def load_analysis(run_dir: Path, student: str) -> tuple[dict[str, dict], list[dict]]:
    path = run_dir / "04-analysis" / student / "analysis.xml"
    root = etree.parse(str(path)).getroot()
    by_blank: dict[str, dict] = {}
    clusters = []
    override = load_practice_override(run_dir, student)
    for it in root.findall("items/item"):
        p = it.find("practice")
        data = {
            "cause": it.get("cause"), "variant": it.get("variant"), "gap": it.get("gap"),
            "stem": p.findtext("stem") if p is not None else "",
            "answer": p.findtext("answer") if p is not None else "",
            "solution": p.findtext("solution") if p is not None else "",
            "figure": p.findtext("figure") if p is not None else "",
            "evidence": it.get("evidence"),
        }
        for b in blank_list(it.get("blank")):
            by_blank[b] = practice_io.merge(data, override.get(b))
    for c in root.findall("items/cluster"):
        clusters.append({
            "id": c.get("id"), "name": c.get("name"), "topics": c.get("topics"),
            "blanks": blank_list(c.get("blanks")), "lost": float(c.get("lost")),
            "advice": c.get("advice"),
        })
    return by_blank, clusters


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch")
    ap.add_argument("--teacher")
    ap.add_argument("--paper-name", default="", help="报告标题里的试卷名；默认取 paper.xml 的 meta@paper")
    args = ap.parse_args()
    run_dir = find_batch_dir(args.batch)
    scores = read_json(run_dir / "03-score" / "scores.json")
    full = scores["paper"]["full"]

    paper_root = etree.parse(str(run_dir / "01-paper" / "paper.xml")).getroot()
    blank_answer: dict[str, str] = {}
    blank_topic: dict[str, str] = {}
    blank_options: dict[str, list[str]] = {}
    blank_kind: dict[str, str] = {}
    for q in paper_root.findall("items/question"):
        keys = [o.get("key") for o in q.findall("option") if o.get("key")]
        for bl in q.findall("blank"):
            bid = bl.get("id")
            blank_answer[bid] = bl.findtext("answer") or ""
            blank_topic[bid] = bl.get("topic") or ""
            blank_options[bid] = keys
            blank_kind[bid] = bl.get("kind") or (
                "choice" if q.get("type") == "choice" else "subjective")

    import time as _time
    generated = _time.strftime("%Y-%m-%d %H:%M")
    paper_name = (args.paper_name or (paper_root.find("meta").get("paper") or "") or "试卷").strip()

    root = etree.Element("result", schema="report", version="1")
    meta = etree.SubElement(root, "meta", paper=paper_name,
                            generated=generated,
                            full=f"{full:g}", students=str(len(scores["students"])),
                            recognition="OCR 与 paper.xml 生成题块和空号清单，主链路按清单逐块读文本，两遍独立比对，清单覆盖对账，OCR 候选只做交叉提示")
    items = etree.SubElement(root, "items")

    for sid, s in scores["students"].items():
        blocks = load_refine(run_dir, sid)
        texts = load_pass1(run_dir, sid)
        direct = load_reads(run_dir, sid)
        parts = load_parts(run_dir, sid)
        reasons = load_score_reasons(run_dir, sid)
        by_blank, clusters = load_analysis(run_dir, sid)
        st = etree.SubElement(items, "student", id=sid, total=f"{s['total']:g}", lost=f"{s['lost']:g}")
        for a in load_alerts(run_dir, sid, blocks, blank_topic):
            etree.SubElement(st, "alert", topic=a["topic"] or "", blank=a["blank"] or "",
                             block=a["block"] or "", note=a["note"] or "")
        for c in clusters:
            etree.SubElement(st, "cluster", id=c["id"], name=c["name"], topics=c["topics"],
                             blanks=";".join(c["blanks"]), lost=f"{c['lost']:g}", advice=c["advice"])
        for bid in s["wrong"]:
            b = s["blanks"][bid]
            info = blocks.get(bid, {})
            blk = info.get("block", "")
            block_blanks = [b for b, i in blocks.items() if i["block"] == blk]
            txt = extract_answer(texts.get(blk, ""), bid, block_blanks,
                                 blank_options.get(bid))
            if not txt or txt == "（空答）":
                txt = direct.get(bid, "") or txt
            # 作图空没有文本形态，但学生确实作答了：不能写「（空答）」
            if not txt or txt == "（空答）":
                if blank_kind.get(bid) in ("drawing", "draw"):
                    txt = "（作图空，见下方答题卡截图）"
            a = by_blank.get(bid, {})
            why = compose_why(a.get("cause"), reasons.get(bid))
            ev = parts.get(bid) or (info.get("crop", "") if len(block_blanks) == 1 else "")
            wa = etree.SubElement(st, "wrong", topic=b["topic"], blank=bid,
                                  got=f"{b['got']:g}", max=f"{b['max']:g}",
                                  student_answer=txt, answer=blank_answer.get(bid, ""),
                                  why=why, evidence=ev,
                                  variant=a.get("variant") or "none", gap=a.get("gap") or "")
            if a and any(a.get(k) for k in ("stem", "answer", "solution", "figure")):
                pr = etree.SubElement(wa, "practice")
                etree.SubElement(pr, "stem").text = a.get("stem") or ""
                etree.SubElement(pr, "answer").text = a.get("answer") or ""
                etree.SubElement(pr, "solution").text = a.get("solution") or ""
                if a.get("figure"):
                    etree.SubElement(pr, "figure").text = a["figure"]

    # summary
    cls = scores["class"]
    summ = etree.SubElement(items, "summary", students=str(cls["n"]),
                            avg=f"{cls['avg']:g}", max=f"{cls['max']:g}", min=f"{cls['min']:g}")
    merged: dict[str, dict] = {}
    for sid in scores["students"]:
        _, clusters = load_analysis(run_dir, sid)
        for c in clusters:
            m = merged.setdefault(c["name"], {"blanks": [], "lost": 0.0, "advice": c["advice"]})
            m["blanks"] += c["blanks"]
            m["lost"] += c["lost"]
    for name, m in sorted(merged.items(), key=lambda kv: -kv[1]["lost"]):
        etree.SubElement(summ, "cluster", name=name, blanks=";".join(m["blanks"]),
                         lost=f"{m['lost']:g}", advice=m["advice"])
    teacher = ""
    tp = Path(args.teacher) if args.teacher else (run_dir / "05-report" / "teacher.txt")
    if tp.exists():
        teacher = tp.read_text(encoding="utf-8").strip()
        etree.SubElement(summ, "teacher").text = teacher

    notes = etree.SubElement(root, "notes")
    etree.SubElement(notes, "note").text = "报告数字由 03-score/scores.json 现算，聚类与叙述来自 04-analysis 的已校验 XML。"

    out = run_dir / "05-report" / "report.xml"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(etree.tostring(root, pretty_print=True, encoding="UTF-8", xml_declaration=True))
    errs = validate_one(out, SCHEMA_DIR)
    if errs:
        print("\n".join(errs), file=sys.stderr)
        return 2
    log(run_dir, f"[report] report.xml 装配完成，学生 {len(scores['students'])}")
    print(f"report.xml: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
