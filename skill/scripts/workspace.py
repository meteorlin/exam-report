"""工作区：skill 的固定产物目录，替代按时间戳的临时运行目录。

工作区是用户交付时的唯一落点，跨批次长期保留。结构固定，位置由参数或环境变量
决定，不随某一次执行变化：

```text
<工作区>/
  workspace.json          工作区登记：版本、创建时间、题库/知识点/批次位置、引擎
  00-preflight.json       本次执行的确认清单（pending / confirmed）
  题库/<年份>/             抽取出来的题目，跨年累加
    paper.xml figures.json source.json figures/
  知识点/                 总结出来的知识点
    knowledge.json        考点 → 题目、失分、错因模式的索引
    <知识板块>.md          每个板块一份摘要
  批次/<卷面标识>/         一份卷子一个批次：01-paper、02-scan…05-report、work
```

路径优先级：显式参数 > 环境变量 > 工作区默认值。

    EXAM_WORKSPACE   工作区根目录，默认 <项目根>/工作区
    EXAM_BANK        题库目录，默认 <工作区>/题库
    EXAM_BATCH       默认批次目录（不给 --batch 时使用）

只依赖标准库，供 help/preflight 等脚本在未装 numpy 的主环境里调用。
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
WORKSPACE_NAME = "工作区"
BANK_NAME = "题库"
KNOWLEDGE_NAME = "知识点"
PAPERS_NAME = "试卷"
BATCHES_NAME = "批次"
TOPICS_NAME = "考点枚举表.csv"
INDEX_NAME = "索引.md"
META_NAME = "workspace.json"
PREFLIGHT_NAME = "00-preflight.json"
LEGACY_BANK_NAME = "题库"


def project_root() -> Path:
    """找项目根：优先带 data/、工作区/ 或 .git 的目录，找不到就用 skill 的父目录。"""
    for p in (SKILL_DIR, *SKILL_DIR.parents):
        if (p / "data").is_dir() or (p / WORKSPACE_NAME).is_dir() or (p / ".git").exists():
            return p
    return SKILL_DIR.parent


PROJECT_ROOT = project_root()


def root() -> Path:
    override = os.environ.get("EXAM_WORKSPACE")
    return Path(override).resolve() if override else (PROJECT_ROOT / WORKSPACE_NAME).resolve()


def meta_path(base: Path | None = None) -> Path:
    return (base or root()) / META_NAME


def bank_dir(base: Path | None = None) -> Path:
    return (base or root()) / BANK_NAME


def knowledge_dir(base: Path | None = None) -> Path:
    return (base or root()) / KNOWLEDGE_NAME


def batches_dir(base: Path | None = None) -> Path:
    return (base or root()) / BATCHES_NAME


def papers_dir(base: Path | None = None) -> Path:
    """卷面资产目录：一份卷子一份，跨班复用。"""
    return (base or root()) / PAPERS_NAME


def paper_dir(paper_id: str, base: Path | None = None) -> Path:
    return papers_dir(base) / slug(paper_id, "卷面")


def list_papers(base: Path | None = None) -> list[Path]:
    d = papers_dir(base)
    if not d.is_dir():
        return []
    return sorted(p for p in d.iterdir() if p.is_dir() and not p.name.startswith((".", "_")))


def topics_path(base: Path | None = None) -> Path:
    """考点枚举表：工作区里长期维护的知识点清单，只增不改。"""
    return knowledge_dir(base) / TOPICS_NAME


def index_path(base: Path | None = None) -> Path:
    """工作区索引：卷面、批次、学生与报告的审计入口。"""
    return (base or root()) / INDEX_NAME


def split_batch_name(name: str) -> tuple[str, str]:
    """批次名拆成（卷面标识, 班级/批次标签）。约定 `<卷面标识>__<班级>`。"""
    s = str(name or "")
    if "__" in s:
        paper, _, klass = s.partition("__")
        return paper, klass
    return s, ""


def paper_id_of_batch(name: str) -> str:
    return split_batch_name(name)[0]


def default_batch_name_for(paper_id: str, klass: str = "") -> str:
    """同一份卷子换一个班时，批次名用 `<卷面标识>__<班级>`，不复用上一班的产物。"""
    paper = slug(paper_id, "本次试卷")
    k = slug(klass, "") if klass else ""
    return f"{paper}__{k}" if k else paper


def preflight_path(base: Path | None = None) -> Path:
    return (base or root()) / PREFLIGHT_NAME


def slug(text: str, fallback: str = "批次") -> str:
    """把卷面标识变成可当目录名的短名：保留中日韩与字母数字，其余压成 '-'。"""
    s = str(text or "").strip()
    s = re.sub(r"[\s\u3000]+", "", s)
    s = re.sub(r"[\\/:*?\"<>|\x00-\x1f]", "-", s)
    s = s.replace("..", "-").strip(".-")
    if not s:
        return fallback
    return s[:60]


def default_batch_name(source: Path | str) -> str:
    """由试卷源名推出批次名：去掉扩展名，压掉多余间隔。"""
    p = Path(str(source))
    return slug(p.stem, fallback="本次试卷")


BATCH_MARKERS = ("00-manifest.json", "00-preflight.json", "00-run.log")


def list_batches(base: Path | None = None) -> list[Path]:
    """批次目录：只认带批次标记文件的目录。

    以前任何子目录都当批次，`批次/工作区/知识点/` 这种被脚本误写的目录会混进批次列表，
    再被知识点统计当成一个空批次算进去。没有标记文件的目录一律不算批次。
    """
    d = batches_dir(base)
    if not d.is_dir():
        return []
    return sorted(p for p in d.iterdir()
                  if p.is_dir() and not p.name.startswith((".", "_"))
                  and any((p / m).is_file() for m in BATCH_MARKERS))


def latest_batch(base: Path | None = None) -> Path | None:
    """最近改动的批次：优先看 00-run.log 的修改时间，再退回目录本身。"""
    cands = list_batches(base)
    if not cands:
        return None

    def mtime(p: Path) -> float:
        log = p / "00-run.log"
        try:
            return (log if log.is_file() else p).stat().st_mtime
        except OSError:
            return 0.0

    return max(cands, key=mtime)


def batch_dir(name: str, base: Path | None = None) -> Path:
    """批次目录：给了名字就用它，否则用 EXAM_BATCH 或唯一/最近批次。"""
    b = batches_dir(base)
    if name:
        p = Path(name)
        return p if p.is_absolute() else (b / slug(str(name)))
    env = os.environ.get("EXAM_BATCH")
    if env:
        p = Path(env)
        return p if p.is_absolute() else (b / slug(str(env)))
    cands = list_batches(base)
    if len(cands) == 1:
        return cands[0]
    if not cands:
        raise SystemExit(
            f"工作区里还没有批次：{b}\n"
            "先按 preflight.py 与用户确认输入，再用 ingest.py --batch <卷面标识> 建批次")
    names = "、".join(p.name for p in cands[-5:])
    raise SystemExit(f"工作区里有 {len(cands)} 个批次（{names}），请用 --batch <名称> 指定")


def read_meta(base: Path | None = None) -> dict:
    p = meta_path(base)
    if not p.is_file():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 登记坏了按未登记处理
        return {}


def write_meta(data: dict, base: Path | None = None) -> Path:
    p = meta_path(base)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def ensure_layout(base: Path | None = None) -> dict:
    """建齐题库/知识点/试卷/批次四级目录，并登记工作区；已有登记不覆盖创建时间。"""
    base = (base or root()).resolve()
    for d in (bank_dir(base), knowledge_dir(base), papers_dir(base), batches_dir(base)):
        d.mkdir(parents=True, exist_ok=True)
    meta = read_meta(base)
    meta.setdefault("version", 1)
    meta.setdefault("created_at", now_iso())
    meta["updated_at"] = now_iso()
    meta["root"] = str(base)
    meta["bank"] = BANK_NAME
    meta["knowledge"] = KNOWLEDGE_NAME
    meta["papers"] = PAPERS_NAME
    meta["batches"] = BATCHES_NAME
    write_meta(meta, base)
    return meta


def resolve_bank(explicit: str | Path | None = None,
                 base: Path | None = None) -> Path | None:
    """题库目录：显式参数 > EXAM_BANK > 工作区题库 > 项目根旧题库。"""
    for cand in (explicit, os.environ.get("EXAM_BANK"), bank_dir(base),
                 PROJECT_ROOT / LEGACY_BANK_NAME):
        if not cand:
            continue
        p = Path(cand)
        if not p.is_absolute():
            p = (Path.cwd() / p).resolve()
        if p.is_dir():
            return p
    return None


def bank_years(bank: Path | None) -> list[str]:
    if not bank or not Path(bank).is_dir():
        return []
    return sorted(p.parent.name for p in Path(bank).glob("*/paper.xml"))


def describe(base: Path | None = None) -> dict:
    """给 help/preflight 用的一句话状态：工作区、题库年份、卷面、知识点表、批次数。"""
    base = (base or root()).resolve()
    bank = resolve_bank(None, base)
    papers = [p.name for p in list_papers(base)]
    return {
        "root": str(base),
        "exists": base.is_dir(),
        "bank": str(bank) if bank else "",
        "bank_years": bank_years(bank),
        "papers": papers,
        "topics": str(topics_path(base)) if topics_path(base).is_file() else "",
        "knowledge": (knowledge_dir(base) / "knowledge.json").is_file(),
        "index": index_path(base).is_file(),
        "batches": [p.name for p in list_batches(base)],
        "latest": (latest_batch(base).name if latest_batch(base) else ""),
    }


if __name__ == "__main__":
    print(json.dumps(describe(), ensure_ascii=False, indent=2))
