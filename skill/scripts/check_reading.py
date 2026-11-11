"""读数合规检查：work/ 下只允许网格图工具与拼图工具产出的图，出现自造切片即失败。

定位：`02-recognition.md` 第一步读数之后、落库之前各跑一次。主链路乱切片、乱画辅助图
时会在这里被抓到，避免读数退化成多轮测量。

用法：
  python check_reading.py --run runs/<ts>

允许的文件：
  work/grid-*.png               grid_page.py 产出的整页网格图与分块图
  work/sheets/*.png             fine_parts.py 产出的逐空拼图
退出码：0 合规；2 出现自造图。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import find_run_dir, log  # noqa: E402

ALLOWED_PREFIXES = ("work/grid-", "work/sheets/")
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run")
    args = ap.parse_args()
    run_dir = find_run_dir(args.run)
    work = run_dir / "work"
    if not work.is_dir():
        print("work/ 不存在，无需检查")
        return 0

    stray = []
    for p in sorted(work.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in IMAGE_EXT:
            continue
        rel = p.relative_to(run_dir).as_posix()
        if rel.startswith(ALLOWED_PREFIXES):
            continue
        stray.append(rel)

    log(run_dir, f"[reading] work 图 {len(stray)} 张不合规")
    if stray:
        print("self-made:")
        for rel in stray:
            print(f"  {rel}")
        print("这些图不是 grid_page.py 或 fine_parts.py 产出的；删掉，改用网格图分块读数")
        return 2
    print("work/ 只有网格图与拼图，读数合规")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
