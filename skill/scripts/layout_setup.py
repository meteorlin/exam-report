"""首次加载 skill 时，把版面分析引擎部署到项目根下的固定目录。

固定目录（默认 `<项目根>/.exam-layout/mineru/`，可用 `EXAM_LAYOUT_HOME` 覆盖）：

```text
.exam-layout/mineru/
  venv/                                   # 只装版面检测需要的依赖
  models/MinerU-4_models_onnx/Layout/PP-DocLayoutV2/inference.onnx
  config.json                             # 部署记录：版本、路径、时间、包源
```

目录在 skill 之外，skill 保持轻量；同一项目只部署一次，换项目重新跑一次即可。
需要多项目共用时，把 `EXAM_LAYOUT_HOME` 指到一个可写目录。

用法：

```bash
# 首次部署：自动选最快的包源，装版面检测最小依赖，再下 Layout 权重（约 204MB）
python skill/scripts/layout_setup.py

# 指定包源，可重复，按给定顺序优先尝试
python skill/scripts/layout_setup.py --index https://repo.huaweicloud.com/repository/pypi/simple

# 已有本地环境时离线部署
python skill/scripts/layout_setup.py --seed work1

# 只检查，不部署；就绪退出码 0，未就绪 3
python skill/scripts/layout_setup.py --check

# 强制重装 venv 或重下模型
python skill/scripts/layout_setup.py --force-venv
python skill/scripts/layout_setup.py --force-model
```

部署策略（2026-11-11 起）：

1. 默认只装版面检测真正用到的依赖：`mineru` 本体加 numpy/Pillow/lxml/onnxruntime/
   docvortex/python-docx 这一串，用 `--no-deps` 跳过依赖求解。完整 `mineru` 的依赖树含 gradio、
   llama-cpp、需现场构建的 jieba 源码包，pip 会在版本回溯上空转十几分钟，
   而版面检测一次都用不到。
2. 包源先探测后使用：对候选镜像各取一小段，按实测带宽排序，最快者优先；
   某个源失败自动换下一个。默认候选为华为云、阿里云、清华、PyPI 官方。
3. venv 里的包缺了先补装，不整目录重建；只有解释器本身坏了才重建。
4. 权重下载支持断点续传，中断后再跑不会从零开始。

`--seed` 指向一个已有 MinerU 工作目录（含 `.venv-mineru/` 与
`mineru_home/models/MinerU-4_models_onnx/Layout/`）时，直接复制 venv 与权重，
不联网。venv 复制后仍指向本机同一个基础 Python，换机时不要带 venv，只带权重。

全程 CPU：推理时强制 `MINERU_MODEL_ONNX_DEVICE=cpu` 并清空 `CUDA_VISIBLE_DEVICES`。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import layout_paths as lp  # noqa: E402

# pip 默认在每次命令结束时访问 pypi.org 做版本自检。国内网络下这个域名常常连不通，
# 每个 pip 调用会空等几分钟（表现为「安装完了但进程不退」）。以下开关对全部子进程生效。
os.environ.setdefault("PIP_DISABLE_PIP_VERSION_CHECK", "1")
os.environ.setdefault("PIP_NO_INPUT", "1")
os.environ.setdefault("PIP_PROGRESS_BAR", "off")
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

MODEL_REPO = "OpenDataLab/MinerU-4_models_onnx"
MODEL_FILES = ("inference.yml", "inference.onnx")

DEFAULT_INDEX = "https://repo.huaweicloud.com/repository/pypi/simple"
FALLBACK_INDEXES = (
    "https://mirrors.aliyun.com/pypi/simple",
    "https://pypi.tuna.tsinghua.edu.cn/simple",
    "https://pypi.org/simple",
)

# 版面检测（PP-DocLayoutV2 ONNX）实际 import 到的包，装这些就够跑推理。
MINIMAL_PKGS = ("numpy", "pillow", "lxml", "pyyaml", "loguru", "tqdm",
                "onnxruntime", "docvortex", "python-docx")
# 上面这些包的运行期依赖，体量都小，允许 pip 正常求解。
# 只用版面推理时，requests/httpx/shapely/pyclipper/ftfy/pypdfium2 并不参与 import，
# 实测删掉后模型构造与推理都正常，放在 LEGACY_EXTRA 里作兜底。
MINIMAL_EXTRA = ("pydantic", "win32-setctime", "filelock", "packaging")
LEGACY_EXTRA = ("requests", "httpx", "shapely", "pyclipper", "ftfy", "pypdfium2")

IMPORT_PROBE = ("import mineru, numpy, PIL, lxml, onnxruntime\n"
                "from mineru.model.layout.pp_doclayout_v2_onnx import "
                "PPDocLayoutV2LayoutModelONNX\n"
                "print('ok')\n")


def log(msg: str) -> None:
    print(f"[layout] {msg}", flush=True)


# ---------------------------------------------------------------- 包源
def candidate_indexes(extra: list[str] | None = None) -> list[str]:
    """候选包源：命令行 > 环境变量 > 内置候选，去重保序。"""
    items: list[str] = list(extra or [])
    env = os.environ.get("EXAM_PIP_INDEX")
    if env:
        items.append(env)
    items.append(DEFAULT_INDEX)
    items.extend(FALLBACK_INDEXES)
    seen: set[str] = set()
    out: list[str] = []
    for it in items:
        key = it.rstrip("/")
        if key and key not in seen:
            seen.add(key)
            out.append(key)
    return out


def probe_index(url: str, seconds: float = 1.5, timeout: float = 8.0) -> float:
    """取该源一小段索引页，返回字节/秒；失败返回 0。用主解释器的 OpenSSL 出网。"""
    t0 = time.time()
    got = 0
    try:
        req = urllib.request.Request(url.rstrip("/") + "/pip/",
                                     headers={"User-Agent": "pip/24.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            deadline = t0 + seconds
            while time.time() < deadline:
                chunk = resp.read(65536)
                if not chunk:
                    break
                got += len(chunk)
    except Exception:  # noqa: BLE001
        return 0.0
    return got / max(1e-6, time.time() - t0)


def ranked_indexes(indexes: list[str]) -> list[str]:
    """按实测带宽排序；全都不通时保留原顺序，交给 pip 自己报错。"""
    scored = []
    for url in indexes:
        score = probe_index(url)
        scored.append((score, url))
        log(f"包源 {url} {'不可达' if score <= 0 else f'{score / 1024 / 1024:.2f} MB/s'}")
    if not any(s > 0 for s, _ in scored):
        return indexes
    scored.sort(key=lambda x: x[0], reverse=True)
    return [u for s, u in scored if s > 0] + [u for s, u in scored if s <= 0]


def run(cmd: list[str], timeout: int | None = None) -> int:
    log("$ " + " ".join(str(c) for c in cmd))
    try:
        return subprocess.run([str(c) for c in cmd], timeout=timeout).returncode
    except subprocess.TimeoutExpired:
        log("命令超时")
        return 124


# ---------------------------------------------------------------- 环境自检
def check_imports(py: Path, code: str, timeout: int = 180) -> bool:
    if not py.is_file():
        return False
    try:
        proc = subprocess.run([str(py), "-c", code], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
        return proc.returncode == 0 and "ok" in (proc.stdout or "")
    except Exception:  # noqa: BLE001
        return False


def python_ok(py: Path) -> bool:
    """基础可用性：mineru 与图像依赖能 import，供建 venv 时判重。"""
    return check_imports(py, "import mineru,numpy,PIL,lxml;print('ok')", timeout=120)


def engine_ok(py: Path) -> bool:
    """真正能用的判据：版面模型类能 import（连带 docvortex/pydantic/onnxruntime）。"""
    return check_imports(py, IMPORT_PROBE, timeout=180)


# ---------------------------------------------------------------- 安装
def pip_install(py: Path, args: list[str], indexes: list[str]) -> bool:
    """按顺序换源安装，第一个成功的源即返回。"""
    for idx in indexes:
        code = run([str(py), "-m", "pip", "install", *args, "-i", idx,
                    "--timeout", "20", "--retries", "1", "--progress-bar", "off",
                    "--prefer-binary"])
        if code == 0:
            return True
        log(f"包源 {idx} 安装失败（退出码 {code}），换下一个")
    return False


def install_minimal(py: Path, indexes: list[str], wheel: str | None) -> bool:
    """只装版面检测需要的包：mineru --no-deps 加最小运行集。

    不做「装不下就上完整 mineru」的兜底：完整依赖树会触发 pip 版本回溯，
    十几分钟都可能装不完，而版面检测一个都用不到。真缺模块时报错并给出手工命令。
    """
    base = [wheel] if wheel else ["mineru>=4.0,<5"]
    ok = pip_install(py, ["--no-deps", *base, *MINIMAL_PKGS], indexes)
    if not ok:
        return False
    extra = [p for p in MINIMAL_EXTRA if p != "win32-setctime" or os.name == "nt"]
    pip_install(py, list(extra), indexes)
    if engine_ok(py):
        return True
    log("最小集仍缺模块，补装通用依赖")
    pip_install(py, list(LEGACY_EXTRA), indexes)
    return engine_ok(py)


def make_venv(root: Path, base_python: str | None) -> Path:
    base = base_python or sys.executable
    log(f"创建 venv: {base} -> {lp.venv_dir(root)}")
    lp.venv_dir(root).parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run([base, "-m", "venv", str(lp.venv_dir(root))],
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace")
    if proc.returncode != 0:
        raise SystemExit(f"创建 venv 失败：{proc.stderr}")
    py = lp.venv_python(root)
    if not py.is_file():
        raise SystemExit(f"创建 venv 后仍找不到解释器: {py}")
    return py


def copy_venv(src: Path, root: Path) -> Path:
    dst = lp.venv_dir(root)
    if dst.exists():
        shutil.rmtree(dst, ignore_errors=True)
    log(f"复制 venv: {src} -> {dst}（约 700MB，稍等）")
    shutil.copytree(src, dst, dirs_exist_ok=True)
    py = lp.venv_python(root)
    if not python_ok(py):
        raise SystemExit(f"复制后的 venv 无法 import mineru: {py}\n"
                         f"venv 只能在同一台机器/同一基础 Python 上复制；换机请用联网部署。")
    return py


def find_seed_venv(seed: Path) -> Path | None:
    if (seed / "Scripts" / "python.exe").is_file():
        return seed
    if (seed / "bin" / "python").is_file():
        return seed
    for cand in (seed / ".venv-mineru", seed / "venv", seed / ".venv"):
        if (cand / "Scripts" / "python.exe").is_file() or (cand / "bin" / "python").is_file():
            return cand
    return None


def find_seed_models(seed: Path) -> Path | None:
    for cand in (
        seed,
        seed / "mineru_home" / "models" / "MinerU-4_models_onnx",
        seed / "models" / "MinerU-4_models_onnx",
        seed / "mineru_home" / "models",
        seed / "models",
    ):
        target = cand / "Layout" / "PP-DocLayoutV2" / lp.MODEL_FILE
        if target.is_file() and target.stat().st_size >= lp.MODEL_MIN_BYTES:
            return cand / "Layout" / "PP-DocLayoutV2"
    if seed.name == "PP-DocLayoutV2" and (seed / lp.MODEL_FILE).is_file():
        return seed
    return None


def ensure_venv(root: Path, args, indexes: list[str]) -> Path:
    """venv 就绪则复用；缺包先补装；解释器坏了才重建。"""
    if args.force_venv and lp.venv_dir(root).exists():
        log("强制重建 venv")
        shutil.rmtree(lp.venv_dir(root), ignore_errors=True)
    py = lp.venv_python(root)
    seed = Path(args.seed).resolve() if args.seed else None

    if py.is_file() and engine_ok(py):
        log(f"venv 已就绪: {py}")
        return py

    if py.is_file() and python_ok(py):
        log("venv 可运行但依赖不全，尝试补装")
        if install_minimal(py, indexes, args.wheel):
            return py
        log("补装失败，重建 venv")

    if py.is_file() and not python_ok(py):
        log("venv 解释器不可用，重建")
        shutil.rmtree(lp.venv_dir(root), ignore_errors=True)
        py = lp.venv_python(root)

    seed_venv = Path(args.seed_venv).resolve() if args.seed_venv else (
        find_seed_venv(seed) if seed else None)
    if seed_venv and not py.is_file():
        py = copy_venv(seed_venv, root)
        if engine_ok(py):
            return py
        log("种子 venv 缺版面依赖，补装")
        if install_minimal(py, indexes, args.wheel):
            return py

    py = make_venv(root, args.python)
    if not install_minimal(py, indexes, args.wheel):
        raise SystemExit(
            "依赖安装失败：候选包源没有装出可用环境。\n"
            f"可指定源重试：{sys.executable} {Path(__file__)} --index <镜像地址>\n"
            "若确实需要 mineru 的 OCR/表格/公式能力，手工装完整包后再跑本脚本：\n"
            f"  {py} -m pip install \"mineru>=4.0,<5\" lxml")
    return py


# ---------------------------------------------------------------- 模型权重
MODEL_HOSTS = (
    ("modelscope",
     "https://www.modelscope.cn/api/v1/models/{repo}/repo?Revision=master&FilePath={path}"),
    ("hf-mirror",
     "https://hf-mirror.com/{repo}/resolve/main/{path}"),
)


def model_url(host: str, name: str) -> str:
    tmpl = dict(MODEL_HOSTS)[host]
    return tmpl.format(repo=MODEL_REPO, path=f"Layout/PP-DocLayoutV2/{name}")


def rank_model_hosts(name: str, probe_bytes: int = 512 * 1024) -> list[tuple[str, str]]:
    """按小段实测带宽给权重源排序，全不通时保留原顺序。"""
    scored = []
    for host, _ in MODEL_HOSTS:
        url = model_url(host, name)
        score = 0.0
        t0 = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0",
                                                       "Range": f"bytes=0-{probe_bytes - 1}"})
            with urllib.request.urlopen(req, timeout=12) as resp:
                got = len(resp.read(probe_bytes))
            score = got / max(1e-6, time.time() - t0)
        except Exception:  # noqa: BLE001
            score = 0.0
        scored.append((score, host))
        log(f"权重源 {host} {'不可达' if score <= 0 else f'{score / 1024 / 1024:.2f} MB/s'}")
    if not any(s > 0 for s, _ in scored):
        return [(h, model_url(h, name)) for h, _ in MODEL_HOSTS]
    scored.sort(key=lambda x: x[0], reverse=True)
    return [(h, model_url(h, name)) for _, h in scored]


def copy_models(src: Path, root: Path) -> Path:
    dst = (root or lp.home()) / lp.MODEL_REL
    dst.mkdir(parents=True, exist_ok=True)
    log(f"复制 Layout 权重: {src} -> {dst}")
    for name in MODEL_FILES:
        s = src / name
        if s.is_file():
            shutil.copy2(s, dst / name)
    return dst / lp.MODEL_FILE


def _fetch(url: str, target: Path, resume: bool = True) -> None:
    """单文件下载，带断点续传；服务端不支持 Range 时从头下。"""
    part = target.with_suffix(target.suffix + ".part")
    have = part.stat().st_size if (resume and part.is_file()) else 0
    headers = {"User-Agent": "Mozilla/5.0"}
    if have:
        headers["Range"] = f"bytes={have}-"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=120) as resp:
        if have and resp.status != 206:
            have = 0
        total = int(resp.headers.get("Content-Length") or 0) + have
        mode = "ab" if have else "wb"
        t0 = time.time()
        done = have
        with open(part, mode) as f:
            while True:
                chunk = resp.read(1024 * 512)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if done // (32 * 1024 * 1024) != (done - len(chunk)) // (32 * 1024 * 1024):
                    rate = (done - have) / max(1e-6, time.time() - t0) / 1024 / 1024
                    log(f"  {target.name} {done / 1024 / 1024:.0f}/"
                        f"{total / 1024 / 1024:.0f} MB {rate:.2f} MB/s")
    part.replace(target)


def download_models(root: Path) -> Path:
    dst = (root or lp.home()) / lp.MODEL_REL
    dst.mkdir(parents=True, exist_ok=True)
    for name in MODEL_FILES:
        target = dst / name
        if target.is_file() and target.stat().st_size > 0:
            log(f"已存在，跳过 {name}")
            continue
        hosts = rank_model_hosts(name)
        last_exc: Exception | None = None
        for label, url in hosts:
            try:
                log(f"下载 {name}（{label}）")
                _fetch(url, target)
                last_exc = None
                break
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                log(f"{label} 失败（{type(exc).__name__}: {exc}），换下一个源")
        if last_exc is not None or not target.is_file():
            raise SystemExit(f"Layout 权重下载失败: {name}（{last_exc}）")
    return dst / lp.MODEL_FILE


# ---------------------------------------------------------------- 自检与记录
def verify(py: Path, model: Path, threads: int) -> dict:
    code = (
        "import json,os,sys\n"
        "os.environ['MINERU_MODEL_ONNX_DEVICE']='cpu'\n"
        "os.environ['CUDA_VISIBLE_DEVICES']=''\n"
        "import onnxruntime as ort\n"
        "from mineru.model.layout.pp_doclayout_v2_onnx import PPDocLayoutV2LayoutModelONNX\n"
        f"m=PPDocLayoutV2LayoutModelONNX(weight={str(model)!r},device='cpu',"
        f"intra_op_num_threads={threads})\n"
        "print(json.dumps({'python':sys.version.split()[0],'onnxruntime':ort.__version__,"
        "'providers':m.session.get_providers(),'device':str(m.device)}))\n"
    )
    proc = subprocess.run([str(py), "-c", code], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=300)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout).strip().splitlines()[-6:]
        raise SystemExit("版面引擎自检失败：\n" + "\n".join(tail))
    return json.loads(proc.stdout.strip().splitlines()[-1])


def main() -> int:
    ap = argparse.ArgumentParser(description="部署 MinerU Layout 版面检测引擎")
    ap.add_argument("--check", action="store_true", help="只检查，不部署")
    ap.add_argument("--quick", action="store_true", help="检查时只查文件，不导入 mineru")
    ap.add_argument("--seed", help="本地种子目录（含 .venv-mineru 与 mineru_home）")
    ap.add_argument("--seed-venv", help="直接指定要复制的 venv 目录")
    ap.add_argument("--seed-model", help="直接指定 Layout/PP-DocLayoutV2 目录")
    ap.add_argument("--wheel", help="本地 mineru wheel（离线安装用）")
    ap.add_argument("--python", help="创建 venv 用的基础解释器，默认当前 python")
    ap.add_argument("--index", action="append", default=[],
                    help="pip 包源，可重复；按给定顺序优先，默认自动探测最快的源")
    ap.add_argument("--threads", type=int, default=min(8, os.cpu_count() or 8))
    ap.add_argument("--force-venv", action="store_true")
    ap.add_argument("--force-model", action="store_true")
    ap.add_argument("--home", help="覆盖部署目录")
    args = ap.parse_args()

    if args.home:
        os.environ["EXAM_LAYOUT_HOME"] = str(Path(args.home).resolve())
    root = lp.home()
    root.mkdir(parents=True, exist_ok=True)

    st = lp.status(root)
    if args.check:
        if not args.quick:
            st = lp.check_runtime(root)
        print(lp.as_json(st))
        return 0 if st["ready"] else 3

    t0 = time.time()
    seed = Path(args.seed).resolve() if args.seed else None
    if seed and not seed.exists():
        raise SystemExit(f"--seed 目录不存在: {seed}")

    indexes = ranked_indexes(candidate_indexes(args.index))
    log(f"安装模式：版面检测最小集；包源 {indexes[0]}")

    # 1) venv
    py = ensure_venv(root, args, indexes)

    # 2) 模型
    model = lp.model_path(root)
    if args.force_model and model.exists():
        model.unlink()
    if model.is_file() and model.stat().st_size >= lp.MODEL_MIN_BYTES:
        log(f"Layout 权重已就绪: {model}")
    else:
        seed_model = Path(args.seed_model).resolve() if args.seed_model else (
            find_seed_models(seed) if seed else None)
        if seed_model:
            model = copy_models(seed_model, root)
        else:
            model = download_models(root)
        if not model.is_file() or model.stat().st_size < lp.MODEL_MIN_BYTES:
            raise SystemExit(f"Layout 权重不完整: {model}")

    # 3) 自检 + 记录
    info = verify(py, model, args.threads)
    cfg = {
        "version": 2,
        "deployed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "home": str(root),
        "venv_python": str(py),
        "model": str(model),
        "model_bytes": model.stat().st_size,
        "model_name": "PP-DocLayoutV2 (MinerU 4.x, ONNX, CPU)",
        "install_mode": "minimal",
        "index": indexes[0],
        "index_candidates": indexes,
        "threads": args.threads,
        "source": {"seed": str(seed) if seed else None,
                   "seed_venv": str(args.seed_venv) if args.seed_venv else None,
                   "seed_model": str(args.seed_model) if args.seed_model else None},
        "runtime": info,
    }
    lp.write_config(cfg, root)
    log(f"部署完成，用时 {time.time() - t0:.1f}s")
    print(lp.as_json(lp.status(root)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
