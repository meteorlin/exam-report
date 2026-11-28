"""题库编辑链路的回归测试：在题库副本上跑生成页、造补丁、检查、落盘、回滚。

用法：
  python selftest_edit.py [--bank 工作区/题库]

不给 --bank 时取工作区题库（EXAM_BANK 也可）。全程只在临时副本上操作，不碰真题库。
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import shutil
import tempfile
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

import bank_patch as bp  # noqa: E402
import workspace as ws  # noqa: E402
from common import PROJECT_ROOT  # noqa: E402

SCRIPTS = Path(__file__).resolve().parent
PREVIEW = {"ok": 0, "bad": 0}


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        PREVIEW["ok"] += 1
        print(f"  PASS  {name}")
    else:
        PREVIEW["bad"] += 1
        print(f"  FAIL  {name}  {detail}")


def run(*args) -> tuple[int, str]:
    p = subprocess.run([sys.executable, "-X", "utf8", *map(str, args)],
                       capture_output=True, text=True, encoding="utf-8")
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def latest_bank() -> Path:
    bank = ws.resolve_bank(None)
    if bank is None:
        raise SystemExit("工作区里还没有题库，请用 --bank 指定")
    return bank


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bank", default="")
    args = ap.parse_args()
    src = Path(args.bank).resolve() if args.bank else latest_bank()
    work = Path(tempfile.mkdtemp(prefix="dsh-selftest-edit-"))

    try:
        bank = work / "bank"
        shutil.copytree(src, bank)
        years = bp.years_of(bank)
        check("题库有年份", bool(years), str(bank))
        if not years:
            return 2
        year = years[-1]
        view = bp.BankView(bank)
        root = view.root(year)
        q = root.find("items/question")
        qno = q.get("no")
        blank = q.find("blank")
        bid = blank.get("id")
        ans_old = blank.findtext("answer") or ""
        stem_old = q.findtext("stem") or ""
        fig_rel = (q.get("figure") or "").split(";")[0].strip()

        fp = bp.bank_fingerprint(bank)
        check("指纹稳定", fp == bp.bank_fingerprint(bank), fp)

        edits = [
            {"edit_id": "t-answer", "target": {"year": year, "question": qno, "blank": bid},
             "field": "answer", "old": ans_old, "new": "A" if ans_old != "A" else "B"},
            {"edit_id": "t-stem", "target": {"year": year, "question": qno},
             "field": "stem", "old": stem_old, "new": stem_old + "（自测）"},
        ]
        patch = {"kind": "bank-patch", "version": 1, "session_id": "selftest-1",
                 "base_fingerprint": fp, "edits": edits}
        pf = work / "p1.json"
        pf.write_text(json.dumps(patch, ensure_ascii=False), encoding="utf-8")

        code, out = run(SCRIPTS / "apply_bank_patch.py", "--bank", bank, "--patch", pf, "--check")
        check("--check 通过", code == 0, out[-200:])

        before = (bank / year / "paper.xml").read_bytes()
        code, out = run(SCRIPTS / "apply_bank_patch.py", "--bank", bank, "--patch", pf, "--write")
        check("--write 通过", code == 0, out[-300:])
        check("闸门通过", "bank_check 通过" in out, out[-200:])
        after = (bank / year / "paper.xml").read_bytes()
        # 补丁只改目标字段、不重排结构：比 XML 结构而不是行数（有无 XML 声明会差一行）
        from lxml import etree as _et
        qb = _et.fromstring(before)
        qa = _et.fromstring(after)
        struct_before = len(qb.findall("items/question")), len(qb.findall("items/question/blank"))
        struct_after = len(qa.findall("items/question")), len(qa.findall("items/question/blank"))
        check("题与空的结构不变", struct_before == struct_after,
              f"{struct_before} -> {struct_after}")

        code, out = run(SCRIPTS / "apply_bank_patch.py", "--bank", bank, "--patch", pf, "--write")
        check("重复提交幂等", code == 0 and "无变化" in out, out[-200:])

        dup = json.loads(json.dumps(patch))
        dup["edits"] = [{"edit_id": "t-dup", "target": {"year": year, "question": qno, "blank": bid},
                         "field": "answer", "old": "ZZZ", "new": "C"}]
        pf2 = work / "p2.json"
        pf2.write_text(json.dumps(dup, ensure_ascii=False), encoding="utf-8")
        code, out = run(SCRIPTS / "apply_bank_patch.py", "--bank", bank, "--patch", pf2, "--write")
        check("同 session 拒绝", code == 2, out[-200:])

        bad = json.loads(json.dumps(patch))
        bad["session_id"] = "selftest-2"
        bad["base_fingerprint"] = "sha256:000000000000"
        pf3 = work / "p3.json"
        pf3.write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
        code, out = run(SCRIPTS / "apply_bank_patch.py", "--bank", bank, "--patch", pf3, "--check")
        check("过期指纹拒绝", code == 2, out[-200:])

        roll = json.loads(json.dumps(patch))
        roll["session_id"] = "selftest-3"
        roll["base_fingerprint"] = bp.bank_fingerprint(bank)
        roll["edits"] = [{"edit_id": "t-roll", "target": {"year": year, "question": qno,
                                                          "blank": bid},
                          "field": "answer", "old": ans_old, "new": "【待补】"}]
        pf4 = work / "p4.json"
        pf4.write_text(json.dumps(roll, ensure_ascii=False), encoding="utf-8")
        snapshot = (bank / year / "paper.xml").read_bytes()
        code, out = run(SCRIPTS / "apply_bank_patch.py", "--bank", bank, "--patch", pf4, "--write")
        check("闸门失败退出 2", code == 2, out[-200:])
        check("失败后逐字节还原", (bank / year / "paper.xml").read_bytes() == snapshot)

        code, out = run(SCRIPTS / "bank_ui.py", "--bank", bank, "--out", work / "view.html")
        html = (work / "view.html").read_text(encoding="utf-8")
        check("浏览页生成", code == 0 and "<article" in html, out[-200:])
        check("浏览页内联图", "data:image" in html)
        check("浏览页带指纹", bp.bank_fingerprint(bank) in html)
        check("浏览页没有编辑控件", 'class="ed"' not in html and 'id="export"' not in html)

        code, out = run(SCRIPTS / "bank_ui.py", "--bank", bank, "--mode", "edit",
                        "--out", work / "editor.html")
        editor = (work / "editor.html").read_text(encoding="utf-8")
        check("编辑页生成", code == 0 and 'class="editing"' in editor, out[-200:])
        check("编辑页有会话", 'name="bank-session"' in editor and "__BANKUI__" in editor)
        check("编辑页有导出与清单", 'id="export"' in editor and 'id="plist"' in editor)
        check("编辑页题干可改", 'data-field="stem"' in editor)
        check("编辑页答案可改", 'data-field="answer"' in editor)
        has_figures = any((q.get("figure") or "").strip()
                          for q in bp.BankView(bank).root(years[-1]).findall("items/question"))
        if has_figures:
            check("编辑页图注可改", 'data-field="caption"' in editor)
        else:
            print("  SKIP  编辑页图注可改（题库这一册没有配图）")

        state_path = work / "_ui" / "state.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        check("状态相位为 edit", state.get("phase") == "edit" and bool(state.get("session_id")),
              str(state))

        cur_fp = bp.bank_fingerprint(bank)
        view2 = bp.BankView(bank)
        q2 = next(q for q in view2.root(years[-1]).findall("items/question")
                  if q.find("blank") is not None)
        b2 = q2.find("blank")
        fresh = {"kind": "bank-patch", "version": 1, "session_id": "selftest-fresh",
                 "base_fingerprint": cur_fp,
                 "edits": [{"edit_id": "t-fresh",
                            "target": {"year": years[-1], "question": q2.get("no"),
                                       "blank": b2.get("id")},
                            "field": "answer", "old": b2.findtext("answer") or "", "new": "Z"}]}
        pf5 = work / "p5.json"
        pf5.write_text(json.dumps(fresh, ensure_ascii=False), encoding="utf-8")
        code, out = run(SCRIPTS / "apply_bank_patch.py", "--bank", bank, "--patch", pf5, "--check")
        check("编辑页之后仍能校验新补丁", code == 0, out[-200:])

        if fig_rel and (bank / year / "figures.json").is_file():
            # 换图：媒体按内容哈希命名，落盘后 figures.json 的 sha256 跟着变
            year = years[-1]
            paper_root = bp.BankView(bank).root(year)
            mq = next((q for q in paper_root.findall("items/question")
                       if (q.get("figure") or "").strip()), None)
            if mq is None:
                print("  SKIP  换图与图注补登记（题库这一册没有配图）")
                fig_rel = None
            else:
                fig_rel = (mq.get("figure") or "").split(";")[0].strip()
            fj = json.loads((bank / year / "figures.json").read_text(encoding="utf-8"))
            entry = next(f for f in fj["figures"] if f["file"] == fig_rel)
            png = base64.b64decode(
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
            new_sha = hashlib.sha256(png).hexdigest()
            fig_patch = {"kind": "bank-patch", "version": 1, "session_id": "selftest-fig",
                         "base_fingerprint": bp.bank_fingerprint(bank),
                         "edits": [{"edit_id": "t-fig",
                                    "target": {"year": year, "question": mq.get("no"),
                                               "figure": fig_rel},
                                    "field": "figure", "old": entry["sha256"],
                                    "new": new_sha + ".png"}],
                         "media": [{"name": new_sha + ".png", "role": "figure",
                                    "target": {"year": year, "question": mq.get("no")},
                                    "data": base64.b64encode(png).decode()}]}
            pfig = work / "pfig.json"
            pfig.write_text(json.dumps(fig_patch, ensure_ascii=False), encoding="utf-8")
            code, out = run(SCRIPTS / "apply_bank_patch.py", "--bank", bank, "--patch", pfig, "--write")
            check("换图落盘", code == 0, out[-400:])
            check("图片字节已替换", (bank / year / fig_rel).read_bytes() == png)
            fj2 = json.loads((bank / year / "figures.json").read_text(encoding="utf-8"))
            check("figures.json 哈希已更新",
                  next(f for f in fj2["figures"] if f["file"] == fig_rel)["sha256"] == new_sha)

            zpath = work / "pfig.bankpatch"
            code, out = run(SCRIPTS / "pack_bank_patch.py", "--patch", pfig, "--out", zpath)
            check("打包 zip", code == 0 and zpath.is_file(), out[-200:])
            loaded = bp.load_patch(zpath)
            check("zip 补丁可读且媒体齐全",
                  loaded["edits"][0]["field"] == "figure" and bool(loaded["media"][0].get("data")))

        # 选项、小问、解析也要能改
        view3 = bp.BankView(bank)
        q3 = view3.root(years[-1]).findall("items/question")[0]
        o3, s3, b3 = q3.find("option"), q3.find("sub"), q3.find("blank")
        fpatch = {
            "kind": "bank-patch", "version": 1, "session_id": "selftest-fields",
            "base_fingerprint": bp.bank_fingerprint(bank),
            "edits": [
                {"edit_id": "f-opt",
                 "target": {"year": years[-1], "question": q3.get("no"), "option": o3.get("key")},
                 "field": "option", "old": o3.text or "", "new": (o3.text or "") + "（改）"},
                {"edit_id": "f-sub",
                 "target": {"year": years[-1], "question": q3.get("no"), "sub": s3.get("no")},
                 "field": "sub", "old": s3.text or "", "new": (s3.text or "") + "（改）"},
                {"edit_id": "f-rule",
                 "target": {"year": years[-1], "question": q3.get("no"), "blank": b3.get("id")},
                 "field": "rule", "old": b3.findtext("rule") or "",
                 "new": (b3.findtext("rule") or "") + "（改）"},
            ]}
        pfields = work / "pfields.json"
        pfields.write_text(json.dumps(fpatch, ensure_ascii=False), encoding="utf-8")
        code, out = run(SCRIPTS / "apply_bank_patch.py", "--bank", bank, "--patch", pfields, "--write")
        check("选项/小问/解析落盘", code == 0, out[-400:])
        xml_now = (bank / years[-1] / "paper.xml").read_text(encoding="utf-8")
        check("三处都写进去了", xml_now.count("（改）") >= 3)

        # 答案图没在 figures.json 里时，也应该能补图注
        v4 = bp.BankView(bank)
        target = None
        for q4 in v4.root(years[-1]).findall("items/question"):
            for b4 in q4.findall("blank"):
                rel4 = (b4.findtext("answerImage") or "").strip()
                if rel4 and v4.figure_entry_opt(years[-1], rel4) is None:
                    target = (q4.get("no"), rel4)
                    break
            if target:
                break
        if target:
            apatch = {"kind": "bank-patch", "version": 1, "session_id": "selftest-ansfig",
                      "base_fingerprint": bp.bank_fingerprint(bank),
                      "edits": [{"edit_id": "f-ansfig",
                                 "target": {"year": years[-1], "question": target[0],
                                            "figure": target[1]},
                                 "field": "caption", "old": "",
                                 "new": "自测：答案图图注"}]}
            pans = work / "pans.json"
            pans.write_text(json.dumps(apatch, ensure_ascii=False), encoding="utf-8")
            code, out = run(SCRIPTS / "apply_bank_patch.py", "--bank", bank,
                            "--patch", pans, "--write")
            check("答案图补图注", code == 0, out[-400:])
            fj3 = json.loads((bank / years[-1] / "figures.json").read_text(encoding="utf-8"))
            check("figures.json 新增登记",
                  any(f.get("file") == target[1] and f.get("caption") for f in fj3["figures"]))
        else:
            check("答案图补图注（无未登记答案图，跳过）", True)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    total = PREVIEW["ok"] + PREVIEW["bad"]
    if PREVIEW["bad"]:
        print(f"[自测失败] {PREVIEW['bad']}/{total} 项不通过", file=sys.stderr)
        return 2
    print(f"[自测通过] 题库编辑 {total} 项")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
