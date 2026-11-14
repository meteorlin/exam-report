# -*- coding: utf-8 -*-
"""答案区解析（学科无关）：把 DOCX 卷末答案区拆成「题号 → 小问 → 条目」。

为什么单独做：答案区里既有文字，也有以 OLE 公式对象给出的表达式（文本层为空，只剩
WMF/EMF 预览图），还有一行排多个答案的情况。只按行读文本必然错位，表现为公式被配到
别的空、或整题的答案塌成一个空。

这里的口径是**按段落里的元素顺序**走：
1. 题号：段落开头是 `N．`/`N.`/`N、`，或整段是 `【N题答案】` 这类块标记；
2. 小问：`（1）`、`(1)`；
3. 条目：`①`～`⑳`；
4. 公式对象（`v:imagedata`）落在哪个条目区间里，就算哪个条目的答案，
   这样条目与图一一对应，不需要事后按顺序猜。

产出结构：
```python
{"17": {"1": [{"text": "...", "images": [b"..."]}, ...], ...}}
```
用法：
```python
from answer_region import parse_answers, render_answers
ans = parse_answers(docx_path)
files = render_answers(ans, out_dir)   # 把图片条目渲染成 PNG，返回 {题号: {小问: [路径或 None]}}
```
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn

Q_BLOCK = re.compile(r"^【(\d{1,3})题答案】$")
Q_LINE = re.compile(r"^(\d{1,3})\s*[．.、]\s*(?=[（(〔\[])")
SUB = re.compile(r"[（(]\s*(\d{1,2})\s*[)）]")
ITEM_CHARS = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳"
ANS_START = re.compile(r"参考答案|答案与解析|【答案】|参考答案与解析")
Q_LOOSE = re.compile(r"^(\d{1,3})\s*[．.、]")


def _tokens(paragraph):
    """按文档顺序产出 ('text', str) 与 ('image', bytes)。"""
    for el in paragraph._p.iter():
        if el.tag in (qn("w:t"), qn("m:t")):
            if el.text:
                yield "text", el.text
        elif el.tag in ("{urn:schemas-microsoft-com:vml}imagedata",
                        "{http://schemas.openxmlformats.org/drawingml/2006/main}blip"):
            rid = (el.get(qn("r:id")) or el.get(qn("r:embed"))
                   or el.get("{urn:schemas-microsoft-com:office:office}relid"))
            yield "image", rid


def parse_answers(docx_path) -> dict[str, dict[str, list[dict]]]:
    doc = Document(str(docx_path))
    rels = {rid: rel for rid, rel in doc.part.rels.items() if "image" in rel.reltype}
    paras = list(doc.paragraphs)
    # 只从「答案区起点」开始：优先找 参考答案/答案与解析/【答案】 这类标记；
    # 没有就退到第一个「【N题答案】」块。绝不能从头正文的「1.」就开始，
    # 否则会把题目正文当成答案。
    start = None
    for i, p in enumerate(paras):
        text = "".join(t for k, t in _tokens(p) if k == "text")
        if ANS_START.search(text):
            start = i
            break
    if start is None:
        for i, p in enumerate(paras):
            text = "".join(t for k, t in _tokens(p) if k == "text").strip()
            if Q_BLOCK.match(text):
                start = i
                break
    if start is None:
        return {}

    out: dict[str, dict[str, list[dict]]] = {}
    cur_q, cur_sub = None, "1"
    cur_item: dict | None = None

    para_items: list = []

    def new_item():
        nonlocal cur_item
        if cur_q is None:
            return
        if cur_item is not None:
            out[cur_q][cur_sub].append(cur_item)
        cur_item = {"text": "", "images": []}
        para_items.append(cur_item)

    for p in paras[start:]:
        text_head = "".join(t for k, t in _tokens(p) if k == "text").strip()
        mb = Q_BLOCK.match(text_head)
        ml = Q_LINE.match(text_head)
        ml2 = Q_LOOSE.match(text_head)
        if not ml and ml2 and cur_q is not None and ml2.group(1).isdigit() \
                and int(ml2.group(1)) > int(cur_q):
            # 答案区里题号后不一定是「（」，也可能是题干复述；只要题号递增就认新题
            ml = ml2
        strip_head = 0
        if mb or ml:
            new_item()
            cur_q = (mb.group(1) if mb else ml.group(1))
            cur_sub = "1"
            out.setdefault(cur_q, {}).setdefault(cur_sub, [])
            cur_item = None
            # 题号行可能与第一个小问的答案同段（「17. （1）5.0 （2）C」），
            # 只剥掉题号前缀，后面的内容照常解析，不能整段跳过。
            strip_head = (mb.end() if mb else ml.end())
        if cur_q is None:
            continue
        out[cur_q].setdefault(cur_sub, [])
        para_items.clear()
        pending: list = []
        # 把整段拼成一串，图片用哨兵占位：Word 常把「（1）」拆在几个 run 里，
        # 逐 run 扫会漏掉标记，拼成串再扫才稳。
        buf, blobs = [], []
        for kind, val in _tokens(p):
            if kind == "image":
                rel = rels.get(val)
                if rel is not None:
                    buf.append("\x00")
                    blobs.append(rel.target_part.blob)
            else:
                buf.append(val)
        s = "".join(buf)
        import os as _os
        if _os.environ.get("ANSWER_DEBUG") and blobs:
            print(f"[dbg] para q={cur_q} sub={cur_sub} blobs={len(blobs)} "
                  f"sentinel={chr(0) in s} head={text_head[:20]!r}")
        if strip_head:
            s = s[strip_head:]
            strip_head = 0
        blob_i = 0
        pos = 0
        while pos < len(s):
            # 先看哨兵与下一个标记谁在前面：哨兵更靠前就先挂图，不能把哨兵切进文本
            nxt = s.find("\x00", pos)
            ms = SUB.search(s, pos)
            mi = next((i for i in range(pos, len(s)) if s[i] in ITEM_CHARS), None)
            cut = min([x for x in (ms.start() if ms else None, mi) if x is not None],
                      default=None)
            if nxt != -1 and (cut is None or nxt < cut):
                if cur_item is None:
                    new_item()
                cur_item["text"] += s[pos:nxt]
                if blob_i < len(blobs):
                    cur_item["images"].append(blobs[blob_i])
                blob_i += 1
                pos = nxt + 1
                continue
            if cut is None:
                if cur_item is None:
                    new_item()
                cur_item["text"] += s[pos:]
                break
            if cur_item is None:
                new_item()
            cur_item["text"] += s[pos:cut]
            if ms and ms.start() == cut:
                new_item()
                cur_sub = ms.group(1)
                out[cur_q].setdefault(cur_sub, [])
                cur_item = None
                pos = ms.end()
            else:
                new_item()
                pos = cut + 1
        # 兜底：段末还有没派出去的图，补给本段里还没有文字的条目；再不行挂到本段最后一条。
        # 注意：这里不能把 cur_item 追加进结果——条目的追加只发生在 new_item() 和全循环末尾，
        # 否则每段最后一条会被追加两次（重复条目就是这么来的）。
        if pending:
            for blob in pending:
                target = next((it for it in para_items
                               if not it["images"] and not it["text"].strip()), None)
                if target is None and para_items:
                    target = para_items[-1]
                if target is not None:
                    target["images"].append(blob)
    # 去掉只在标记处产生的空条目，以及只剩标点/【答案】前缀的残条
    junk = re.compile(r"^[\s【】答案解析:：、。.]*$")
    for q in list(out):
        for sub in list(out[q]):
            items = [it for it in out[q][sub]
                     if it["images"] or not junk.match(it["text"])]
            out[q][sub] = [{"text": re.sub(r"^[\s.．、,)）]+", "",
                                             it["text"].replace("\x00", "")).strip(),
                            "images": it["images"]} for it in items]
        if not out[q]:
            del out[q]
    return out


def to_prompt_text(ans: dict, stems: dict | None = None) -> str:
    """把答案区摊成给模型的纯文本：题号 / 小问 / 设问 / 答案条目。

    缺文本的位置一律写 `（缺）`，带公式对象的写 `（对象）`；由模型在全文本上判断
    这些位置该填什么（能由题面唯一确定就填，并标 inferred；不能就标 ambiguous）。
    不做任何渲染——模型看的是文本，不是图片。
    """
    stems = stems or {}
    lines: list[str] = []
    for q in sorted(ans, key=lambda x: int(x) if x.isdigit() else 0):
        head = stems.get(q, "")
        lines.append(f"【Q{q}】{head}".rstrip())
        for sub in sorted(ans[q], key=lambda x: int(x) if x.isdigit() else 0):
            lines.append(f"  （{sub}）")
            for i, it in enumerate(ans[q][sub], 1):
                text = it["text"].replace("\x00", "").strip()
                if text:
                    body = text
                elif it["images"]:
                    body = "（对象）"
                else:
                    body = "（缺）"
                lines.append(f"    {i}. {body}")
    return "\n".join(lines)


def _flatten_png(path: Path) -> None:
    """带透明通道的 PNG 铺白底重存：答案图会被压成 JPEG 进报告，alpha 会被丢掉。"""
    if path.suffix.lower() != ".png" or not path.is_file():
        return
    try:
        from PIL import Image
        im = Image.open(path)
        if im.mode not in ("RGBA", "LA", "P"):
            return
        rgba = im.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        Image.alpha_composite(bg, rgba).convert("RGB").save(path, format="PNG")
    except Exception:  # noqa: BLE001 压白失败就保留原图，不阻断入库
        return


def save_image(blob: bytes, dst: Path) -> Path:
    """把内嵌图片存盘；若是 WMF/EMF 元文件，顺手转成 PNG。

    Word 里的公式对象常见两种载体：DrawingML 的 PNG（直接可用），
    和 VML 的 WMF/EMF 预览图（浏览器和报告显示不了）。后者用 Windows GDI+
    渲染成白底 PNG（`System.Drawing`），没有 .NET/不是 Windows 就原样保留并返回原路径。
    """
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(blob)
    _flatten_png(dst)
    if dst.suffix.lower() not in (".wmf", ".emf"):
        return dst
    png = dst.with_suffix(".png")
    exe = shutil.which("pwsh") or shutil.which("powershell")
    if not exe:
        return dst
    script = (
        "Add-Type -AssemblyName System.Drawing; "
        f"$i=[System.Drawing.Image]::FromFile('{dst}'); "
        "$w=[int]($i.Width*3); $h=[int]($i.Height*3); "
        "$b=New-Object System.Drawing.Bitmap $w,$h; "
        "$g=[System.Drawing.Graphics]::FromImage($b); "
        "$g.Clear([System.Drawing.Color]::White); "
        "$g.DrawImage($i,0,0,$w,$h); "
        f"$b.Save('{png}',[System.Drawing.Imaging.ImageFormat]::Png); "
        "$g.Dispose(); $b.Dispose(); $i.Dispose()"
    )
    try:
        subprocess.run([exe, "-NoProfile", "-Command", script],
                       capture_output=True, timeout=120)
    except Exception:  # noqa: BLE001
        return dst
    if png.is_file():
        dst.unlink(missing_ok=True)   # 转换成功就删掉中间元文件，免得被当成配图收进去
        return png
    return dst


def render_answers(ans: dict, out_dir, scale: float = 2.5) -> dict[str, dict[str, list[str]]]:
    """把带图片的条目渲染成 PNG（Windows 用 GDI+，其他平台原样存 .wmf/.emf）。"""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths: dict[str, dict[str, list[str]]] = {}
    try:
        import clr  # noqa: F401  仅 Windows 可用；不可用时走原样保存
        from System.Drawing import Image, Bitmap, Graphics, Color  # type: ignore
        from System.Drawing.Imaging import ImageFormat  # type: ignore
        gdi = True
    except Exception:  # noqa: BLE001
        gdi = False
    for qno, subs in ans.items():
        for sub, items in subs.items():
            row: list[str] = []
            for i, it in enumerate(items):
                if not it["images"]:
                    row.append("")
                    continue
                blob = it["images"][0]
                raw = out / f"q{qno}-s{sub}-i{i + 1}.wmf"
                saved = save_image(blob, raw)
                if saved.suffix.lower() == ".png":
                    row.append(str(saved))
                    continue
                png = raw.with_suffix(".png")
                if gdi:
                    try:
                        img = Image.FromFile(str(raw))
                        w, h = int(img.Width * scale), int(img.Height * scale)
                        bmp = Bitmap(w, h)
                        g = Graphics.FromImage(bmp)
                        g.Clear(Color.White)
                        g.DrawImage(img, 0, 0, w, h)
                        bmp.Save(str(png), ImageFormat.Png)
                        g.Dispose()
                        bmp.Dispose()
                        img.Dispose()
                        row.append(str(png))
                        continue
                    except Exception:  # noqa: BLE001
                        pass
                row.append(str(raw))
            paths.setdefault(qno, {})[sub] = row
    return paths


if __name__ == "__main__":
    import json
    if len(sys.argv) < 2:
        raise SystemExit("用法: python answer_region.py <docx> [out_dir]")
    ans = parse_answers(sys.argv[1])
    summary = {q: {s: len(v) for s, v in subs.items()} for q, subs in ans.items()}
    print(json.dumps(summary, ensure_ascii=False))
    if len(sys.argv) > 2:
        print(json.dumps(render_answers(ans, sys.argv[2]), ensure_ascii=False))
