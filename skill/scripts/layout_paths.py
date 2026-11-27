"""版面引擎的固定部署目录与运行时路径。

首次加载 skill 时由 `layout_setup.py` 在固定目录部署（默认项目根下的
`.exam-layout/mineru/`，不放在 skill 里）；之后所有版面相关脚本都从这里取
venv 解释器与 ONNX 权重，不再依赖外部 work 目录。

可用环境变量覆盖：
  EXAM_LAYOUT_HOME   部署根目录（默认 <项目根>/.exam-layout/mineru）
  EXAM_LAYOUT_MODEL  Layout 模型 inference.onnx 的绝对路径

未设环境变量时的查找顺序：脚本所在部署目录的 mineru/（把脚本放进部署目录时）
> <项目根>/.exam-layout/mineru > <项目根>/.chem-layout/mineru。

只依赖标准库，供 `layout_setup.py` 在主环境（可能没有 numpy）里调用。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]


def project_root() -> Path:
    """找项目根：优先带 data/、runs/ 或 .git 的目录，找不到就用 skill 的父目录。"""
    for p in (SKILL_DIR, *SKILL_DIR.parents):
        if (p / "data").is_dir() or (p / "runs").is_dir() or (p / ".git").exists():
            return p
    return SKILL_DIR.parent


DEFAULT_HOME = project_root() / ".exam-layout" / "mineru"
# 旧版本/其他项目把引擎放在 .chem-layout 下；默认目录不存在时沿用已有的那份，
# 免得每次新会话都以为没部署、又去下 204MB 权重。
LEGACY_HOME = project_root() / ".chem-layout" / "mineru"
# 脚本就装在部署目录里时（例如 <部署目录>/other_scripts/）优先用这一份：
# 整个部署目录可以整体搬到任意位置，不再依赖项目根标记。
LOCAL_HOME = SKILL_DIR / "mineru"
MODEL_REL = Path("models") / "MinerU-4_models_onnx" / "Layout" / "PP-DocLayoutV2"
MODEL_FILE = "inference.onnx"
MODEL_MIN_BYTES = 150 * 1024 * 1024  # 完整模型约 204MB；明显偏小视为没下完


def default_home() -> Path:
    # 优先级：脚本所在部署目录 > 项目根 .exam-layout > 项目根 .chem-layout
    if LOCAL_HOME.is_dir():
        return LOCAL_HOME
    if DEFAULT_HOME.is_dir():
        return DEFAULT_HOME
    if LEGACY_HOME.is_dir():
        return LEGACY_HOME
    return DEFAULT_HOME


def home() -> Path:
    override = os.environ.get("EXAM_LAYOUT_HOME")
    return Path(override).resolve() if override else default_home().resolve()


def venv_dir(root: Path | None = None) -> Path:
    return (root or home()) / "venv"


def venv_python(root: Path | None = None) -> Path:
    base = venv_dir(root)
    if os.name == "nt":
        return base / "Scripts" / "python.exe"
    return base / "bin" / "python"


def model_path(root: Path | None = None) -> Path:
    override = os.environ.get("EXAM_LAYOUT_MODEL")
    if override:
        return Path(override).resolve()
    return (root or home()) / MODEL_REL / MODEL_FILE


def config_path(root: Path | None = None) -> Path:
    return (root or home()) / "config.json"


def read_config(root: Path | None = None) -> dict:
    p = config_path(root)
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 配置坏了按未部署处理
        return {}


def write_config(data: dict, root: Path | None = None) -> Path:
    p = config_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def status(root: Path | None = None) -> dict:
    """只查文件，不启动子进程；`check_runtime` 才做导入级验证。"""
    h = root or home()
    py = venv_python(h)
    model = model_path(h)
    reasons = []
    if not py.is_file():
        reasons.append(f"缺少 venv 解释器: {py}")
    if not model.is_file():
        reasons.append(f"缺少 Layout 模型: {model}")
    elif model.stat().st_size < MODEL_MIN_BYTES:
        reasons.append(f"Layout 模型不完整: {model} 仅 {model.stat().st_size} 字节")
    return {
        "home": str(h),
        "venv_python": str(py),
        "model": str(model),
        "config": read_config(h),
        "ready": not reasons,
        "reasons": reasons,
    }


def check_runtime(root: Path | None = None, timeout: int = 60) -> dict:
    """跑一次 `import mineru` 与 provider 查询，确认能真正推理。"""
    import subprocess

    st = status(root)
    if not st["ready"]:
        return st
    code = (
        "import json,sys;"
        "import lxml, numpy, PIL;"
        "import onnxruntime as ort;"
        "from mineru.model.layout.pp_doclayout_v2_onnx import PPDocLayoutV2LayoutModelONNX;"
        "print(json.dumps({'python':sys.version.split()[0],"
        "'onnxruntime':ort.__version__,"
        "'providers':ort.get_available_providers()}))"
    )
    try:
        proc = subprocess.run([st["venv_python"], "-c", code], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        st["ready"] = False
        st["reasons"].append(f"运行时检查失败: {exc}")
        return st
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout).strip().splitlines()[-3:]
        st["ready"] = False
        st["reasons"].append("venv 无法导入 mineru: " + " | ".join(tail))
        return st
    try:
        info = json.loads(proc.stdout.strip().splitlines()[-1])
    except Exception:  # noqa: BLE001
        info = {"raw": proc.stdout.strip()}
    st["runtime"] = info
    return st


def as_json(st: dict) -> str:
    return json.dumps(st, ensure_ascii=False, indent=2)


def require_ready() -> dict:
    """给上层脚本用：未部署就给出可执行的部署命令并退出。"""
    st = status()
    if not st["ready"]:
        msg = "版面引擎未部署或部署不完整：\n  " + "\n  ".join(st["reasons"])
        msg += f"\n先运行: {sys.executable} {SKILL_DIR / 'scripts' / 'layout_setup.py'}"
        raise SystemExit(msg)
    return st


if __name__ == "__main__":
    print(as_json(check_runtime()))
