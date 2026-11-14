"""bank-patch：题库补丁的格式校验、题库指纹与三方合并。

补丁只描述“哪个字段从什么改成什么”，不携带绝对路径。写盘由
`apply_bank_patch.py` 负责，本模块不直接写文件，只提供：
- `validate_patch`：结构与字段校验，返回人话错误列表
- `bank_fingerprint`：题库指纹，用于判断页面是否过期
- `plan_patch`：三方合并，产出 apply / skip / conflict 三类动作
- `apply_plan`：把 action 落到 XML 与 figures.json，返回改动的文件

XML 写回保持原文件的换行风格与结尾空白：未改动的字节不产生差异，改一个
答案只会让 diff 出现一处。
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from lxml import etree  # noqa: E402

from common import sha256_file  # noqa: E402

KIND = "bank-patch"
VERSION = 1
FIELDS = ("stem", "option", "sub", "answer", "rule", "caption", "figure")
TOP_KEYS = {"kind", "version", "session_id", "base_fingerprint", "created",
            "scope", "edits", "media", "round"}
EDIT_KEYS = {"edit_id", "target", "field", "old", "new", "note"}
TARGET_KEYS = {"year", "question", "blank", "figure", "option", "sub"}
MEDIA_KEYS = {"name", "role", "target", "data"}

_YEAR = re.compile(r"^\d{4}$")
_NO = re.compile(r"^\d+$")
_SAFE = re.compile(r"^[^\\/\"'<>\x00]+$")
_FIG = re.compile(r"^figures/(?!.*\.\.)(?:[^\\/]+/)*[^\\/]+$")
_MEDIA = re.compile(r"^[0-9a-f]{64}\.(png|jpg|jpeg|webp)$")
_SHA = re.compile(r"^[0-9a-f]{64}$")
MAX_MEDIA = 8 * 1024 * 1024
MAX_MEDIA_TOTAL = 40 * 1024 * 1024


class PatchError(Exception):
    """补丁本身不可解析或不可应用。消息直接给老师看。"""


# ---------------------------------------------------------------- 指纹与目录
def ui_dir(bank: Path) -> Path:
    """页面与状态目录：`runs/<ts>/bank` 用同级的 `_ui`，外部题库用 `.bank-ui`。"""
    bank = Path(bank).resolve()
    if bank.name == "bank":
        return bank.parent / "_ui"
    return bank / ".bank-ui"


def bank_fingerprint(bank: Path) -> str:
    """题库内容指纹：paper.xml、figures.json 与全部图片。

    只看内容不看时间，所以备份目录里多出来的文件不会影响结果。
    """
    bank = Path(bank).resolve()
    files = sorted(
        list(bank.glob("*/paper.xml"))
        + list(bank.glob("*/figures.json"))
        + [p for p in bank.glob("*/figures/*") if p.is_file()],
        key=lambda p: p.relative_to(bank).as_posix(),
    )
    # 隐藏目录与下划线目录是状态、备份，不算题库内容，否则备份一写指纹就变
    files = [p for p in files if not p.relative_to(bank).parts[0].startswith((".", "_"))]
    if not files:
        raise PatchError(f"题库里没有 paper.xml：{bank}")
    h = hashlib.sha256()
    for p in files:
        h.update(p.relative_to(bank).as_posix().encode("utf-8"))
        h.update(b"\0")
        h.update(sha256_file(p).encode("ascii"))
        h.update(b"\0")
    return "sha256:" + h.hexdigest()[:12]


def years_of(bank: Path) -> list[str]:
    return sorted(p.parent.name for p in Path(bank).glob("*/paper.xml"))


# ---------------------------------------------------------------- 校验
def _check_str(errors: list[str], where: str, value, name: str, limit: int = 20000) -> None:
    if not isinstance(value, str):
        errors.append(f"{where} 的 `{name}` 必须是字符串")
    elif len(value) > limit:
        errors.append(f"{where} 的 `{name}` 超过 {limit} 字")


def validate_patch(obj) -> list[str]:
    """返回错误列表；空列表表示可以进入合并。"""
    e: list[str] = []
    if not isinstance(obj, dict):
        return ["补丁根节点必须是 JSON 对象"]

    unknown = set(obj) - TOP_KEYS
    if unknown:
        e.append(f"未知字段：{', '.join(sorted(unknown))}")
    if obj.get("kind") != KIND:
        e.append(f"`kind` 必须是 {KIND}，实际 {obj.get('kind')!r}")
    if obj.get("version") != VERSION:
        e.append(f"`version` 必须是 {VERSION}，实际 {obj.get('version')!r}")
    _check_str(e, "顶层", obj.get("session_id"), "session_id", 120)
    _check_str(e, "顶层", obj.get("base_fingerprint"), "base_fingerprint", 80)
    media = obj.get("media") or []
    if media and not isinstance(media, list):
        e.append("`media` 必须是数组")
        media = []
    media_names: set[str] = set()
    total = 0
    for i, m in enumerate(media, 1):
        where = f"第 {i} 条媒体"
        if not isinstance(m, dict):
            e.append(f"{where} 必须是对象")
            continue
        unknown = set(m) - MEDIA_KEYS
        if unknown:
            e.append(f"{where} 有未知字段：{', '.join(sorted(unknown))}")
        name = m.get("name")
        if not isinstance(name, str) or not _MEDIA.match(name):
            e.append(f"{where} 的 name 必须是 64 位哈希加 png/jpg/webp 扩展名")
            continue
        if name in media_names:
            e.append(f"{where} 的 name 重复：{name}")
        media_names.add(name)
        if m.get("role") != "figure":
            e.append(f"{where} 的 role 目前只支持 figure")
        data = m.get("data")
        if not isinstance(data, str) or not data:
            e.append(f"{where} 缺 data")
            continue
        try:
            import base64
            raw = base64.b64decode(data, validate=True)
        except Exception:  # noqa: BLE001
            e.append(f"{where} 的 data 不是合法 base64")
            continue
        if len(raw) > MAX_MEDIA:
            e.append(f"{where} 超过 {MAX_MEDIA // 1048576} MB")
        total += len(raw)

    edits = obj.get("edits")
    if not isinstance(edits, list) or not edits:
        e.append("`edits` 必须是非空数组")
        return e

    seen_target: set[tuple] = set()
    seen_id: set[str] = set()
    for i, ed in enumerate(edits, 1):
        where = f"第 {i} 条"
        if not isinstance(ed, dict):
            e.append(f"{where} 必须是对象")
            continue
        unknown = set(ed) - EDIT_KEYS
        if unknown:
            e.append(f"{where} 有未知字段：{', '.join(sorted(unknown))}")
        _check_str(e, where, ed.get("edit_id"), "edit_id", 120)
        if ed.get("edit_id") in seen_id:
            e.append(f"{where} 的 edit_id 重复：{ed.get('edit_id')}")
        seen_id.add(str(ed.get("edit_id")))

        field = ed.get("field")
        if field not in FIELDS:
            e.append(f"{where} 的 `field` 必须是 {'/'.join(FIELDS)}，实际 {field!r}")
        target = ed.get("target")
        if not isinstance(target, dict):
            e.append(f"{where} 的 `target` 必须是对象")
            continue
        unknown = set(target) - TARGET_KEYS
        if unknown:
            e.append(f"{where} 的 target 有未知字段：{', '.join(sorted(unknown))}")

        year = target.get("year")
        if not isinstance(year, str) or not _YEAR.match(year):
            e.append(f"{where} 的 `target.year` 必须是四位年份")
        no = target.get("question")
        if not isinstance(no, str) or not _NO.match(no):
            e.append(f"{where} 的 `target.question` 必须是题号")
        blank = target.get("blank")
        if field in ("answer", "rule"):
            if not isinstance(blank, str) or not _SAFE.match(blank):
                e.append(f"{where} 的 `target.blank` 缺失或含非法字符")
        elif blank is not None:
            e.append(f"{where} 的 `field={field}` 不应带 `target.blank`")
        opt = target.get("option")
        if field == "option":
            if not isinstance(opt, str) or not opt or len(opt) > 8:
                e.append(f"{where} 的 `target.option` 缺失或过长")
        elif opt is not None:
            e.append(f"{where} 的 `field={field}` 不应带 `target.option`")
        sub = target.get("sub")
        if field == "sub":
            if not isinstance(sub, str) or not sub or len(sub) > 16:
                e.append(f"{where} 的 `target.sub` 缺失或过长")
        elif sub is not None:
            e.append(f"{where} 的 `field={field}` 不应带 `target.sub`")
        figure = target.get("figure")
        if field in ("caption", "figure"):
            if not isinstance(figure, str) or not _FIG.match(figure):
                e.append(f"{where} 的 `target.figure` 必须是 figures/<文件名>")
        elif figure is not None:
            e.append(f"{where} 的 `field={field}` 不应带 `target.figure`")

        _check_str(e, where, ed.get("old"), "old", 20000)
        _check_str(e, where, ed.get("new"), "new", 20000)
        if field == "figure":
            if not isinstance(ed.get("old"), str) or not _SHA.match(ed["old"]):
                e.append(f"{where} 的 `old` 必须是原图的 sha256")
            if not isinstance(ed.get("new"), str) or not _MEDIA.match(ed["new"]):
                e.append(f"{where} 的 `new` 必须是 media 里的文件名")
            elif media_names and ed["new"] not in media_names:
                e.append(f"{where} 引用的媒体不在 `media` 里：{ed['new']}")
        key = (year, no, blank, figure, opt, sub, field)
        if key in seen_target:
            e.append(f"{where} 与前面的条目改了同一个字段：{year} 第 {no} 题 {blank or figure} {field}")
        seen_target.add(key)
    return e


def load_patch(path: Path) -> dict:
    raw = Path(path).read_bytes()
    if raw[:2] == b"PK":
        obj = _load_zip(raw)
    else:
        try:
            obj = json.loads(raw.decode("utf-8-sig"))
        except Exception as exc:  # noqa: BLE001
            raise PatchError(f"补丁不是合法 JSON：{exc}") from exc
    errors = validate_patch(obj)
    if errors:
        raise PatchError("补丁校验失败：\n- " + "\n- ".join(errors))
    return obj


def _load_zip(raw: bytes) -> dict:
    """zip 载体：patch.json 加 media/<文件名>，媒体读进来转成 base64 统一校验。"""
    import base64
    import io
    import zipfile

    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            names = z.namelist()
            target = "patch.json" if "patch.json" in names else next(
                (n for n in names if n.endswith("patch.json")), None)
            if not target:
                raise PatchError("zip 里没有 patch.json")
            obj = json.loads(z.read(target).decode("utf-8-sig"))
            for m in obj.get("media") or []:
                if m.get("data"):
                    continue
                entry = f"media/{m.get('name')}"
                if entry in names:
                    m["data"] = base64.b64encode(z.read(entry)).decode("ascii")
    except PatchError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise PatchError(f"zip 补丁读不动：{exc}") from exc
    return obj


def patch_hash(obj: dict) -> str:
    canon = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------- 目标定位
class BankView:
    """按年份缓存解析结果与原文件字节，写回时用来还原换行与结尾空白。"""

    def __init__(self, bank: Path):
        self.bank = Path(bank).resolve()
        self._roots: dict[str, etree._Element] = {}
        self._raw: dict[str, bytes] = {}
        self._figs: dict[str, dict] = {}
        self._figs_raw: dict[str, bytes] = {}

    def paper_path(self, year: str) -> Path:
        return self.bank / year / "paper.xml"

    def root(self, year: str):
        if year not in self._roots:
            p = self.paper_path(year)
            if not p.is_file():
                raise PatchError(f"题库里没有 {year} 年：{p}")
            raw = p.read_bytes()
            self._raw[year] = raw
            self._roots[year] = etree.fromstring(raw, etree.XMLParser(remove_blank_text=False))
        return self._roots[year]

    def figures(self, year: str) -> dict:
        if year not in self._figs:
            p = self.bank / year / "figures.json"
            if not p.is_file():
                raise PatchError(f"{year} 年缺少 figures.json")
            raw = p.read_bytes()
            self._figs_raw[year] = raw
            self._figs[year] = json.loads(raw.decode("utf-8"))
        return self._figs[year]

    def question(self, year: str, no: str):
        for q in self.root(year).findall("items/question"):
            if q.get("no") == no:
                return q
        raise PatchError(f"{year} 年题库里没有第 {no} 题")

    def blank(self, year: str, no: str, blank_id: str):
        for b in self.question(year, no).findall("blank"):
            if b.get("id") == blank_id:
                return b
        raise PatchError(f"{year} 年第 {no} 题没有空 `{blank_id}`")

    def figure_entry(self, year: str, file: str) -> dict:
        for f in self.figures(year).get("figures") or []:
            if f.get("file") == file or f.get("id") == file:
                return f
        raise PatchError(f"{year} 年 figures.json 里没有图 `{file}`")

    def figure_entry_opt(self, year: str, file: str) -> dict | None:
        for f in self.figures(year).get("figures") or []:
            if f.get("file") == file or f.get("id") == file:
                return f
        return None

    def option(self, year: str, no: str, key: str):
        for o in self.question(year, no).findall("option"):
            if o.get("key") == key:
                return o
        raise PatchError(f"{year} 年第 {no} 题没有选项 {key}")

    def sub(self, year: str, no: str, sub_no: str):
        for s in self.question(year, no).findall("sub"):
            if s.get("no") == sub_no:
                return s
        raise PatchError(f"{year} 年第 {no} 题没有小问 {sub_no}")

    # ---- 读当前值
    def read(self, ed: dict) -> str:
        t = ed["target"]
        year, no, field = t["year"], t["question"], ed["field"]
        if field == "stem":
            return self.question(year, no).findtext("stem") or ""
        if field == "option":
            return self.option(year, no, t["option"]).text or ""
        if field == "sub":
            return self.sub(year, no, t["sub"]).text or ""
        if field in ("answer", "rule"):
            b = self.blank(year, no, t["blank"])
            return b.findtext(field) or ""
        if field == "figure":
            entry = self.figure_entry(year, t["figure"])
            sha = str(entry.get("sha256") or "")
            if sha:
                return sha
            p = self.bank / year / t["figure"]
            return sha256_file(p) if p.is_file() else ""
        entry = self.figure_entry_opt(year, t["figure"])
        if entry is None:
            # 答案图常常还没登记审计记录；文件在就允许补图注，当前值按空处理
            if (self.bank / year / t["figure"]).is_file():
                return ""
            raise PatchError(f"{year} 年没有这张图：{t['figure']}")
        return str(entry.get("caption") or "")

    def write_figure(self, ed: dict, media: dict[str, dict]) -> None:
        """把新图写到原路径，并把 figures.json 的 sha256 换成新的。"""
        t = ed["target"]
        name = ed["new"]
        m = media.get(name)
        if not m:
            raise PatchError(f"补丁引用的媒体不存在：{name}")
        raw = base64.b64decode(m["data"])
        got = hashlib.sha256(raw).hexdigest()
        if got != name.split(".")[0]:
            raise PatchError(f"媒体内容与文件名哈希不一致：{name}")
        path = self.bank / t["year"] / t["figure"]
        if not path.is_file():
            raise PatchError(f"题库里没有这张图：{path}")
        path.write_bytes(raw)
        self.figure_entry(t["year"], t["figure"])["sha256"] = got

    # ---- 写
    def write(self, ed: dict, value: str) -> None:
        t = ed["target"]
        year, no, field = t["year"], t["question"], ed["field"]
        if field == "stem":
            el = self.question(year, no).find("stem")
            if el is None:
                el = etree.SubElement(self.question(year, no), "stem")
            el.text = value
        elif field == "option":
            self.option(year, no, t["option"]).text = value
        elif field == "sub":
            self.sub(year, no, t["sub"]).text = value
        elif field in ("answer", "rule"):
            b = self.blank(year, no, t["blank"])
            el = b.find(field)
            if el is None:
                el = etree.SubElement(b, field)
            el.text = value
        else:
            entry = self.figure_entry_opt(year, t["figure"])
            if entry is None:
                p = self.bank / year / t["figure"]
                if not p.is_file():
                    raise PatchError(f"{year} 年没有这张图：{t['figure']}")
                entry = {
                    "id": Path(t["figure"]).stem,
                    "file": t["figure"],
                    "question": no,
                    "caption": value,
                    "sha256": sha256_file(p),
                    "kind": "answer",
                }
                self.figures(year).setdefault("figures", []).append(entry)
            else:
                entry["caption"] = value

    def touched_years(self) -> set[str]:
        return set(self._roots)

    def save(self) -> list[Path]:
        changed: list[Path] = []
        for year, root in self._roots.items():
            raw = self._raw[year]
            out = etree.tostring(root, xml_declaration=True, encoding="UTF-8", pretty_print=False)
            if b"\r\n" in raw:
                out = out.replace(b"\n", b"\r\n")
            out += raw[len(raw.rstrip()):]
            p = self.paper_path(year)
            if p.read_bytes() != out:
                p.write_bytes(out)
                changed.append(p)
        for year, obj in self._figs.items():
            if year not in self._figs_raw:
                continue
            raw = self._figs_raw[year]
            out = json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")
            tail = raw[len(raw.rstrip()):]
            out += tail
            p = self.bank / year / "figures.json"
            if p.read_bytes() != out:
                p.write_bytes(out)
                changed.append(p)
        return changed


# ---------------------------------------------------------------- 合并
def plan_patch(bank: Path, patch: dict) -> dict:
    """三方合并。返回 {apply, skip, conflict, errors}，不写盘。"""
    view = BankView(bank)
    out = {"apply": [], "skip": [], "conflict": [], "errors": []}
    for ed in patch["edits"]:
        try:
            current = view.read(ed)
        except PatchError as exc:
            out["errors"].append(str(exc))
            continue
        old, new = ed["old"], ed["new"]
        row = {"edit": ed, "current": current}
        if current == old:
            out["apply"].append(row)
        elif current == new:
            out["skip"].append({**row, "reason": "磁盘上已经是这个值"})
        else:
            out["conflict"].append({**row, "reason": "旧值与磁盘不一致"})
    return out


def apply_plan(bank: Path, plan: dict, media: list[dict] | None = None) -> list[Path]:
    """按 plan 里的 apply 动作写盘，返回改动文件。"""
    view = BankView(bank)
    media_map = {m["name"]: m for m in (media or [])}
    for row in plan["apply"]:
        ed = row["edit"]
        if ed["field"] == "figure":
            view.write_figure(ed, media_map)
        else:
            view.write(ed, ed["new"])
    return view.save()


def describe(ed: dict) -> str:
    t = ed["target"]
    field = ed["field"]
    if field in ("caption", "figure"):
        what = "图注" if field == "caption" else "图"
        where = f"{t['year']} 第 {t['question']} 题 {t['figure']} {what}"
    elif field == "stem":
        where = f"{t['year']} 第 {t['question']} 题 题干"
    elif field == "option":
        where = f"{t['year']} 第 {t['question']} 题 选项 {t['option']}"
    elif field == "sub":
        where = f"{t['year']} 第 {t['question']} 题 小问（{t['sub']}）"
    else:
        where = f"{t['year']} 第 {t['question']} 题 {t['blank']} {field}"
    return where


def brief(value: str, limit: int = 60) -> str:
    value = value.replace("\n", " ")
    return value if len(value) <= limit else value[:limit] + "…"
