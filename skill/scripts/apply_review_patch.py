"""把老师导出的 .reviewpatch 落到批次目录：改转录、改得分、改错因，然后重算重渲染。

用法：
  python apply_review_patch.py --batch 工作区/批次/<卷面标识> --patch x.reviewpatch --check
  python apply_review_patch.py --batch 工作区/批次/<卷面标识> --patch x.reviewpatch --write

字段：
- `text`  写进 `02-scan/<学生>/read-p*.json` 的 item.text，同时同步 empty
- `got`   写进 `03-score/<学生>/score.xml` 的 got，然后跑 score.py 重算并收拢聚类
- `cause` 写进 `04-analysis/<学生>/analysis.xml` 的 cause，并同步 score.xml 的 reason

任一步失败整份回滚 `02-scan`、`03-score`、`04-analysis`、`05-report`。
退出码：0 通过；2 结构不合法、指纹过期、session 重复、有冲突或闸门不过。
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from lxml import etree  # noqa: E402

import review_store as rs  # noqa: E402
from common import find_batch_dir, now_iso, stamp, write_json  # noqa: E402

SCRIPTS = Path(__file__).resolve().parent


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json_like(path: Path, obj) -> None:
    raw = path.read_bytes()
    out = json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")
    out += raw[len(raw.rstrip()):]
    path.write_bytes(out)


def save_xml(root, path: Path, raw: bytes) -> None:
    out = etree.tostring(root, xml_declaration=True, encoding="UTF-8", pretty_print=False)
    if b"\r\n" in raw:
        out = out.replace(b"\n", b"\r\n")
    out += raw[len(raw.rstrip()):]
    path.write_bytes(out)


def blanks_of(text: str) -> list[str]:
    raw = (text or "").replace("、", ";").replace(",", ";").replace("，", ";")
    return [x.strip() for x in raw.split(";") if x.strip()]


def find_read(run_dir: Path, student: str, blank: str) -> tuple[Path, dict, dict] | None:
    for p in sorted((run_dir / "02-scan" / student).glob("read-p*.json")):
        try:
            data = read_json(p)
        except Exception:  # noqa: BLE001
            continue
        for it in data.get("items") or []:
            if str(it.get("id")) == blank:
                return p, data, it
    return None


def read_current(run_dir: Path, edit: dict) -> str:
    stu, blank, field = edit["student"], edit["blank"], edit["field"]
    if field in ("text", "note"):
        hit = find_read(run_dir, stu, blank)
        if not hit:
            raise ValueError(f"{stu} 的读数里没有空 {blank}")
        return str(hit[2].get(field) or "")
    if field == "answer":
        p = run_dir / "01-paper" / "paper.xml"
        if not p.is_file():
            raise ValueError("没有 01-paper/paper.xml")
        for b in etree.parse(str(p)).getroot().findall("items/question/blank"):
            if b.get("id") == blank:
                return b.findtext("answer") or ""
        raise ValueError(f"卷面里没有空 {blank}")
    if field == "got":
        p = run_dir / "03-score" / stu / "score.xml"
        if not p.is_file():
            raise ValueError(f"没有 {stu} 的 score.xml")
        for it in etree.parse(str(p)).getroot().findall("items/item"):
            if it.get("blank") == blank:
                return f"{float(it.get('got') or 0):g}"
        raise ValueError(f"{stu} 没有空 {blank}")
    p = run_dir / "04-analysis" / stu / "analysis.xml"
    if not p.is_file():
        raise ValueError(f"没有 {stu} 的 analysis.xml")
    for it in etree.parse(str(p)).getroot().findall("items/item"):
        if blank in blanks_of(it.get("blank")):
            return it.get("cause") or ""
    raise ValueError(f"{stu} 的归因里没有空 {blank}")


def plan(run_dir: Path, patch: dict, applied: set[str]) -> dict:
    out = {"apply": [], "skip": [], "conflict": [], "errors": []}
    for ed in patch["edits"]:
        if ed["edit_id"] in applied:
            out["skip"].append({"edit": ed, "current": "", "reason": "edit_id 已应用过"})
            continue
        try:
            cur = read_current(run_dir, ed)
        except ValueError as exc:
            out["errors"].append(str(exc))
            continue
        old, new = str(ed["old"]), str(ed["new"])
        row = {"edit": ed, "current": cur}
        if cur == old:
            out["apply"].append(row)
        elif cur == new:
            out["skip"].append({**row, "reason": "磁盘上已经是这个值"})
        else:
            out["conflict"].append({**row, "reason": "旧值与磁盘不一致"})
    return out


def apply_edits(run_dir: Path, rows: list[dict]) -> list[Path]:
    changed: list[Path] = []
    # 文本
    for row in rows:
        ed = row["edit"]
        if ed["field"] not in ("text", "note"):
            continue
        hit = find_read(run_dir, ed["student"], ed["blank"])
        if not hit:
            continue
        path, data, item = hit
        item[ed["field"]] = ed["new"]
        if ed["field"] == "text":
            item["empty"] = not str(ed["new"]).strip()
        write_json_like(path, data)
        if path not in changed:
            changed.append(path)
        if ed["field"] == "text":
            # 报告取的是区段转录（transcribe-section），读数改了它也得改，否则报告不变
            for tp in sorted((run_dir / "02-scan" / ed["student"]).glob(
                    "transcribe-section-*.xml")):
                raw = tp.read_bytes()
                troot = etree.fromstring(raw, etree.XMLParser(remove_blank_text=False))
                touched = False
                for it in troot.findall("items/item"):
                    if it.get("id") == ed["blank"]:
                        el = it.find("text")
                        if el is None:
                            el = etree.SubElement(it, "text")
                        el.text = ed["new"]
                        touched = True
                if touched:
                    save_xml(troot, tp, raw)
                    if tp not in changed:
                        changed.append(tp)
    # 参考答案（改卷面）
    answers: dict[str, str] = {}
    for row in rows:
        ed = row["edit"]
        if ed["field"] == "answer":
            answers[ed["blank"]] = ed["new"]
    if answers:
        p = run_dir / "01-paper" / "paper.xml"
        if p.is_file():
            raw = p.read_bytes()
            root = etree.fromstring(raw, etree.XMLParser(remove_blank_text=False))
            for b in root.findall("items/question/blank"):
                if b.get("id") in answers:
                    el = b.find("answer")
                    if el is None:
                        el = etree.SubElement(b, "answer")
                    el.text = answers[b.get("id")]
            save_xml(root, p, raw)
            changed.append(p)
    # 得分
    by_score: dict[Path, list[dict]] = {}
    for row in rows:
        ed = row["edit"]
        if ed["field"] != "got":
            continue
        by_score.setdefault(run_dir / "03-score" / ed["student"] / "score.xml", []).append(ed)
    for path, edits in by_score.items():
        raw = path.read_bytes()
        root = etree.fromstring(raw, etree.XMLParser(remove_blank_text=False))
        for ed in edits:
            for it in root.findall("items/item"):
                if it.get("blank") == ed["blank"]:
                    it.set("got", f"{float(ed['new']):g}")
                    break
        save_xml(root, path, raw)
        changed.append(path)
    # 错因
    by_cause: dict[Path, list[dict]] = {}
    for row in rows:
        ed = row["edit"]
        if ed["field"] != "cause":
            continue
        by_cause.setdefault(run_dir / "04-analysis" / ed["student"] / "analysis.xml",
                            []).append(ed)
    for path, edits in by_cause.items():
        raw = path.read_bytes()
        root = etree.fromstring(raw, etree.XMLParser(remove_blank_text=False))
        for ed in edits:
            for it in root.findall("items/item"):
                if ed["blank"] in blanks_of(it.get("blank")):
                    it.set("cause", ed["new"])
                    break
        save_xml(root, path, raw)
        changed.append(path)
        # 报告卡片优先显示 score 的 reason，同步改掉
        sp = run_dir / "03-score" / edits[0]["student"] / "score.xml"
        if sp.is_file():
            sraw = sp.read_bytes()
            sroot = etree.fromstring(sraw, etree.XMLParser(remove_blank_text=False))
            touched = False
            for ed in edits:
                for it in sroot.findall("items/item"):
                    if it.get("blank") == ed["blank"]:
                        reason = it.find("reason")
                        if reason is not None:
                            reason.text = ed["new"]
                            touched = True
                        break
            if touched:
                save_xml(sroot, sp, sraw)
                if sp not in changed:
                    changed.append(sp)
    return changed


def recluster(run_dir: Path) -> list[str]:
    scores = read_json(run_dir / "03-score" / "scores.json")
    problems: list[str] = []
    for stu, data in (scores.get("students") or {}).items():
        wrong = {}
        for b, v in (data.get("blanks") or {}).items():
            lost = float(v.get("max") or 0) - float(v.get("got") or 0)
            if lost > 0:
                wrong[b] = lost
        path = run_dir / "04-analysis" / stu / "analysis.xml"
        if not path.is_file():
            continue
        raw = path.read_bytes()
        root = etree.fromstring(raw, etree.XMLParser(remove_blank_text=False))
        covered: set[str] = set()
        for cluster in list(root.findall("items/cluster")):
            keep = [b for b in blanks_of(cluster.get("blanks")) if b in wrong]
            if not keep:
                cluster.getparent().remove(cluster)
                continue
            covered.update(keep)
            cluster.set("blanks", ";".join(keep))
            cluster.set("lost", f"{sum(wrong[b] for b in keep):g}")
        missing = set(wrong) - covered
        if missing:
            problems.append(f"{stu} 有新的错空没有任何聚类覆盖：{', '.join(sorted(missing))}")
        save_xml(root, path, raw)
    return problems


def run_step(args: list[str]) -> tuple[int, str]:
    p = subprocess.run([sys.executable, "-X", "utf8", *args], capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    return p.returncode, ((p.stdout or "") + (p.stderr or "")).strip()


def describe(ed: dict) -> str:
    name = {"text": "学生作答", "note": "作图描述", "answer": "参考答案",
            "got": "得分", "cause": "错因"}.get(ed["field"], ed["field"])
    return f"{ed['student']} {ed['blank']} {name}"


def brief(s: str, n: int = 50) -> str:
    s = str(s or "").replace("\n", " ")
    return s if len(s) <= n else s[:n] + "…"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch")
    ap.add_argument("--patch")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--no-render", action="store_true")
    args = ap.parse_args()
    if bool(args.check) == bool(args.write):
        print("必须且只能指定 --check 或 --write", file=sys.stderr)
        return 2

    run_dir = find_batch_dir(args.batch)
    patch_path = Path(args.patch)
    if not patch_path.is_file():
        print(f"[失败] 补丁不存在：{patch_path}", file=sys.stderr)
        return 2
    try:
        patch = json.loads(patch_path.read_text(encoding="utf-8-sig"))
    except Exception as exc:  # noqa: BLE001
        print(f"[失败] 补丁不是合法 JSON：{exc}", file=sys.stderr)
        return 2
    errors = rs.validate_patch(patch)
    if errors:
        print("[失败] 补丁校验不过：\n- " + "\n- ".join(errors), file=sys.stderr)
        return 2

    hist = rs.load_history(run_dir)
    if patch["session_id"] in rs.applied_sessions(hist):
        print(f"[已应用] session {patch['session_id']} 处理过。再改请用新页面。")
        return 0

    cur_fp = rs.run_fingerprint(run_dir)
    if patch.get("base_fingerprint") and patch["base_fingerprint"] != cur_fp:
        print("[拒绝] 页面生成后判分或归因变过，这份补丁基于旧数据。", file=sys.stderr)
        print(f"  页面：{patch['base_fingerprint']}\n  现在：{cur_fp}", file=sys.stderr)
        print("  请重新出审阅页。", file=sys.stderr)
        return 2

    applied = {e["edit_id"] for s in hist.get("sessions") or [] for e in s.get("edits") or []}
    result = plan(run_dir, patch, applied)

    print(f"运行：{run_dir.name}")
    print(f"指纹：{cur_fp}")
    print(f"新增改动 {len(result['apply'])} 处，跳过 {len(result['skip'])} 处")
    for row in result["apply"]:
        ed = row["edit"]
        print(f"  + {describe(ed)}：{brief(ed['old'])} → {brief(ed['new'])}")
    for row in result["skip"]:
        print(f"  = {describe(row['edit'])}（{row['reason']}）")
    for row in result["conflict"]:
        ed = row["edit"]
        print(f"  ! {describe(ed)} 冲突")
        print(f"      补丁旧值：{brief(ed['old'])}")
        print(f"      磁盘当前：{brief(row['current'])}")
        print(f"      补丁新值：{brief(ed['new'])}")
    for msg in result["errors"]:
        print(f"  x {msg}")

    bad = bool(result["conflict"] or result["errors"])
    if args.check:
        if bad:
            print(f"[不通过] {len(result['conflict'])} 处冲突，{len(result['errors'])} 处无法定位",
                  file=sys.stderr)
            return 2
        print("[通过] 可以落盘")
        return 0
    if bad:
        print("[失败] 有冲突或无法定位的条目，未写盘", file=sys.stderr)
        return 2
    if not result["apply"]:
        print("[完成] 没有需要写入的改动")
        return 0

    backup = run_dir / "_ui" / ".backup" / stamp()
    for d in ("01-paper", "02-scan", "03-score", "04-analysis", "05-report"):
        src = run_dir / d
        if src.is_dir():
            shutil.copytree(src, backup / d, dirs_exist_ok=True)

    def restore() -> None:
        for d in ("01-paper", "02-scan", "03-score", "04-analysis", "05-report"):
            if (backup / d).is_dir():
                dst = run_dir / d
                if dst.is_dir():
                    shutil.rmtree(dst)
                shutil.copytree(backup / d, dst)

    try:
        changed = apply_edits(run_dir, result["apply"])
    except Exception as exc:  # noqa: BLE001
        restore()
        print(f"[失败] 写盘出错：{exc}；已回滚", file=sys.stderr)
        return 2

    kinds = {row["edit"]["field"] for row in result["apply"]}
    if "got" in kinds:
        code, out = run_step([str(SCRIPTS / "score.py"), "--batch", str(run_dir)])
        if code != 0:
            restore()
            print(f"[失败] score.py 不通过，已回滚\n{out[-800:]}", file=sys.stderr)
            return 2
        print("[闸门] score.py 重算通过")
        problems = recluster(run_dir)
        if problems:
            restore()
            print("[失败] 聚类无法自动收拢，已回滚：", file=sys.stderr)
            for p in problems:
                print(f"  - {p}", file=sys.stderr)
            return 2

    if not args.no_render:
        code, out = run_step([str(SCRIPTS / "rerender.py"), "--batch", str(run_dir)])
        if code != 0:
            restore()
            print(f"[失败] 重渲染不通过，已回滚\n{out[-800:]}", file=sys.stderr)
            return 2
        print("[闸门] 报告已重出")

    hist = rs.append_session(
        run_dir, hist, patch["session_id"],
        [{"edit_id": r["edit"]["edit_id"], "student": r["edit"]["student"],
          "blank": r["edit"]["blank"], "field": r["edit"]["field"],
          "old": r["edit"]["old"], "new": r["edit"]["new"]} for r in result["apply"]],
        cur_fp, rs.run_fingerprint(run_dir))
    path = rs.save_history(run_dir, hist)
    print(f"[完成] {len(changed)} 个文件，{len(result['apply'])} 处改动 → {path}")
    todo = [r["edit"] for r in result["apply"] if r["edit"]["field"] == "text"]
    if todo:
        print("[重判] 转录改过，下面这些空要重新判分并重写归因：")
        for ed in todo:
            print(f"  - {ed['student']} {ed['blank']}：{ed['old']} → {ed['new']}")
        print("       判分改 score.xml 的 got，归因改 analysis.xml 的 cause，"
              "最后跑 score.py + rerender.py。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
