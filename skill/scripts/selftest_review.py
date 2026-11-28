"""报告审阅链路的回归测试：页面、字段补丁、落盘、重算、准出。

用法：
  python selftest_review.py [--batch 工作区/批次/<卷面标识>]
"""
from __future__ import annotations

import argparse
import json
import shutil
import tempfile
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

import review_store as rs  # noqa: E402
import workspace as ws  # noqa: E402
from common import PROJECT_ROOT  # noqa: E402

SCRIPTS = Path(__file__).resolve().parent
OK = BAD = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global OK, BAD
    if cond:
        OK += 1
        print(f"  PASS  {name}")
    else:
        BAD += 1
        print(f"  FAIL  {name}  {detail}")


def run(*args) -> tuple[int, str]:
    p = subprocess.run([sys.executable, "-X", "utf8", *map(str, args)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def latest_run() -> Path:
    cands = [p for p in ws.list_batches() if (p / "04-analysis").is_dir()]
    if not cands:
        raise SystemExit("工作区里还没有做完归因的批次，请用 --batch 指定")
    return max(cands, key=lambda p: p.stat().st_mtime)


def read_text_of(run_dir: Path, student: str, blank: str) -> str:
    for p in sorted((run_dir / "02-scan" / student).glob("read-p*.json")):
        data = json.loads(p.read_text(encoding="utf-8"))
        for it in data.get("items") or []:
            if str(it.get("id")) == blank:
                return str(it.get("text") or "")
    return ""


def cause_of(run_dir: Path, student: str, blank: str) -> str:
    from lxml import etree
    root = etree.parse(str(run_dir / "04-analysis" / student / "analysis.xml")).getroot()
    for it in root.findall("items/item"):
        if blank in (it.get("blank") or "").replace("、", ";").split(";"):
            return it.get("cause") or ""
    return ""


def answer_of(run_dir: Path, blank: str) -> str:
    from lxml import etree
    root = etree.parse(str(run_dir / "01-paper" / "paper.xml")).getroot()
    for b in root.findall("items/question/blank"):
        if b.get("id") == blank:
            return b.findtext("answer") or ""
    return ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch", default="")
    args = ap.parse_args()
    src = Path(args.batch).resolve() if args.batch else latest_run()
    work = Path(tempfile.mkdtemp(prefix="dsh-selftest-review-"))
    try:
        run_dir = work / "run"
        for d in ("01-paper", "02-scan", "03-score", "04-analysis", "05-report"):
            if (src / d).is_dir():
                shutil.copytree(src / d, run_dir / d)

        code, out = run(SCRIPTS / "review_ui.py", "--batch", run_dir)
        check("审阅页生成", code == 0, out[-300:])
        page = run_dir / "_ui" / "review" / "batch-review.html"
        html = page.read_text(encoding="utf-8") if page.is_file() else ""
        check("可编辑字段", html.count('class="ed"') >= 10, str(html.count('class="ed"')))
        check("无分类下拉", 'id="f-intent"' not in html and "识别有误" not in html)
        check("每题卡一张答题卡", html.count('class="shotbar"') >= 4)
        check("顶部有遮挡层", 'id="curtain"' in html)
        check("选择题合并成一块", ">选择题<" in html)
        check("参考答案只读", 'data-field="answer"' not in html)
        check("错因只读", 'data-field="cause"' not in html)

        students = sorted(p.name for p in (run_dir / "04-analysis").iterdir()
                          if p.is_dir() and (p / "analysis.xml").is_file())
        stu = students[0]
        scores = json.loads((run_dir / "03-score" / "scores.json").read_text(encoding="utf-8"))
        blanks = scores["students"][stu]["blanks"]
        wrong = [b for b, v in blanks.items() if v["got"] < v["max"]]
        if not wrong:
            check("有失分空可测", False, stu)
            return 2
        target = wrong[0]
        # 文本改在另一个失分空上：target 改完分就不再“失分”，报告不会收它
        text_target = wrong[1] if len(wrong) > 1 else wrong[0]
        total_before = scores["students"][stu]["total"]
        text_old = read_text_of(run_dir, stu, text_target)
        got_old = f"{float(blanks[target]['got']):g}"
        got_new = f"{float(blanks[target]['max']):g}"

        patch = {
            "kind": "review-patch", "version": 2, "session_id": "selftest-review-1",
            "base_fingerprint": rs.run_fingerprint(run_dir), "run": run_dir.name, "round": 1,
            "scope": {"students": [stu]},
            "edits": [
                {"edit_id": "e-text", "student": stu, "blank": text_target, "field": "text",
                 "old": text_old, "new": (text_old or "") + "（改）"},
                {"edit_id": "e-got", "student": stu, "blank": target, "field": "got",
                 "old": got_old, "new": got_new},
            ],
        }
        pf = work / "p.reviewpatch"
        pf.write_text(json.dumps(patch, ensure_ascii=False, indent=2), encoding="utf-8")

        code, out = run(SCRIPTS / "apply_review_patch.py", "--batch", run_dir, "--patch", pf, "--check")
        check("check 通过", code == 0, out[-400:])
        code, out = run(SCRIPTS / "apply_review_patch.py", "--batch", run_dir, "--patch", pf, "--write")
        check("write 通过", code == 0, out[-500:])

        after = json.loads((run_dir / "03-score" / "scores.json").read_text(encoding="utf-8"))
        check("总分上升", after["students"][stu]["total"] > total_before,
              f"{total_before} -> {after['students'][stu]['total']}")
        check("转录已改", "（改）" in read_text_of(run_dir, stu, text_target))
        check("参考答案未被改", "（改）" not in answer_of(run_dir, target))
        report = (run_dir / "05-report" / stu / "report.html").read_text(encoding="utf-8")
        check("报告已重出", "（改）" in report)

        code, out = run(SCRIPTS / "apply_review_patch.py", "--batch", run_dir, "--patch", pf, "--write")
        check("重复提交幂等", code == 0 and "已应用" in out, out[-200:])

        stale = json.loads(json.dumps(patch))
        stale["session_id"] = "selftest-review-2"
        stale["base_fingerprint"] = "sha256:000000000000"
        pf2 = work / "p2.reviewpatch"
        pf2.write_text(json.dumps(stale, ensure_ascii=False), encoding="utf-8")
        code, out = run(SCRIPTS / "apply_review_patch.py", "--batch", run_dir, "--patch", pf2, "--check")
        check("过期指纹拒绝", code == 2, out[-200:])

        code, out = run(SCRIPTS / "release.py", "--batch", run_dir, "--write")
        check("准出写清单", code == 0, out[-300:])
        rel = list((run_dir / "_ui" / "release").glob("recheck-r*.json"))
        check("recheck 文件存在", bool(rel), str(list((run_dir / "_ui" / "release").glob("*"))))
        if rel:
            data = json.loads(rel[0].read_text(encoding="utf-8"))
            check("清单含改动", data.get("total", 0) >= 2, str(data.get("total")))
    finally:
        shutil.rmtree(work, ignore_errors=True)

    total = OK + BAD
    if BAD:
        print(f"[自测失败] {BAD}/{total} 项不通过", file=sys.stderr)
        return 2
    print(f"[自测通过] 报告审阅 {total} 项")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
