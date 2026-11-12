"""OCR 的部署与自检：MinerU PP-OCRv6 ONNX（CPU），02 必需。

只补 OCR 运行时要用的五个小包与两份 ONNX，不安装完整 `mineru`。
网络差时按 skill/workflow/00-setup.md 的镜像策略走；本脚本会逐个试候选源。

用法：

```bash
python skill/scripts/ocr_setup.py --check     # 就绪 0，未就绪 3
python skill/scripts/ocr_setup.py --install   # 装依赖 + 下权重
```
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import layout_paths as lp  # noqa: E402

DEPS = ("shapely", "pyclipper", "onnx", "protobuf", "ml_dtypes")
INDEXES = (
    "https://repo.huaweicloud.com/repository/pypi/simple",
    "https://mirrors.aliyun.com/pypi/simple",
    "https://pypi.tuna.tsinghua.edu.cn/simple",
    "https://pypi.org/simple",
)
OCR_REL = Path("models") / "MinerU-4_models_onnx" / "OCR" / "paddleocr"
FILES = (
    ("ch_PP-OCRv6_tiny_det_infer.onnx", 1_000_000),
    ("ch_PP-OCRv6_small_rec_infer.onnx", 10_000_000),
    ("ch_PP-OCRv6_tiny_det_inference.yml", 500),
    ("ch_PP-OCRv6_small_rec_inference.yml", 10_000),
)
MODELSCOPE = ("https://www.modelscope.cn/api/v1/models/OpenDataLab/MinerU-4_models_onnx"
              "/repo?Revision=master&FilePath=OCR/paddleocr/{name}")
HFMIRROR = ("https://hf-mirror.com/opendatalab/MinerU-4_models_onnx/resolve/main"
            "/OCR/paddleocr/{name}")


def venv_py() -> Path:
    py = lp.venv_python()
    if not py.is_file():
        raise SystemExit("版面引擎 venv 不存在，先跑 layout_setup.py")
    return py


def deps_ok(py: Path) -> tuple[bool, list[str]]:
    code = "import shapely,pyclipper,onnx,google.protobuf,ml_dtypes;print('ok')"
    p = subprocess.run([str(py), "-c", code], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if p.returncode == 0:
        return True, []
    miss = []
    for name in ("shapely", "pyclipper", "onnx", "google.protobuf", "ml_dtypes"):
        q = subprocess.run([str(py), "-c", f"import {name}"], capture_output=True)
        if q.returncode != 0:
            miss.append(name)
    return False, miss


def weights_ok(root: Path) -> tuple[bool, list[str]]:
    miss = []
    base = root / OCR_REL
    for name, min_size in FILES:
        p = base / name
        if not p.is_file() or p.stat().st_size < min_size:
            miss.append(name)
    return not miss, miss


def pip_install(py: Path, pkgs: tuple[str, ...]) -> bool:
    env = os.environ.copy()
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    for idx in INDEXES:
        cmd = [str(py), "-m", "pip", "install", "--no-deps", "--timeout", "20",
               "--retries", "1", "-i", idx, *pkgs]
        print(f"[ocr] pip {idx}")
        p = subprocess.run(cmd, env=env)
        if p.returncode == 0:
            return True
    return False


def fetch(url: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as w:
        while True:
            b = r.read(1 << 20)
            if not b:
                break
            w.write(b)
    tmp.replace(target)


def download_weights(root: Path) -> bool:
    base = root / OCR_REL
    for name, min_size in FILES:
        dst = base / name
        if dst.is_file() and dst.stat().st_size >= min_size:
            print(f"[ocr] 跳过 {name}")
            continue
        ok = False
        for tmpl in (MODELSCOPE, HFMIRROR):
            url = tmpl.format(name=urllib.parse.quote(name))
            try:
                print(f"[ocr] 下载 {name} <- {url.split('/')[2]}")
                fetch(url, dst)
                if dst.stat().st_size >= min_size:
                    ok = True
                    break
            except Exception as exc:  # noqa: BLE001
                print(f"[ocr] 失败：{exc}")
        if not ok:
            print(f"[ocr] 权重下载失败：{name}", file=sys.stderr)
            return False
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--install", action="store_true")
    args = ap.parse_args()
    root = lp.home()
    py = venv_py()

    if args.install:
        ok, miss = deps_ok(py)
        if not ok:
            print(f"[ocr] 缺依赖 {miss}，开始安装")
            if not pip_install(py, DEPS):
                print("[ocr] 依赖安装失败；检查网络或 EXAM_PIP_INDEX", file=sys.stderr)
                return 3
        if not download_weights(root):
            return 3
        (root / "ocr.json").write_text(json.dumps({
            "ready": True,
            "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "det": str(root / OCR_REL / FILES[0][0]),
            "rec": str(root / OCR_REL / FILES[1][0]),
            "mineru_home": str(root / ".mineru"),
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[ocr] 安装完成 -> {root / OCR_REL}")
        return 0

    # 默认 --check
    ok_deps, miss_deps = deps_ok(py)
    ok_w, miss_w = weights_ok(root)
    info = {
        "ready": ok_deps and ok_w,
        "venv_python": str(py),
        "missing_deps": miss_deps,
        "missing_weights": miss_w,
        "home": str(root),
        "mineru_home": str(root / ".mineru"),
    }
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0 if info["ready"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
