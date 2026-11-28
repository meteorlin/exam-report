# -*- coding: utf-8 -*-
"""报告体检：把「重复句、未渲染标记、标签失衡、选项未分行、表格错列、聚类嵌套」变成可执行检查。

用法：
  python report_lint.py --batch 工作区/批次/<卷面标识>
  python report_lint.py --html 05-report/<姓名>/report.html
退出码：0 无问题；2 有问题（逐条列到 stderr）。
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from lxml import html as LH

from common import find_batch_dir  # noqa: E402

RAW_MARKS = ["表格｜", "［图］", "⟦图", "^{", "_{", "resolved", "flag：", "块 id"]
META_CAUSE = ["转录改为", "转录改成", "转录改", "改成了", "改成", "修改后", "原来写",
              "原来写的", "此前", "刚才", "上面提到", "前面提到", "老师改", "已改",
              "原写", "之前写"]
SENT_SPLIT = re.compile(r"[。！？；]")


def text_of(el) -> str:
    return re.sub(r"\s+", "", el.text_content() if el is not None else "")


def check(path: Path) -> list[str]:
    errs: list[str] = []
    raw = path.read_text(encoding="utf-8")
    raw_wo_prefill = re.sub(r'<span class="prefill">.*?</span>', "", raw, flags=re.S)
    for m in RAW_MARKS:
        if m in raw_wo_prefill:
            errs.append(f"未渲染标记残留：{m!r}（{raw_wo_prefill.count(m)} 处）")
    try:
        doc = LH.fromstring(raw)
    except Exception as e:  # noqa: BLE001
        return errs + [f"HTML 解析失败：{e}"]

    cards = [e for e in doc.iter()
             if "cluster" in (e.get("class") or "") and "card" in (e.get("class") or "")]
    if not cards:
        errs.append("没有聚类卡")
    for c in cards:
        par = c.getparent()
        while par is not None:
            if "cluster" in (par.get("class") or "") and "card" in (par.get("class") or ""):
                errs.append(f"聚类卡 {c.get('id')} 被嵌进另一张聚类卡")
                break
            par = par.getparent()

    items = [e for e in doc.iter() if (e.get("class") or "") == "item"]
    for it in items:
        head = it.find(".//h4")
        tag = head.text_content().strip() if head is not None else "?"
        body = text_of(it)
        # 同一句在卡内出现两次（题干重复）
        sents = [s for s in SENT_SPLIT.split(body) if len(s) >= 12]
        dup = {s for s in sents if sents.count(s) > 1}
        if dup:
            errs.append(f"{tag}: 同一句重复 {list(dup)[:1]}")
        # 选项行没拆开：同一 div.opt 里又出现 A．…B．
        for opt in it.iter("div"):
            if "opt" not in (opt.get("class") or ""):
                continue
            t = opt.text_content()
            if len(re.findall(r"[A-D]\s*[．.]", t)) > 1:
                errs.append(f"{tag}: 选项未分行 {t[:24]!r}")
        # 结构完整性
        for key in ("学生作答", "参考答案", "同类题训练"):
            if key not in body:
                errs.append(f"{tag}: 缺「{key}」")
        # 归因必须自包含：不能依赖“上次怎么写的/转录改成了什么”这类会话上下文
        for fld in it.iter("div"):
            if "field" not in (fld.get("class") or ""):
                continue
            k = fld.find("span")
            ktext = (k.text_content() if k is not None else "").strip()
            if not ktext.startswith("为什么错"):
                continue
            cause = text_of(fld)
            for meta in META_CAUSE:
                if meta in cause:
                    errs.append(f"{tag}: 归因依赖上下文（出现「{meta}」），要写成本身能读懂的句子")
                    break

    # 练习题内联表格：预填跨单元格、预填内含表格分隔符、行内列数不一致
    for ti, tb in enumerate(doc.iter("table")):
        rows = [tr for tr in tb.iter("tr")]
        for ri, tr in enumerate(rows):
            for cell in tr.xpath("./td|./th"):
                txt = "".join(cell.itertext())
                if txt.count("〔") != txt.count("〕"):
                    errs.append(f"表{ti} 第{ri}行: 预填括号不闭合 {txt[:24]!r}")
                for m in re.finditer(r"〔参考答案：([^〕]*)〕", txt):
                    if "｜" in m.group(1) or "；" in m.group(1):
                        errs.append(f"表{ti} 第{ri}行: 预填内含表格分隔符 {m.group(1)[:24]!r}")
        for span in tb.xpath(".//span[contains(@class,'prefill')]"):
            if span.xpath(".//td|.//th"):
                errs.append(f"表{ti}: 预填 span 跨单元格")

    # 表格列数一致
    for ti, tb in enumerate(doc.iter("table")):
        rows = [tr for tr in tb.iter("tr")]
        widths = {len(tr.findall("td")) + len(tr.findall("th")) for tr in rows}
        if len(widths) > 1:
            errs.append(f"第 {ti} 个表格列数不一致：{sorted(widths)}")
    return errs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch", default="")
    ap.add_argument("--html", default="")
    args = ap.parse_args()
    targets: list[Path] = []
    if args.html:
        targets.append(Path(args.html))
    if args.batch or not args.html:
        batch = find_batch_dir(args.batch or None)
        targets += sorted(batch.glob("05-report/*/report.html"))
    if not targets:
        raise SystemExit("给 --batch 或 --html（也可以先把报告渲染出来）")
    bad = 0
    for p in targets:
        errs = check(p)
        if errs:
            bad += 1
            print(f"[失败] {p}")
            for e in errs[:20]:
                print("   -", e)
        else:
            print(f"[通过] {p}")
    print("结论：" + ("未通过" if bad else "通过"))
    return 2 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
