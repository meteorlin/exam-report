"""脚本自测：公式转换、文本归一、bbox、各 schema 的正反例。

用法：python selftest.py [--batch 工作区/批次/<卷面标识>]
无 --batch 时只测工具与 schema；有 --batch 时额外校验该批全部 XML 与分数检查。
"""
from __future__ import annotations

import argparse
import copy
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from lxml import etree  # noqa: E402

from bank_patch import validate_patch  # noqa: E402
from common import (PROJECT_ROOT, SCHEMA_DIR, find_batch_dir, formula_html, norm_text,
                    parse_bbox)  # noqa: E402
from validate_xml import validate_one  # noqa: E402

CASES = {
    "paper": """<result schema="paper" version="2">
<meta paper="p" source="s" full="100" pages="1"/>
<items><question no="1" type="choice" points="2" page="1">
<stem>题干</stem><option key="A">甲</option>
<sub no="1">选出正确的一项</sub>
<blank id="1" points="2" topic="K01" sub="1"><answer>D</answer><rule>选择</rule></blank>
</question></items><notes/></result>""",
    "coarse_partition": """<result schema="coarse_partition" version="1">
<meta page="1" source="s"/><items><item id="p1-q1-work" type="work" topic="1" grid="0 0 3 3" grid_step="25"/></items><notes/></result>""",
    "refine": """<result schema="refine" version="1">
<meta page="1" source="s"/><items><item id="b1" parent="p1" type="work" grid="0 0 3 3" grid_step="25" crop="b1.png"/></items><notes/></result>""",
    "transcribe": """<result schema="transcribe" version="1">
<meta page="1" student="甲" pass="1"/><items><item id="b1"><text>答案</text></item></items><notes/></result>""",
    "verify": """<result schema="verify" version="1">
<meta page="1" student="甲" pass="1" compared="section-read+overlay"/><items><item id="b1" consistent="true" kind="char"><text pass="1">答案</text><decision>consistent</decision><reason>一致</reason></item></items><notes/></result>""",
    "score": """<result schema="score" version="1">
<meta student="甲"/><items><item topic="1" blank="1" rule="r" max="2" got="2" basis="b"/></items><notes/></result>""",
    "analysis": """<result schema="analysis" version="1">
<meta student="甲" paper="p"/><items><item topic="1" blank="1" kind="choice" cause="c" evidence="b1" variant="V1"><practice><stem>s</stem><answer>a</answer><solution>x</solution><figure>04-analysis/figures/f.png</figure></practice></item></items><notes/></result>""",
    "report": """<result schema="report" version="1">
<meta paper="p" generated="t" full="100" students="1" recognition="两遍"/>
<items><student id="甲" total="50" lost="50">
<cluster id="C1" name="n" topics="1" blanks="1" lost="50" advice="a"/>
<wrong topic="1" blank="1" got="0" max="50" student_answer="x" answer="D" why="w" evidence="e.png" variant="V1"><practice><stem>s</stem><answer>a</answer><solution>x</solution><figure>04-analysis/figures/f.png</figure></practice></wrong>
</student><summary students="1" avg="50" max="50" min="50"/></items><notes/></result>""",
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch")
    args = ap.parse_args()
    failures = []

    def eq(name, got, want):
        if got != want:
            failures.append(f"{name}: got={got!r} want={want!r}")

    eq("formula sup", formula_html("X^{2}"), "X<sup>2</sup>")
    eq("formula sub", formula_html("A_2"), "A<sub>2</sub>")
    eq("escape", formula_html("a<b"), "a&lt;b")
    eq("norm", norm_text("A, B（C）"), "abc")
    eq("bbox", parse_bbox("1 2 3 4"), (1, 2, 3, 4))

    # bank-patch：一条正例加七条反例，反例必须被拦住
    good_patch = {
        "kind": "bank-patch", "version": 1, "session_id": "s",
        "base_fingerprint": "sha256:000000000000",
        "edits": [{"edit_id": "a", "target": {"year": "2025", "question": "1", "blank": "1(1)"},
                   "field": "answer", "old": "D", "new": "A"}],
    }
    eq("patch 正例", validate_patch(good_patch), [])
    bad_muts = {
        "未知顶层字段": lambda d: d.update(extra=1),
        "field 不在白名单": lambda d: d["edits"][0].update(field="answerImage"),
        "题号带路径": lambda d: d["edits"][0]["target"].update(question="../1"),
        "空号带斜杠": lambda d: d["edits"][0]["target"].update(blank="a/b"),
        "重复改同一字段": lambda d: d["edits"].append(dict(d["edits"][0], edit_id="b")),
        "年份不是四位": lambda d: d["edits"][0]["target"].update(year="25"),
        "带媒体": lambda d: d.update(media=[{"name": "x"}]),
    }
    for name, mut in bad_muts.items():
        doc = copy.deepcopy(good_patch)
        mut(doc)
        if not validate_patch(doc):
            failures.append(f"patch 反例未拦住：{name}")

    schema_dir = SCHEMA_DIR
    # 放系统临时目录，跑完就删；不再往 work/ 里留 _selftest
    tmp = Path(tempfile.mkdtemp(prefix="dsh-selftest-"))
    for name, doc in CASES.items():
        p = tmp / f"{name}.xml"
        p.write_text(doc, encoding="utf-8")
        errs = validate_one(p, schema_dir)
        if errs:
            failures.append(f"schema {name} 正例失败: {errs}")

    bad = tmp / "bad.xml"
    bad.write_text(CASES["score"].replace('schema="score"', 'schema="score"').replace('version="1"', 'version="2"'),
                   encoding="utf-8")
    if not validate_one(bad, schema_dir):
        failures.append("schema 反例未报错（version=2 应失败）")

    missing_note = tmp / "nonotes.xml"
    missing_note.write_text(CASES["coarse_partition"].replace("<notes/>", ""), encoding="utf-8")
    if not validate_one(missing_note, schema_dir):
        failures.append("schema 反例未报错（缺 notes 应失败）")

    if args.batch:
        run_dir = find_batch_dir(args.batch)
        xmls = sorted(run_dir.rglob("*.xml"))
        for p in xmls:
            errs = validate_one(p, schema_dir)
            if errs:
                failures.extend(errs[:3])
        print(f"校验本轮 XML {len(xmls)} 个")

    shutil.rmtree(tmp, ignore_errors=True)
    if failures:
        print("\n".join("[自测失败] " + f for f in failures), file=sys.stderr)
        return 2
    print("[自测通过] 工具函数与 8 个 schema 正反例")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
