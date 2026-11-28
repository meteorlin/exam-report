# -*- coding: utf-8 -*-
"""把 paper.xml 里的 LaTeX 空组 `{}` 清掉（`{}^{18}_{8}O` 会印成「{}188O」）。"""
from __future__ import annotations

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from lxml import etree

for p in sys.argv[1:]:
    path = Path(p)
    tree = etree.parse(str(path))
    root = tree.getroot()
    n = 0
    for el in root.iter():
        if el.text and "{}" in el.text:
            el.text = el.text.replace("{}", "")
            n += 1
        for k, v in list(el.attrib.items()):
            if "{}" in v:
                el.set(k, v.replace("{}", ""))
                n += 1
    tree.write(str(path), pretty_print=True, encoding="UTF-8", xml_declaration=True)
    print(f"{path}: 清掉 {n} 处空组")
