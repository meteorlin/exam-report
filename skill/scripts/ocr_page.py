"""答题卡/试卷页的 OCR：MinerU PP-OCRv6 ONNX（CPU），只产文本行与像素框。

定位：02 识别的辅助层。给题号、小问号、空标签做锚点，给每行一个候选文本；
不参与子空定框，也不做最终判读。主链路仍然只写文本，不写坐标。

用法：

```bash
python skill/scripts/ocr_page.py --image data/答题情况/2025/<学生>/1.jpg \
  --out 工作区/批次/<卷面标识>/02-scan/<学生>/ocr-p1 --page 1
```

产出：`ocr.json`（每行 text/score/bbox/polygon）、`ocr-overlay.png`。
退出码：0 成功；3 OCR 未部署或权重缺失（主链路可退回纯清单模式）。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]


def _ensure_runtime() -> None:
    """缺 numpy/PIL/onnxruntime/mineru 时，换版面引擎 venv 重跑自己。"""
    gaps = []
    for name in ("numpy", "PIL", "onnxruntime", "mineru", "shapely", "pyclipper"):
        try:
            __import__(name)
        except Exception:  # noqa: BLE001
            gaps.append(name)
    if not gaps:
        return
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import layout_paths as lp

    py = lp.venv_python()
    if not py.is_file():
        print("OCR 未部署：缺少 " + "/".join(gaps) + "，且版面引擎 venv 不存在", file=sys.stderr)
        raise SystemExit(3)
    raise SystemExit(subprocess.run(
        [str(py), str(Path(__file__).resolve()), *sys.argv[1:]]).returncode)


_ensure_runtime()

import numpy as np  # noqa: E402
from PIL import Image, ImageDraw, ImageFont, ImageOps  # noqa: E402
from docvortex.image import decode_image  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import layout_paths as lp  # noqa: E402

OCR_REL = Path("models") / "MinerU-4_models_onnx" / "OCR" / "paddleocr"
DET_NAME = "ch_PP-OCRv6_tiny_det_infer.onnx"
REC_NAME = "ch_PP-OCRv6_small_rec_infer.onnx"


def font(size: int = 12):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def model_paths() -> tuple[Path, Path]:
    root = lp.home()
    det = Path(os.environ.get("EXAM_OCR_DET") or root / OCR_REL / DET_NAME)
    rec = Path(os.environ.get("EXAM_OCR_REC") or root / OCR_REL / REC_NAME)
    return det, rec


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--out", required=True, help="输出目录")
    ap.add_argument("--page", type=int, default=0)
    ap.add_argument("--threads", type=int, default=min(16, os.cpu_count() or 8))
    ap.add_argument("--no-overlay", action="store_true")
    args = ap.parse_args()

    img_path = Path(args.image)
    if not img_path.is_absolute():
        img_path = (Path.cwd() / img_path).resolve()
    if not img_path.is_file():
        raise SystemExit(f"图片不存在: {img_path}")

    det, rec = model_paths()
    if not det.is_file() or not rec.is_file():
        print(f"[OCR 未部署] 缺权重：{det} 或 {rec}", file=sys.stderr)
        print("按 skill/workflow/00-setup.md 的「必须：OCR」安装；02 不能跳过 OCR。", file=sys.stderr)
        return 3

    # rec 的摘要缓存必须写到可写目录；~/.mineru 在沙箱里可能不可写。
    os.environ.setdefault("MINERU_HOME", str((lp.home() / ".mineru").resolve()))
    os.environ.setdefault("MINERU_MODEL_ONNX_DEVICE", "cpu")
    os.environ["CUDA_VISIBLE_DEVICES"] = ""

    from mineru.model.ocr.pp_ocr_v6_onnx import PPOCRv6ONNX

    t0 = time.perf_counter()
    model = PPOCRv6ONNX(str(det), str(rec), device="cpu",
                        intra_op_num_threads=max(1, args.threads))
    load_s = time.perf_counter() - t0

    img = decode_image(img_path.read_bytes(), color=True, apply_orientation=True)
    h, w = img.shape[:2]
    t1 = time.perf_counter()
    result = model.ocr(img)
    infer_s = time.perf_counter() - t1
    lines = result[0] or []

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    payload = {
        "image": str(img_path),
        "size": {"width": int(w), "height": int(h)},
        "load_seconds": round(load_s, 3),
        "inference_seconds": round(infer_s, 3),
        "threads": args.threads,
        "lines": [],
    }
    for box, (text, score) in lines:
        poly = [[round(float(x), 1), round(float(y), 1)] for x, y in box]
        xs = [p[0] for p in poly]
        ys = [p[1] for p in poly]
        payload["lines"].append({
            "text": str(text),
            "score": round(float(score), 4),
            "bbox": [min(xs), min(ys), max(xs), max(ys)],
            "polygon": poly,
        })
    (out / "ocr.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                                  encoding="utf-8")

    if not args.no_overlay:
        im = Image.fromarray(img).convert("RGB")
        draw = ImageDraw.Draw(im)
        f = font(max(10, im.width // 120))
        for i, line in enumerate(payload["lines"], start=1):
            x0, y0, x1, y1 = [int(v) for v in line["bbox"]]
            draw.rectangle([x0, y0, x1, y1], outline=(220, 30, 30), width=2)
            draw.text((x0 + 2, max(0, y0 - 13)), f"{i}", fill=(220, 30, 30), font=f)
        im.save(out / "ocr-overlay.png")

    print(f"[OCR] {len(lines)} 行，加载 {load_s:.2f}s，推理 {infer_s:.2f}s -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
