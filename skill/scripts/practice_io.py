"""practice.json 的读取与合并，供装配（build_report）与渲染（render_report）共用。

文件结构：
{
  "kind": "practice", "version": 1, "student": "学生甲",
  "items": [{"blank": "17(3)", "variant": "...", "gap": "",
             "stem": "...", "answer": "...", "solution": "...", "figure": "..."}]
}

按空覆盖 analysis.xml 里的变式。cause 只有显式出现在条目里才覆盖，避免改配题时
顺手改掉归因。
"""
from __future__ import annotations

import json
from pathlib import Path

OVERRIDE_FIELDS = ("variant", "gap", "stem", "answer", "solution", "figure", "cause")


def split_blanks(text: str) -> list[str]:
    raw = (text or "").replace("、", ";").replace(",", ";").replace("，", ";")
    return [x.strip() for x in raw.split(";") if x.strip()]


def load_override(run_dir: Path, student: str) -> dict[str, dict]:
    """返回 {空号: 条目}；文件不存在或读不动就返回空表，不影响原有渲染。"""
    path = Path(run_dir) / "04-analysis" / student / "practice.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    out: dict[str, dict] = {}
    for item in data.get("items") or []:
        for b in split_blanks(str(item.get("blank") or "")):
            out[b] = item
    return out


def merge(base: dict, override: dict | None) -> dict:
    if not override:
        return base
    merged = dict(base)
    for key in OVERRIDE_FIELDS:
        if override.get(key) is not None:
            merged[key] = override[key]
    return merged
