#!/usr/bin/env python
"""help：一张「你可以问 / 你会得到」的表，用户一眼看完。

默认只打这张表。要给 agent 用的运行态信息（依赖是否就绪、各路径）在 --check；
完整 18 项能力在 --full；单项 --cap N；机器读 --json；表格版 --markdown。
只读、只用标准库，冻结后也能跑。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import unicodedata
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

import workspace as ws  # noqa: E402  仅标准库
import layout_paths as lp  # noqa: E402  仅标准库

# 用户按什么顺序用（默认 help 先讲这个，再给表）
FLOW = [
    ("执行前确认", "第一个动作：引擎与 OCR、工作区与学科、试卷与答案、答题卡、题库、批次名、卷面资产，逐项确认"),
    ("环境准备", "首次安装版面检测与 OCR 依赖，约 250MB；完成后给出就绪状态"),
    ("题库建设", "提供历年真题建立题库，并生成题库浏览页供核对"),
    ("学情报告", "复用卷面资产，生成批次审阅页校对识别，确认后出报告，并把失分写进本批知识点"),
    ("后续批次", "同一份卷子换班直接复用卷面，历史批次不覆盖"),
]

# 用户最常问的 9 句 + 能拿到什么（默认 help 就这张表）
ASK = [
    ("依赖是否已安装完成？", "执行检查并报告就绪状态；未就绪给出安装步骤"),
    ("第一次执行前要确认什么？", "给出七项清单：引擎与 OCR、工作区与学科、试卷与答案、答题卡、题库、批次名、卷面资产"),
    ("题库与报告的位置？可否查看？", "给出工作区、题库、学科知识点与各批次路径；页面可直接打开"),
    ("升级是否影响已有题库与报告？", "不影响产物；旧报告不保证兼容，建议先备份工作区"),
    ("分析本次考试并生成学情报告", "先确认输入，再生成批次审阅页校对识别；确认后生成每人报告"),
    ("查看题库或生成题库审阅页", "生成可逐题展开的浏览页；修改时生成编辑页"),
    ("仅生成指定学生的报告", "仅输出指定学生的报告或审阅页"),
    ("修改题库或报告", "识别结果经审阅页批量校对；判分与归因由描述修改点调整"),
    ("知识点索引在哪、怎么更新？", "工作区/学科/<学科>/ 下的知识树与跨批次统计；本批知识点在批次 04-analysis/ 里"),
]

# ---------------------------------------------------------------- 18 项能力（--full 用）
CAPABILITIES = [
    {
        "group": "出报告",
        "key": "report",
        "name": "逐空学情报告（每生一份单文件 HTML）",
        "gives": "report.html：样本与口径、识别提醒、总分与按题号热力图、被扣分考点、按考点聚合、"
                 "聚类与可提分、逐题卡（作答/参考答案/为什么错/答题卡截图/同类题）、两周练法；图片内嵌，断网可读。",
        "says": ["把这份卷子和这两个学生的答题卡做成每人一份学情报告",
                 "2025 真题，答题卡在 data/答题情况/2025，出报告",
                 "给我学生甲和学生乙的学情报告，要能直接发给家长"],
        "edge": "一份卷子一个批次；换卷子就换批次名；采分点按题面估值，不是官方评分细则。",
    },
    {
        "group": "出报告",
        "key": "score",
        "name": "逐空判分（按采分点，不看整页图）",
        "gives": "score.xml、scores.json、heatmap.csv、topics.csv；总分、题分、空分三处可加，空答记 0。",
        "says": ["只重判学生甲的选择题，别动别人",
                 "19(3)① 给一半分，因为他只写了第一步",
                 "算一下两人的总分、每题得分率和考点得分率"],
        "edge": "判分要能指到答题卡裁图；两遍读数不一致的空先裁决，只有一遍读数不出分。",
    },
    {
        "group": "出报告",
        "key": "cause",
        "name": "错因归因 + 同考点变式（可提分）",
        "gives": "每个错空一句自包含的错因（落到他实际怎么写的）+ 一道同考点同题型的变式（题干/答案/带步骤过程）。",
        "says": ["每个错空写清为什么错，再配一道同考点同题型的题，要带解题过程",
                 "他这道题到底错在哪一步，写到他的具体写法上，不要写『该考点薄弱』",
                 "这道错因写得像套话，重写"],
        "edge": "题库没有同考点题时自编并在 gap 写明；不把整页图当练习；变式只换情境不换考点。",
    },
    {
        "group": "出报告",
        "key": "cluster",
        "name": "问题聚类与可提分（标题＝知识板块＋短板）",
        "gives": "3–7 组聚类，标题像「实验设计：变量控制漏项」；每组列出错空、可提分、练法；总分＋可提分＝100。",
        "says": ["把这些错按知识板块和短板归类，标题要让我一眼看出薄弱在哪一步",
                 "不要用『粗心』『没做完』『选择题失分』这种词分类",
                 "聚类名改成『实验设计：变量控制漏项』"],
        "edge": "同一聚类只能落在一个知识板块；空答按所属知识点并入；可提分合计等于失分。",
    },
    {
        "group": "题库",
        "key": "bank",
        "name": "跨年题库入库 + 按考点选题",
        "gives": "工作区/题库/<年份>/paper.xml、figures.json、source.json；逐年覆盖检查；配题优先取同考点同题型原题。",
        "says": ["把这四年的真题收进题库，一年一册",
                 "检查题库有没有覆盖 2022–2025，缺哪年直接说",
                 "配题优先用题库里的原题，同考点同题型"],
        "edge": "题库要每年一册、答案齐全；缺年份只能自编变式并写 gap；题库是用户资产，skill 不自带。",
    },
    {
        "group": "题库",
        "key": "figure",
        "name": "卷面图表按 L1–L3 裁、带图配题",
        "gives": "01-paper/figures/*.png 与 figures.json（bbox、sha256、L3 检查项、候选来源）；变式带图时图随题走。",
        "says": ["题干里的图要带进变式，而且必须就是那道题的图",
                 "这张图坐标轴/图例/单位不全，重新裁",
                 "配题别为了省事把图省掉"],
        "edge": "不从整页图直接送模型；不拿别的题的图顶替；题库该题有图就必须带图（P0）。",
    },
    {
        "group": "质量与可复核",
        "key": "verify",
        "name": "两遍独立读数 + 逐条裁决",
        "gives": "verify/page*.xml、coverage、裁决裁图；两遍文本不一致的空单独列出，放大对照后写回结论。",
        "says": ["同一页读两遍，不一致的空单独挑出来给我看",
                 "这个空两遍读得不一样，放大看看再定",
                 "哪些空是拿不准的，列个清单"],
        "edge": "只有一遍读数不许判分；裁决必须带裁图，不能凭印象。",
    },
    {
        "group": "质量与可复核",
        "key": "pack",
        "name": "交付前自检包 + 冻结（防篡改）",
        "gives": "06-review/packet.md（几十项判据逐条 PASS/WARN/FAIL）、freeze.json（全量文件哈希）。",
        "says": ["跑一遍交付自检，把不过的项列出来",
                 "冻结这一版，之后别再改",
                 "这版能不能交付，给我结论"],
        "edge": "任何产物变动后冻结失效，要重新冻结；没过 verify_pack 不算交付。",
    },
    {
        "group": "质量与可复核",
        "key": "strongreview",
        "name": "强校验（两个独立 subagent 逐条读报告）",
        "gives": "06-review/review-*.md：题干/选项/图/作答/答案/配题是否自洽的四列偏差表。",
        "says": ["做一遍强校验",
                 "找两个独立 reviewer 把两份报告从头读到尾，逐空核对"],
        "edge": "有阻断项要改完重渲染、重冻结、再复读；自读不能顶替独立复读。",
    },
    {
        "group": "质量与可复核",
        "key": "watchdog",
        "name": "过程审计（watchdog，每关一次）",
        "gives": "00-watchdog.md：阶段 / 违反的条款 / 偏差（到学生·页·空号）/ 怎么改，四列齐全才算反馈。",
        "says": ["起个 watchdog 盯流程，每过一关审一次",
                 "这个阶段有没有偷工减料，给我偏差表"],
        "edge": "watchdog 只读，不写产物、不改判分；同一偏差两轮没改掉就停下报告。",
    },
    {
        "group": "交互页面",
        "key": "reviewui",
        "name": "批次审阅页（全批逐空改「学生作答」）",
        "gives": "_ui/review/batch-review.html（全批一页，一个空一行，只有作答可改）；导出 .reviewpatch 后自动重判与重渲染。",
        "says": ["出一份审阅页给我，我要逐空核对",
                 "我要改某个学生某个空的转录",
                 "这个空读错了，是『…』"],
        "edge": "页面只能改学生作答与作图描述；分数、错因、参考答案不在页面改。",
    },
    {
        "group": "交互页面",
        "key": "bankui",
        "name": "题库浏览 / 编辑页",
        "gives": "bank-view.html（只读）、bank-editor.html（编辑，导出 .bankpatch）；题干/选项/小问/答案/解析/图注都能改。",
        "says": ["让我看看题库",
                 "我要改这道题的答案/解析/图注",
                 "把题库里 2025 年的题按考点筛出来给我"],
        "edge": "字段白名单；先过 xsd 与 bank_check，不过整份回滚；换图只支持替换已有图。",
    },
    {
        "group": "运行方式",
        "key": "preflight",
        "name": "执行前确认（第一次跑之前先对一遍）",
        "gives": "一张确认清单：版面引擎与 OCR 是否就绪、工作区位置与学科、试卷与答案、学生答题卡与人数、题库位置与年份、批次名、卷面资产能否复用；确认后写进 工作区/00-preflight.json。",
        "says": ["第一次用，先把环境和工作区、题库、答题卡位置对一遍",
                 "这批活开始之前，我要确认它用的是哪份卷子、哪些学生",
                 "工作区换个位置，题库也换一个"],
        "edge": "未经确认不建批次、不跑识别；未就绪时只能先部署或先做纯文本建库。",
    },
    {
        "group": "运行方式",
        "key": "knowledge",
        "name": "知识点（学科考点表 + 跨批次统计 + 本批知识点）",
        "gives": "工作区/学科/<学科>/考点枚举表.csv 是知识点本体；knowledge.py --build 另出学科级考点树 考点树.md 与跨批次统计 跨批次统计.md；带 --batch 时把这一批的考点覆盖与错因写进 批次/<卷面标识>/04-analysis/知识点.md。",
        "says": ["把这些题按考点和知识板块理一理",
                 "看看这几年这个考点考过什么、学生错在哪",
                 "知识点索引重建一下"],
        "edge": "只读题库与其它批次产物；本批只写 04-analysis/知识点.md，不改判分、归因与报告。",
    },
    {
        "group": "运行方式",
        "key": "setup",
        "name": "首次部署版面与 OCR",
        "gives": "项目根 .exam-layout/mineru/ 的 venv、Layout 权重、OCR 权重；两个 --check 都退出 0 才算就绪。",
        "says": ["第一次用，帮我把版面引擎和 OCR 装好",
                 "换机器了，重新部署一下环境并检查"],
        "edge": "约 230MB 权重，只跑 CPU；两个 --check 不过不能进识别。",
    },
    {
        "group": "运行方式",
        "key": "partial",
        "name": "只重跑其中一步（按学生 / 按页 / 按空）",
        "gives": "只重识别某一页、只重判某几个空、只重渲染报告，其余产物不动。",
        "says": ["只重识别学生乙第二页，别动别的",
                 "只重判这两个空",
                 "只重渲染报告，别重跑识别"],
        "edge": "改识别要重判、重聚类；改判分要重聚类与重渲染；改报告要重冻结。",
    },
    {
        "group": "运行方式",
        "key": "release",
        "name": "准出与版本归档",
        "gives": "_ui/release/recheck-r*.md（审阅历史与报告哈希）、_ui/archive/（上一版报告）。",
        "says": ["准出吧", "把这一版归档，上一版留着"],
        "edge": "准出后仍要冻结；审阅历史为空时准出清单里会写清。",
    },
    {
        "group": "通用性",
        "key": "anycourse",
        "name": "多学科通用 + 考点表按需扩展",
        "gives": "文档、提示词与脚本不绑学科；考点编号来自用户给的枚举表，新考点只增不改。",
        "says": ["这套是物理/生物/历史的，也能用吗",
                 "考点表里没有这个考点，加一条再继续"],
        "edge": "考点枚举表由用户提供，默认放 工作区/学科/<学科>/，也可用 ingest.py --topics 登记或 EXAM_TOPICS 指到别处；"
                "没有表时 topic 写知识板块或编号，verify_pack 把「同一聚类同一板块」标为跳过。",
    },
]

NOT_SUPPORTED = [
    ("整页图直接送模型 / 降分辨率换速度 / 模型直接写 HTML", "设计约束：逐空必须能追溯到裁图，不是可调参数"),
    ("在线批改平台、账号体系、服务端", "报告是本地单文件 HTML，没有服务端"),
    ("直接读 PDF 答题卡", "答题卡只认图片，PDF 要先转图"),
    ("按官方评分细则判分", "默认按题面与官方答案估值；要按细则判分，得把细则给进来"),
    ("读、列、写「Agent不允许读取」目录", "硬规则，脚本里也不出现该路径"),
    ("一轮混多个年份、多份卷子", "一轮一份卷子，混进不同年份会被阻断"),
]


# ---------------------------------------------------------------- 运行态（--check / --json）
def project_root() -> Path:
    for p in (SKILL_DIR, *SKILL_DIR.parents):
        if (p / "data").is_dir() or (p / ws.WORKSPACE_NAME).is_dir() or (p / ".git").exists():
            return p
    return SKILL_DIR.parent


def readiness() -> dict:
    st = lp.status()
    out = {"layout": bool(st.get("ready")), "ocr": False,
           "layout_why": "；".join(st.get("reasons") or []), "ocr_why": ""}
    if not out["layout"]:
        out["ocr_why"] = "版面引擎未就绪，OCR 也跑不了"
        return out
    try:
        import ocr_setup
        py = lp.venv_python()
        ok_w, miss_w = ocr_setup.weights_ok(lp.home())
        ok_d, miss_d = ocr_setup.deps_ok(py) if py.is_file() else (False, ["venv"])
        out["ocr"] = bool(ok_w and ok_d)
        miss = list(miss_w) + list(miss_d)
        out["ocr_why"] = "缺 " + "、".join(miss[:4]) if miss else ""
    except Exception as exc:  # noqa: BLE001
        out["ocr_why"] = f"检查失败：{exc}"
    return out


def find_bank(run: Path | None) -> Path | None:
    return ws.resolve_bank(None)


def find_topics(run: Path | None) -> Path | None:
    try:
        from common import resolve_topics
        return resolve_topics(None, run)
    except Exception:  # noqa: BLE001
        for cand in ((run / "00-topics.json") if run else None,
                     ws.topics_path(), ws.legacy_topics_path(),
                     ws.root() / "考点枚举表.csv", ws.PROJECT_ROOT / "考点枚举表.csv"):
            if cand and Path(cand).is_file():
                return Path(cand)
        return None


def show(p, root: Path) -> str:
    try:
        return str(Path(p).relative_to(root)).replace("\\", "/")
    except (ValueError, TypeError):
        return str(p)


def run_bits(run: Path | None) -> dict:
    if run is None:
        return {"reports": [], "review": None, "packet": None, "checked": 0}
    return {
        "reports": [(d.parent.name, d) for d in sorted((run / "05-report").glob("*/report.html"))],
        "review": (run / "_ui" / "review" / "batch-review.html"),
        "packet": (run / "06-review" / "packet.md"),
        "checked": len(list((run / "02-scan").glob("*/verify/page*.xml"))),
    }


# ---------------------------------------------------------------- 默认：一张表
def dwidth(s: str) -> int:
    """终端显示宽度：CJK / 全角算 2 列。"""
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in s)


def pad(s: str, width: int) -> str:
    return s + " " * max(1, width - dwidth(s))


def print_table() -> None:
    left_w = 30
    line = "─" * 74
    print("exam-report · 学情报告 skill")
    print(line)
    print("使用流程")
    for i, (when, what) in enumerate(FLOW, 1):
        print(f"  {i}. {pad(when, 16)}{what}")
    print(line)
    print(pad("提问", left_w + 1) + "结果")
    print(line)
    for i, (ask, get) in enumerate(ASK, 1):
        print(f"{i} {pad(ask, left_w - 2)} {get}")
    print(line)
    print("识别结果通过批次审阅页批量校对；判分与归因通过描述修改点调整。")
    print("需求可概述，例如「分析 2025 真题，生成学情报告」。")


def print_check(root: Path, run: Path | None) -> None:
    ready = readiness()
    bits = run_bits(run)
    bank = find_bank(run)
    topics = find_topics(run)
    print("依赖：" + ("版面引擎 就绪，" if ready["layout"] else f"版面引擎 未就绪（{ready['layout_why']}），")
          + ("OCR 就绪" if ready["ocr"] else f"OCR 未就绪（{ready['ocr_why']}）"))
    print(f"路径：工作区 {show(ws.root(), root)}；学科 {ws.resolve_subject()}；依赖 {show(lp.home(), root)}；"
          f"题库 {show(bank, root) if bank else '未建'}；考点表 {show(topics, root) if topics else '未提供'}；"
          f"卷面 {len(ws.list_papers())} 份；索引 {'有' if ws.index_path().is_file() else '未建'}")
    batch = ws.latest_batch()
    if batch:
        bits = run_bits(run or batch)
        print(f"最近批次：{show(batch, root)}；报告 {len(bits['reports'])} 份；"
              f"审阅页 {'已出' if bits['review'] and bits['review'].exists() else '未出'}")


# ---------------------------------------------------------------- 其余输出
def print_cap(cap: dict, index: int) -> None:
    print(f"[{index}] {cap['name']}")
    print(f"    给你什么 │ {cap['gives']}")
    for j, s in enumerate(cap["says"]):
        label = "你可以说" if j == 0 else "        "
        print(f"    {label} │ 「{s}」")
    print(f"    边界     │ {cap['edge']}")


def print_full() -> None:
    group = ""
    for i, cap in enumerate(CAPABILITIES, 1):
        if cap["group"] != group:
            group = cap["group"]
            print(f"\n—— {group} " + "-" * max(0, 70 - len(group)))
        print_cap(cap, i)
        print()
    print("—— 做不到 / 不做的 " + "-" * 54)
    for head, why in NOT_SUPPORTED:
        print(f"  · {head} —— {why}")


def print_markdown() -> None:
    print("| 你可以问 | 你会得到 |")
    print("| --- | --- |")
    for i, (ask, get) in enumerate(ASK, 1):
        print(f"| {i}. {ask} | {get} |")
    print("\n## 完整能力清单（维护者）\n")
    group = ""
    for i, cap in enumerate(CAPABILITIES, 1):
        if cap["group"] != group:
            group = cap["group"]
            print(f"\n### {group}\n")
            print("| 能力 | 给你什么 | 你可以这么说 | 边界 |")
            print("| --- | --- | --- | --- |")
        says = "<br>".join(f"「{s}」" for s in cap["says"])
        print(f"| **{i}. {cap['name']}** | {cap['gives']} | {says} | {cap['edge']} |")


def main() -> int:
    ap = argparse.ArgumentParser(description="一张「你可以问 / 你会得到」的表")
    ap.add_argument("--batch", "--run", dest="batch", default="",
                    help="批次目录；不给就取工作区里最近的批次")
    ap.add_argument("--check", action="store_true", help="依赖就绪状态与路径（给 agent 回答用）")
    ap.add_argument("--cap", default="", help="只看一项能力：编号（如 3）或 key（如 cause）")
    ap.add_argument("--full", action="store_true", help="18 项能力全量清单")
    ap.add_argument("--markdown", action="store_true", help="表格版")
    ap.add_argument("--json", action="store_true", help="机器可读")
    args = ap.parse_args()

    root = project_root()

    if args.markdown:
        print_markdown()
        return 0
    if args.full:
        print_full()
        return 0
    if args.cap:
        for i, cap in enumerate(CAPABILITIES, 1):
            if args.cap in (str(i), cap["key"], cap["name"]):
                print_cap(cap, i)
                return 0
        want = "、".join(f"{i}={c['key']}" for i, c in enumerate(CAPABILITIES, 1))
        print(f"[help] 没有这项能力：{args.cap}\n可用的：{want}", file=sys.stderr)
        return 2

    run = None
    if args.batch:
        run = Path(args.batch)
        if not run.is_absolute():
            for cand in (Path.cwd() / run, root / run, ws.batches_dir() / run,
                         ws.batches_dir() / ws.slug(args.batch)):
                if cand.is_dir():
                    run = cand
                    break
        if not run.is_dir():
            print(f"[help] 找不到批次目录：{run}", file=sys.stderr)
            return 2
    else:
        run = ws.latest_batch()

    if args.check:
        print_check(root, run)
        return 0

    if args.json:
        ready = readiness()
        bits = run_bits(run)
        print(json.dumps({
            "skill": "exam-report",
            "skill_dir": str(SKILL_DIR),
            "project_root": str(root),
            "workspace": str(ws.root()),
            "batch": str(run) if run else "",
            "ask": [{"question": q, "you_get": a} for q, a in ASK],
            "ready": ready,
            "paths": {
                "workspace": str(ws.root()),
                "bank": str(find_bank(run) or ""),
                "knowledge": str(ws.subject_dir()),
                "batches": [str(p) for p in ws.list_batches()],
                "layout_home": str(lp.home()),
                "topics": str(find_topics(run) or ""),
                "data": str(root / "data"),
                "reports": [{"student": n, "path": str(p)} for n, p in bits["reports"]],
                "review_page": str(bits["review"]) if bits["review"] and bits["review"].exists() else "",
                "packet": str(bits["packet"]) if bits["packet"] and bits["packet"].exists() else "",
            },
            "capabilities": [{k: c[k] for k in ("group", "key", "name", "gives", "says", "edge")}
                             for c in CAPABILITIES],
            "not_supported": [{"what": h, "why": w} for h, w in NOT_SUPPORTED],
        }, ensure_ascii=False, indent=2))
        return 0

    print_table()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
