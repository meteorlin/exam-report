"""公共工具：路径、日志、计时、资源采样、文本与公式处理。

设计约束：
- 只读用户给定输入；产物只写工作区（默认 `<项目根>/工作区`，`EXAM_WORKSPACE` 可改），
  一个批次一份卷子，批次目录按卷面标识命名，不带时间戳。
- 计时用单调时钟；内存/CPU 按秒采样，记录峰值与平均值。
- 公式用轻量标记存储：X^{2}、A_2、10^{-2.89}，渲染时转 <sup>/<sub>。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import hashlib
import json
import os
import re
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL_DIR / "scripts"))
import workspace as ws  # noqa: E402  只依赖标准库

# ---- 题干「有没有图」的判据（跨学科）----------------------------------------
# 只收各科通用的「图/表指代」说法：只要题干这么写，作答就依赖一张图或一张表。
# 某学科的名物（物理/化学的装置、电路，地理的地图，历史的漫画……）不算「图/表指代」，
# 单独放进 FIGURE_NOUN：命中只提示复核、不阻断，免得把某一科卷面的用词写死成所有学科的规则。
FIG_HINT = re.compile(
    r"如图|下图|上图|如图所示|图中|示意"
    r"|图像|图象|图形|图表|插图|附图"
    r"|图\s*[0-9一二三四五六七八九十]+|图\s*[A-Za-z甲乙丙丁]"
    r"|图(?=[^\w]|$)"          # 「操作编号图：a…」「见图。」这种，图字后面直接断句或标点
    r"|表格|下表|上表|表\s*[0-9]+")
FIGURE_NOUN = re.compile(r"装置|仪器|电路|曲线|坐标|地图|漫画|流程图|结构图|截图|照片")

# ---- 数值读数的口径 --------------------------------------------------------
# 题干出现左侧的词时，学生作答的纯数值读数必须落在区间内；越界就是读错了（小数点、
# 多写一位最常见）。只收有明确定义的通用量；某学科自己的合理范围不要硬编码进来。
READING_RANGES = (
    ("pH", re.compile(r"pH"), 0.0, 14.0),
    ("概率", re.compile(r"概率"), 0.0, 1.0),
    ("百分数", re.compile(r"百分|产率|转化率|选择性|得分率|正确率"), 0.0, 100.0),
)


def _default_root() -> Path:
    """优先取带 data/ 的目录：skill 自己，或 skill 的父目录。"""
    for p in (SKILL_DIR, SKILL_DIR.parent):
        if (p / "data").is_dir():
            return p
    return SKILL_DIR.parent


def _env(name: str, default):
    return os.environ.get(name) or default


PROJECT_ROOT = Path(_env("EXAM_PROJECT_ROOT", _default_root())).resolve()
# schema 随 skill 目录传播，不再依赖项目根；可用 EXAM_SCHEMA_DIR 覆盖。
SCHEMA_DIR = Path(_env("EXAM_SCHEMA_DIR", SKILL_DIR / "schema")).resolve()
# 工作区：固定产物目录（题库、学科、批次）；批次等价于旧的“一次运行”。
WORKSPACE_DIR = ws.root()
BATCHES_DIR = ws.batches_dir()
# 默认数据目录：skill 所在文件夹的根目录下的 data/；可用 EXAM_DATA_DIR 覆盖。
DATA_DIR = Path(_env("EXAM_DATA_DIR", PROJECT_ROOT / "data")).resolve()


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def read_json(path: Path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def log(run_dir: Path, message: str) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    line = f"{now_iso()} {message}"
    with open(run_dir / "00-run.log", "a", encoding="utf-8") as f:
        f.write(line + "\n")
    print(line)


# ---------------------------------------------------------------- 资源采样
class _PMC(ctypes.Structure):
    _fields_ = [
        ("cb", wt.DWORD),
        ("PageFaultCount", wt.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


_K32 = None


def _k32():
    global _K32
    if _K32 is None:
        lib = ctypes.WinDLL("kernel32", use_last_error=True)
        lib.GetCurrentProcess.restype = wt.HANDLE
        lib.K32GetProcessMemoryInfo.argtypes = [wt.HANDLE, ctypes.POINTER(_PMC), wt.DWORD]
        lib.K32GetProcessMemoryInfo.restype = wt.BOOL
        lib.GetProcessTimes.argtypes = [wt.HANDLE, ctypes.POINTER(wt.FILETIME),
                                        ctypes.POINTER(wt.FILETIME),
                                        ctypes.POINTER(wt.FILETIME),
                                        ctypes.POINTER(wt.FILETIME)]
        lib.GetProcessTimes.restype = wt.BOOL
        _K32 = lib
    return _K32


def _mem_mb() -> float:
    try:
        lib = _k32()
        pmc = _PMC()
        pmc.cb = ctypes.sizeof(pmc)
        handle = lib.GetCurrentProcess()
        ok = lib.K32GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb)
        if ok:
            return pmc.WorkingSetSize / (1024 * 1024)
    except Exception:
        pass
    return 0.0


def _cpu_seconds() -> float:
    try:
        lib = _k32()
        handle = lib.GetCurrentProcess()
        creation, exit_, kernel, user = (wt.FILETIME() for _ in range(4))
        ok = lib.GetProcessTimes(
            handle, ctypes.byref(creation), ctypes.byref(exit_),
            ctypes.byref(kernel), ctypes.byref(user))
        if ok:
            def to_int(ft):
                return (ft.dwHighDateTime << 32) + ft.dwLowDateTime
            return (to_int(kernel) + to_int(user)) / 1e7
    except Exception:
        pass
    return 0.0


class ResourceSampler:
    """按秒采样当前进程的工作集与 CPU 时间，得到峰值内存与平均 CPU 百分比。"""

    def __init__(self, interval: float = 1.0):
        self.interval = interval
        self.peak_mb = 0.0
        self.samples = 0
        self.cpu_start = 0.0
        self.t_start = 0.0
        self._stop = threading.Event()
        self._thread = None
        try:
            self.ncpu = os.cpu_count() or 1
        except Exception:
            self.ncpu = 1

    def _loop(self):
        while not self._stop.wait(self.interval):
            self.peak_mb = max(self.peak_mb, _mem_mb())
            self.samples += 1

    def start(self):
        self.cpu_start = _cpu_seconds()
        self.t_start = time.monotonic()
        self.peak_mb = _mem_mb()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> dict:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        elapsed = max(1e-6, time.monotonic() - self.t_start)
        cpu_delta = max(0.0, _cpu_seconds() - self.cpu_start)
        avg_cpu = cpu_delta / elapsed / self.ncpu * 100.0
        return {
            "peak_mem_mb": round(self.peak_mb, 1),
            "avg_cpu_percent": round(avg_cpu, 1),
            "elapsed_s": round(elapsed, 3),
            "samples": self.samples,
            "ncpu": self.ncpu,
        }


@contextmanager
def stage(run_dir: Path, name: str, metrics: dict | None = None):
    """阶段入口/出口各打一次点，写 00-run.log，并把耗时与资源并入 metrics。"""
    sampler = ResourceSampler()
    sampler.start()
    t0 = time.monotonic()
    log(run_dir, f"[stage] {name} start")
    info = {"stage": name, "start": now_iso()}
    try:
        yield info
    finally:
        elapsed = time.monotonic() - t0
        res = sampler.stop()
        info.update(res)
        info["elapsed_s"] = round(elapsed, 3)
        info["end"] = now_iso()
        log(run_dir,
            f"[stage] {name} end elapsed={elapsed:.2f}s peak_mem={res['peak_mem_mb']}MB "
            f"avg_cpu={res['avg_cpu_percent']}%")
        if metrics is not None:
            metrics.setdefault("stages", []).append(info)
            write_json(run_dir / "00-metrics.json", metrics)


# ---------------------------------------------------------------- 文本与公式
def escape_html(s: str) -> str:
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
             .replace('"', "&quot;"))


_SUP = re.compile(r"\^\{([^{}]*)\}|\^([0-9+\-]+)")
_SUB = re.compile(r"(?<!_)_\{([^{}]*)\}|(?<!_)_([0-9]+)|(?<!_)_([A-Za-z\u4e00-\u9fff](?![a-z_]))")


def formula_html(s: str) -> str:
    """把 X^{2+} / A_2 / 10^{-2.89} 转成 <sup>/<sub>，其余转义。

    顺带清掉 LaTeX 同位素写法留下的空组：`{}^{18}_{8}O` 里的 `{}` 不是内容，
    不改掉会在报告里印成 `{}188O`。
    """
    out = escape_html(s)
    out = out.replace("{}", "")
    out = _SUP.sub(lambda m: f"<sup>{m.group(1) if m.group(1) is not None else m.group(2)}</sup>", out)
    out = _SUB.sub(lambda m: "<sub>" + next(g for g in (m.group(1), m.group(2), m.group(3)) if g is not None) + "</sub>", out)
    return out


def norm_text(s: str) -> str:
    """一致率比对用：去掉空白与全部标点，只比实质字符和符号。

    句号、逗号、括号、引号、分号、冒号、问号、叹号、中英文点号都不参与比对；
    = + - → ← ↑ ↓ 保留，因为它们是公式/表达式的实质内容。
    """
    s = s.replace("\u3000", " ")
    s = re.sub(r"\s+", "", s)
    table = str.maketrans({
        "０": "0", "１": "1", "２": "2", "３": "3", "４": "4",
        "５": "5", "６": "6", "７": "7", "８": "8", "９": "9",
    })
    s = s.translate(table)
    s = re.sub(r"[，。、；：！？（）()【】\[\]“”‘’《》〈〉,.;:!?]", "", s)
    return s.lower()


def parse_bbox(s: str) -> tuple[int, int, int, int]:
    parts = [int(x) for x in s.split()]
    if len(parts) != 4:
        raise ValueError(f"bbox 必须是 4 个整数: {s}")
    x, y, w, h = parts
    if w <= 0 or h <= 0:
        raise ValueError(f"bbox 宽高必须为正: {s}")
    return x, y, w, h


def find_batch_dir(arg: str | None) -> Path:
    """把 --batch 参数解析成批次目录。

    接受绝对路径、相对当前目录的路径、相对项目根的路径，也接受工作区里的批次名。
    不给参数时按 EXAM_BATCH > 工作区里唯一的批次 > 最近改动的批次（有多个则要求指定）。
    """
    if arg:
        p = Path(arg)
        if p.is_absolute():
            return p
        cwd_p = Path.cwd() / p
        if cwd_p.exists():
            return cwd_p
        for cand in (PROJECT_ROOT / p, BATCHES_DIR / p, BATCHES_DIR / ws.slug(str(p))):
            if cand.exists():
                return cand
        if "/" not in str(arg) and "\\" not in str(arg):
            names = "、".join(b.name for b in ws.list_batches()[-5:]) or "无"
            raise SystemExit(f"工作区里没有批次「{arg}」；现有批次：{names}")
        return PROJECT_ROOT / p
    return ws.batch_dir(None)


def iter_images(root: Path):
    """只枚举图片；答题卡目录里的非图片文件不参与识别。"""
    exts = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
    return sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in exts)


def require(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"[检查失败] {msg}")


# ---------------------------------------------------------------- 考点枚举表
# 用户给的表放哪都行：显式参数 > EXAM_TOPICS > 学科目录 > 批次内 00-topics.json 登记 > 旧版目录/项目根同名 CSV。
# 都不给时 topic 就写知识板块/编号，页面只显示编号，verify_pack 会把「同一聚类同一板块」标为跳过。
def looks_like_topics(path: Path) -> bool:
    """带「编号」列、且带「名称」或「上级考点」列的 CSV 才当考点枚举表。"""
    try:
        head = Path(path).read_text(encoding="utf-8-sig", errors="ignore")[:300]
    except Exception:  # noqa: BLE001
        return False
    return "编号" in head and ("名称" in head or "上级考点" in head)


def resolve_topics(explicit: str | Path | None = None,
                   run_dir: Path | None = None,
                   extra_dirs: tuple[Path, ...] = (),
                   subject: str = "") -> Path | None:
    """按顺序找考点枚举表，找不到返回 None（不是错误）。"""
    cands: list[Path] = []
    if explicit:
        cands.append(Path(explicit))
    env = os.environ.get("EXAM_TOPICS")
    if env:
        cands.append(Path(env))
    # 学科目录维护的考点枚举表优先于旧版知识点目录与项目根的散放 CSV
    current = ws.topics_path(subject, WORKSPACE_DIR)
    cands.append(current)
    if run_dir:
        reg = Path(run_dir) / "00-topics.json"
        if reg.is_file():
            try:
                data = json.loads(reg.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                data = {}
            rel = str((data or {}).get("path") or "").strip()
            if rel:
                p = Path(rel)
                cands.append(p if p.is_absolute() else PROJECT_ROOT / p)
                cands.append(Path(run_dir) / rel)
        cands.append(Path(run_dir) / "考点枚举表.csv")
        cands.append(Path(run_dir) / "01-paper" / "考点枚举表.csv")
    for d in extra_dirs:
        cands.append(Path(d) / "考点枚举表.csv")
        cands.append(Path(d) / "topics.csv")
    for c in cands:
        if c.is_file() and looks_like_topics(c):
            return c.resolve()
    # 当前学科没有表时，工作区里只有一张表就用它（多学科时交给调用方显式指定）
    existing = [ws.topics_path(s, WORKSPACE_DIR) for s in ws.list_subjects(WORKSPACE_DIR)]
    existing = [p for p in existing if p.is_file() and looks_like_topics(p)]
    if len(existing) == 1:
        return existing[0].resolve()
    # 旧版 工作区/知识点/ 里的表（尚未迁移）
    legacy = ws.legacy_topics_path(WORKSPACE_DIR)
    if legacy.is_file() and looks_like_topics(legacy):
        return legacy.resolve()
    # 工作区与项目根：有同名文件就用；否则只在「唯一一个像考点表的 CSV」时猜
    for base in (WORKSPACE_DIR, PROJECT_ROOT):
        named = base / "考点枚举表.csv"
        if named.is_file() and looks_like_topics(named):
            return named.resolve()
        root_csv = [c for c in sorted(base.glob("*.csv"))
                    if c.is_file() and looks_like_topics(c)]
        if len(root_csv) == 1:
            return root_csv[0].resolve()
    return None


def load_topic_table(path: str | Path | None) -> dict[str, dict]:
    """读考点枚举表：编号 → {name, parent}。path 为 None 或读失败返回空表。"""
    if not path:
        return {}
    import csv
    out: dict[str, dict] = {}
    try:
        with open(path, encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                key = (row.get("编号") or "").strip()
                if key:
                    out[key] = {"name": (row.get("名称") or "").strip(),
                                "parent": (row.get("上级考点") or "").strip()}
    except Exception:  # noqa: BLE001
        return {}
    return out


if __name__ == "__main__":
    print(json.dumps({
        "skill_dir": str(SKILL_DIR),
        "project_root": str(PROJECT_ROOT),
        "schema_dir": str(SCHEMA_DIR),
        "python": sys.version,
    }, ensure_ascii=False, indent=2))
