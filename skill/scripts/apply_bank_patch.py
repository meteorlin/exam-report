"""把老师导出的 bank-patch 落到题库上。

用法：
  python apply_bank_patch.py --bank 工作区/题库 --patch x.bankpatch --check
  python apply_bank_patch.py --bank 工作区/题库 --patch x.bankpatch --write

`--check` 只做结构校验与三方合并，打印逐条结论，不写盘。
`--write` 先备份受影响文件，再写盘、跑 validate_xml 与 bank_check；
任一闸门不过就整份回滚，不留半个状态。

幂等：
- 同一份补丁重复提交，按内容哈希识别，返回“已应用，无变化”，退出 0。
- 同一 session 的第二份补丁直接拒绝；想继续改请让 agent 重新出页面。
- 单条 edit 的 edit_id 记在状态里，重放时跳过。

退出码：0 通过；2 冲突、校验失败或闸门不过。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import workspace as ws  # noqa: E402
from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

import bank_patch as bp  # noqa: E402
from common import now_iso, read_json, stamp, write_json  # noqa: E402

STATE_KIND = "bank-ui-state"


def _load_state(path: Path) -> dict:
    if not path.is_file():
        return {"kind": STATE_KIND, "version": 1, "phase": "idle",
                "applied_sessions": [], "applied_edits": [], "applied_patches": []}
    try:
        state = read_json(path)
    except Exception:  # noqa: BLE001
        return {"kind": STATE_KIND, "version": 1, "phase": "idle",
                "applied_sessions": [], "applied_edits": [], "applied_patches": [],
                "note": "旧状态文件无法解析，已重置"}
    for key in ("applied_sessions", "applied_edits", "applied_patches"):
        state.setdefault(key, [])
    return state


def _print_report(plan: dict) -> None:
    if plan["apply"]:
        print(f"将应用 {len(plan['apply'])} 处：")
        for row in plan["apply"]:
            ed = row["edit"]
            print(f"  + {bp.describe(ed)}")
            print(f"      旧：{bp.brief(ed['old'])}")
            print(f"      新：{bp.brief(ed['new'])}")
    if plan["skip"]:
        print(f"跳过 {len(plan['skip'])} 处（磁盘已是目标值）：")
        for row in plan["skip"]:
            print(f"  = {bp.describe(row['edit'])}")
    if plan["conflict"]:
        print(f"冲突 {len(plan['conflict'])} 处，需要老师定夺：")
        for row in plan["conflict"]:
            ed = row["edit"]
            print(f"  ! {bp.describe(ed)}")
            print(f"      补丁里的旧值：{bp.brief(ed['old'])}")
            print(f"      磁盘当前值：{bp.brief(row['current'])}")
            print(f"      补丁要改成：{bp.brief(ed['new'])}")
    for msg in plan["errors"]:
        print(f"  x {msg}")


def _backup_files(bank: Path, years: set[str], need_fig: bool, dest: Path,
                  figures: list[tuple[str, str]]) -> list[tuple[Path, Path]]:
    """备份受影响文件，返回 [(原件, 备份)]。只备份会变的文件，不整份复制题库。"""
    pairs: list[tuple[Path, Path]] = []
    for year in sorted(years):
        for name in ("paper.xml", "figures.json"):
            if name == "figures.json" and not need_fig:
                continue
            src = bank / year / name
            if not src.is_file():
                continue
            dst = dest / year / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(src.read_bytes())
            pairs.append((src, dst))
    for year, rel in figures:
        src = bank / year / rel
        if not src.is_file():
            continue
        dst = dest / year / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(src.read_bytes())
        pairs.append((src, dst))
    return pairs


def _restore(pairs: list[tuple[Path, Path]]) -> None:
    for src, bak in pairs:
        src.write_bytes(bak.read_bytes())


def _run_gate(cmd: list[str]) -> tuple[int, str]:
    import subprocess

    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = (proc.stdout or "") + (proc.stderr or "")
    return proc.returncode, out.strip()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bank", default="", help="题库根目录，默认 工作区/题库")
    ap.add_argument("--patch", required=True, help="老师导出的 .bankpatch")
    ap.add_argument("--check", action="store_true", help="只校验与预览，不写盘")
    ap.add_argument("--write", action="store_true", help="落盘并跑闸门")
    ap.add_argument("--state", default="", help="状态文件，默认 <题库同级 _ui>/state.json")
    ap.add_argument("--skip-gates", action="store_true", help="跳过 validate_xml 与 bank_check（仅供调试）")
    args = ap.parse_args()

    if bool(args.check) == bool(args.write):
        print("必须且只能指定 --check 或 --write", file=sys.stderr)
        return 2

    bank = ws.resolve_bank(args.bank or None)
    if bank is None:
        print(f"[失败] 题库目录不存在：{args.bank or ws.bank_dir()}", file=sys.stderr)
        return 2
    if not bank.is_dir():
        print(f"[失败] 题库目录不存在：{bank}", file=sys.stderr)
        return 2

    try:
        patch = bp.load_patch(Path(args.patch))
    except bp.PatchError as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        return 2

    state_path = Path(args.state) if args.state else bp.ui_dir(bank) / "state.json"
    state = _load_state(state_path)
    phash = bp.patch_hash(patch)
    session_id = patch["session_id"]

    for done in state.get("applied_patches", []):
        if done.get("hash") == phash:
            print(f"[已应用] 这份补丁 {done.get('at')} 处理过，无变化")
            return 0
    if session_id in state.get("applied_sessions", []):
        print(f"[拒绝] session {session_id} 已经用过。同一个页面只能提交一次，"
              f"请让 agent 重新出页面再改", file=sys.stderr)
        return 2

    try:
        current_fp = bp.bank_fingerprint(bank)
    except bp.PatchError as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        return 2
    if patch.get("base_fingerprint") and patch["base_fingerprint"] != current_fp:
        print("[拒绝] 页面生成之后题库变过，这份补丁基于旧数据。", file=sys.stderr)
        print(f"  页面里记的是：{patch['base_fingerprint']}", file=sys.stderr)
        print(f"  题库现在是：  {current_fp}", file=sys.stderr)
        print("  请让 agent 重新出页面，再改一遍。", file=sys.stderr)
        return 2

    applied_edits = set(state.get("applied_edits", []))
    for ed in patch["edits"]:
        if ed["edit_id"] in applied_edits:
            ed["_already"] = True

    plan = bp.plan_patch(bank, patch)
    already = [r for r in plan["apply"] if r["edit"].get("_already")]
    plan["apply"] = [r for r in plan["apply"] if not r["edit"].get("_already")]
    plan["skip"] += [{"edit": r["edit"], "current": r["current"], "reason": "edit_id 已应用过"}
                     for r in already]

    print(f"题库：{bank}")
    print(f"指纹：{current_fp}")
    print(f"页面：session {session_id}")
    _print_report(plan)

    bad = bool(plan["conflict"] or plan["errors"])
    if args.check:
        if bad:
            print(f"[不通过] {len(plan['conflict'])} 处冲突，{len(plan['errors'])} 处无法定位",
                  file=sys.stderr)
            return 2
        print(f"[通过] 可应用 {len(plan['apply'])} 处，跳过 {len(plan['skip'])} 处")
        return 0

    if bad:
        print("[失败] 有冲突或无法定位的条目，未写盘", file=sys.stderr)
        return 2

    years = {r["edit"]["target"]["year"] for r in plan["apply"]}
    need_fig = any(r["edit"]["field"] in ("caption", "figure") for r in plan["apply"])
    fig_files = [(r["edit"]["target"]["year"], r["edit"]["target"]["figure"])
                 for r in plan["apply"] if r["edit"]["field"] == "figure"]
    if not years:
        print("[完成] 没有需要写入的改动")
        return 0

    backup_dir = bp.ui_dir(bank) / ".bank-backup" / stamp()
    pairs = _backup_files(bank, years, need_fig, backup_dir, fig_files)
    print(f"备份：{backup_dir}（{len(pairs)} 个文件）")

    try:
        changed = bp.apply_plan(bank, plan, patch.get("media"))
    except bp.PatchError as exc:
        _restore(pairs)
        print(f"[失败] {exc}；已回滚", file=sys.stderr)
        return 2

    print("改动文件：" + ("、".join(p.relative_to(bank).as_posix() for p in changed) or "无"))

    if not args.skip_gates:
        for p in changed:
            if p.suffix != ".xml":
                continue
            code, out = _run_gate([sys.executable, str(Path(__file__).with_name("validate_xml.py")),
                                   str(p)])
            if code != 0:
                _restore(pairs)
                print(f"[失败] XSD 校验不过：{p.name}\n{out}\n已回滚", file=sys.stderr)
                return 2
        code, out = _run_gate([sys.executable, str(Path(__file__).with_name("bank_check.py")),
                               "--bank", str(bank)])
        if code != 0:
            _restore(pairs)
            print(f"[失败] bank_check 不通过，已回滚\n{out}", file=sys.stderr)
            return 2
        print("[闸门] validate_xml 与 bank_check 通过")

    state["phase"] = "applied"
    state["session_id"] = session_id
    state["updated"] = now_iso()
    state["applied_sessions"] = list(dict.fromkeys([*state["applied_sessions"], session_id]))
    state["applied_edits"] = list(dict.fromkeys(
        [*state["applied_edits"], *[r["edit"]["edit_id"] for r in plan["apply"]]]))
    state["applied_patches"] = [*state["applied_patches"],
                                {"hash": phash, "session_id": session_id, "at": now_iso(),
                                 "edits": len(plan["apply"])}]
    state["fingerprint"] = bp.bank_fingerprint(bank)
    write_json(state_path, state)

    record = {
        "session_id": session_id,
        "applied": now_iso(),
        "patch_hash": phash,
        "bank": str(bank),
        "fingerprint_before": current_fp,
        "fingerprint_after": state["fingerprint"],
        "backup": str(backup_dir),
        "edits": [{"edit_id": r["edit"]["edit_id"], "where": bp.describe(r["edit"]),
                   "old": r["edit"]["old"], "new": r["edit"]["new"]}
                  for r in plan["apply"]],
        "skipped": [{"edit_id": r["edit"]["edit_id"], "reason": r["reason"]}
                    for r in plan["skip"]],
    }
    write_json(backup_dir.parent / "applied" / f"{session_id}.json", record)
    print(f"[完成] 应用 {len(plan['apply'])} 处，跳过 {len(plan['skip'])} 处")
    print(f"记录：{backup_dir.parent / 'applied' / (session_id + '.json')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
