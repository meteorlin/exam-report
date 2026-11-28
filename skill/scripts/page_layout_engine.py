"""MinerU Layout（PP-DocLayoutV2 ONNX）推理入口，只做版面检测。

由 `page_layout.py` 用部署目录里的 venv 解释器调用，不直接面向用户：

```bash
<引擎目录>/venv/Scripts/python.exe page_layout_engine.py \
  --model <...>/inference.onnx --image a.jpg --out regions.json --overlay layout.png
```

输出每张图的区域清单（index / label / score / bbox，原图像素坐标）与耗时。
不做 OCR、表格结构、公式 LaTeX；全程 CPU。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("MINERU_MODEL_ONNX_DEVICE", "cpu")
os.environ.setdefault("MINERU_TELEMETRY_DISABLED", "1")
os.environ["CUDA_VISIBLE_DEVICES"] = ""
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from PIL import Image, ImageOps  # noqa: E402

FIGURE_LABELS = {"image", "chart", "table", "figure", "seal", "header_image", "footer_image"}
SKIP_CROP = {"header", "footer", "number", "header_image", "footer_image"}


def main() -> int:
    ap = argparse.ArgumentParser(description="MinerU PP-DocLayoutV2 版面检测（CPU）")
    ap.add_argument("--model", required=True)
    ap.add_argument("--image", action="append", required=True, help="可重复")
    ap.add_argument("--out", required=True, help="区域 JSON 输出路径")
    ap.add_argument("--overlay-dir", help="画框图输出目录")
    ap.add_argument("--crops-dir", help="逐区域裁图输出目录")
    ap.add_argument("--threads", type=int, default=min(8, os.cpu_count() or 8))
    args = ap.parse_args()

    model_path = Path(args.model)
    if not model_path.is_file():
        raise SystemExit(f"模型不存在: {model_path}")

    t0 = time.perf_counter()
    from mineru.model.layout.pp_doclayout_v2_onnx import PPDocLayoutV2LayoutModelONNX
    model = PPDocLayoutV2LayoutModelONNX(weight=str(model_path), device="cpu",
                                         intra_op_num_threads=args.threads)
    load_s = time.perf_counter() - t0

    payload = {
        "model": str(model_path),
        "model_name": "PP-DocLayoutV2 (MinerU 4.x, ONNX)",
        "device": "cpu",
        "providers": model.session.get_providers(),
        "load_seconds": round(load_s, 3),
        "images": [],
    }
    overlay_dir = Path(args.overlay_dir) if args.overlay_dir else None
    crops_dir = Path(args.crops_dir) if args.crops_dir else None
    if overlay_dir:
        overlay_dir.mkdir(parents=True, exist_ok=True)
    if crops_dir:
        crops_dir.mkdir(parents=True, exist_ok=True)

    for raw in args.image:
        src = Path(raw)
        with Image.open(src) as im0:
            img = ImageOps.exif_transpose(im0).convert("RGB")
        w, h = img.size
        t1 = time.perf_counter()
        regions = model.predict(img)
        infer_s = time.perf_counter() - t1
        clean = []
        for r in regions:
            x0, y0, x1, y1 = [int(round(float(v))) for v in r["bbox"]]
            x0, y0 = max(0, x0), max(0, y0)
            x1, y1 = min(w, x1), min(h, y1)
            clean.append({
                "index": int(r.get("index", len(clean) + 1)),
                "cls_id": int(r.get("cls_id", -1)),
                "label": str(r.get("label", "")),
                "score": round(float(r.get("score", 0.0)), 4),
                "bbox": [x0, y0, x1, y1],
                "figure": str(r.get("label", "")) in FIGURE_LABELS,
            })
        stem = src.stem
        if overlay_dir:
            model.visualize(img, regions).save(overlay_dir / f"{stem}-layout.png")
        if crops_dir:
            for r in clean:
                if r["label"] in SKIP_CROP:
                    continue
                x0, y0, x1, y1 = r["bbox"]
                if x1 - x0 < 8 or y1 - y0 < 8:
                    continue
                img.crop((x0, y0, x1, y1)).save(
                    crops_dir / f"{stem}-r{r['index']:02d}-{r['label']}.png")
        payload["images"].append({
            "source": str(src),
            "image_size": {"width": w, "height": h},
            "inference_seconds": round(infer_s, 3),
            "region_count": len(clean),
            "regions": clean,
        })

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    total = sum(i["inference_seconds"] for i in payload["images"])
    print(json.dumps({"ok": True, "out": str(out), "load_seconds": round(load_s, 3),
                      "inference_seconds": round(total, 3),
                      "images": len(payload["images"])}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
