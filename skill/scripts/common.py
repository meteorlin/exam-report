"""公共工具：路径、日志、计时、资源采样、文本与公式处理。

设计约束：
- 只读用户给定输入与本轮 run；路径由参数或 `EXAM_PROJECT_ROOT` 决定，不假设固定数据目录。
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
RUNS_DIR = PROJECT_ROOT / "runs"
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


def find_run_dir(arg: str | None) -> Path:
    if arg:
        p = Path(arg)
        if p.is_absolute():
            return p
        cwd_p = Path.cwd() / p
        if cwd_p.exists():
            return cwd_p
        return PROJECT_ROOT / p
    if os.environ.get("EXAM_RUN_DIR"):
        return Path(os.environ["EXAM_RUN_DIR"])
    candidates = sorted([p for p in RUNS_DIR.glob("*") if p.is_dir()])
    if not candidates:
        raise SystemExit("找不到运行目录，请用 --run 指定")
    return candidates[-1]


def iter_images(root: Path):
    """只枚举图片；答题卡目录里的非图片文件不参与识别。"""
    exts = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
    return sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in exts)


def require(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"[检查失败] {msg}")


if __name__ == "__main__":
    print(json.dumps({
        "skill_dir": str(SKILL_DIR),
        "project_root": str(PROJECT_ROOT),
        "schema_dir": str(SCHEMA_DIR),
        "python": sys.version,
    }, ensure_ascii=False, indent=2))
