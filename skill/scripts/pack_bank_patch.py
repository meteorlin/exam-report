"""把 JSON 形式的 bank-patch 打成 zip 载体：patch.json 加 media/。

页面导出的是内联 base64 的 JSON；媒体多、文件大时可以先用它压成 zip，
apply_bank_patch.py 会自动识别（文件头 PK）。

用法：
  python pack_bank_patch.py --patch x.json --out x.bankpatch
"""
from __future__ import annotations

import argparse
import base64
import json
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--patch", required=True)
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    src = Path(args.patch)
    if not src.is_file():
        print(f"[失败] 补丁不存在：{src}", file=sys.stderr)
        return 2
    obj = json.loads(src.read_text(encoding="utf-8-sig"))
    out = Path(args.out) if args.out else src.with_suffix(".bankpatch")

    media = obj.get("media") or []
    packed = json.loads(json.dumps(obj))
    for m in packed.get("media") or []:
        m.pop("data", None)

    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("patch.json", json.dumps(packed, ensure_ascii=False, indent=2))
        for m in media:
            name = m.get("name") or ""
            data = m.get("data") or ""
            if not name or not data:
                continue
            z.writestr(f"media/{name}", base64.b64decode(data))

    print(f"[完成] {out}（{len(media)} 个媒体，{out.stat().st_size / 1024:.0f} KB）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
