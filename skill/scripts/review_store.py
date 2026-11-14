"""审阅记录与补丁格式：`_ui/review-history.json` 记每次落盘的字段改动。

审阅页直接改字段（学生作答、得分、错因），导出 `.reviewpatch`。这里只做：
- 运行指纹：判断页面是否过期
- 补丁校验
- 历史追加：每次落盘记一条，供准出清单回溯
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from common import now_iso, sha256_file  # noqa: E402

HISTORY_KIND = "review-history"
PATCH_KIND = "review-patch"
PATCH_VERSION = 2
FIELDS = ("text", "note", "got")


def history_path(run_dir: Path) -> Path:
    return Path(run_dir) / "_ui" / "review-history.json"


def load_history(run_dir: Path) -> dict:
    p = history_path(run_dir)
    if not p.is_file():
        return {"kind": HISTORY_KIND, "version": 1, "sessions": []}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"kind": HISTORY_KIND, "version": 1, "sessions": []}
    data.setdefault("sessions", [])
    return data


def save_history(run_dir: Path, hist: dict) -> Path:
    hist["updated"] = now_iso()
    p = history_path(run_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(hist, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def applied_sessions(hist: dict) -> list[str]:
    return [s.get("session_id") for s in hist.get("sessions") or []]


def run_fingerprint(run_dir: Path) -> str:
    """判分与归因的指纹：paper、score、analysis、scores.json、practice.json。

    02-scan 的读数与报告产物不算，重渲染不会让补丁过期。
    """
    run_dir = Path(run_dir)
    files = [run_dir / "01-paper" / "paper.xml"]
    files += sorted(run_dir.glob("03-score/*/score.xml"))
    files += sorted(run_dir.glob("03-score/*.json"))
    files += sorted(run_dir.glob("04-analysis/*/analysis.xml"))
    files += sorted(run_dir.glob("04-analysis/*/practice.json"))
    h = hashlib.sha256()
    for p in files:
        if not p.is_file():
            continue
        h.update(p.relative_to(run_dir).as_posix().encode("utf-8"))
        h.update(b"\0")
        h.update(sha256_file(p).encode("ascii"))
        h.update(b"\0")
    return "sha256:" + h.hexdigest()[:12]


def validate_patch(obj) -> list[str]:
    e: list[str] = []
    if not isinstance(obj, dict):
        return ["补丁根节点必须是 JSON 对象"]
    if obj.get("kind") != PATCH_KIND:
        e.append(f"`kind` 必须是 {PATCH_KIND}，实际 {obj.get('kind')!r}")
    if obj.get("version") != PATCH_VERSION:
        e.append(f"`version` 必须是 {PATCH_VERSION}，实际 {obj.get('version')!r}")
    for key, limit in (("session_id", 120), ("base_fingerprint", 80)):
        v = obj.get(key)
        if not isinstance(v, str) or not v or len(v) > limit:
            e.append(f"`{key}` 缺失或过长")
    edits = obj.get("edits")
    if not isinstance(edits, list) or not edits:
        e.append("`edits` 必须是非空数组")
        return e
    seen: set[str] = set()
    for i, ed in enumerate(edits, 1):
        where = f"第 {i} 条"
        if not isinstance(ed, dict):
            e.append(f"{where} 必须是对象")
            continue
        if ed.get("field") not in FIELDS:
            e.append(f"{where} 的 field 必须是 {'/'.join(FIELDS)}")
        for k in ("edit_id", "student", "blank"):
            v = ed.get(k)
            if not isinstance(v, str) or not v:
                e.append(f"{where} 缺 `{k}`")
        eid = str(ed.get("edit_id"))
        if eid in seen:
            e.append(f"{where} 的 edit_id 重复：{eid}")
        seen.add(eid)
        old, new = ed.get("old"), ed.get("new")
        if ed.get("field") == "got":
            for name, v in (("old", old), ("new", new)):
                try:
                    float(v)
                except (TypeError, ValueError):
                    e.append(f"{where} 的 `{name}` 必须是数字")
        else:
            if not isinstance(old, str) or not isinstance(new, str):
                e.append(f"{where} 的 old/new 必须是字符串")
    return e


def append_session(run_dir: Path, hist: dict, session_id: str, edits: list[dict],
                   fp_before: str, fp_after: str) -> dict:
    hist["sessions"].append({
        "session_id": session_id,
        "applied": now_iso(),
        "fingerprint_before": fp_before,
        "fingerprint_after": fp_after,
        "edits": edits,
    })
    return hist
