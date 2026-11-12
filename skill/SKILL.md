---
name: exam-report
description: 把一份试卷与一批学生答题卡做成每个学生一份的单文件 HTML 学情报告。试卷可以是图片、PDF 或 DOCX；DOCX 直接读文字与内嵌图片，PDF 先读文字层，图片或扫描件才走 OCR。首次加载时把 MinerU 版面检测部署到 skill 内固定目录；答题卡先由 OCR 与 paper.xml 生成题块与空号清单，再由多模态主模型逐块读文本，脚本负责覆盖对账、判分汇总与渲染。主模型不参与题目定位。逐空判分、错因归因、同考点变式与热力图。全程本地、纯 CPU。
---

# 学情报告 skill

把一份试卷和一批答题卡做成每个学生一份的学情报告。试卷源按类型分支：DOCX 直接读文字与内嵌图片，PDF 先读文字层，图片或扫描件才走 OCR；卷面图表按“版面候选 + L3 回看”裁图，答题卡按“OCR 题块与空号清单 + 逐块读数”识别，判分逐空，报告单文件，全程本地。

## 这个 skill 的结构

一组可拆开执行的环节：部署版面引擎与 OCR、建立运行、试卷结构化（版面候选 + 图表 L3 确认）、跨年题库抽取、子空候选与题块读数、判分、归因配题、报告、冻结自检、强校验。每个环节有自己的输入、产出与校验，可以单独跑；本批按顺序串起来。环节之间只靠文件交接，不共享内存状态。题库与报告之间的配图走同一条链：题库 `figures/` → `04-analysis/figures/` → `practice/figure` → 报告内嵌，缺一环图就到不了学生手里。

## 什么时候用

1. 手头有试卷（图片、PDF 或 DOCX）和一批学生答题卡照片，要做学情报告。
2. 需要逐空得分、错因归因、同考点变式、按题号与考点的热力图。
3. 不接受整页图直接送模型、不接受降分辨率换速度、不接受模型直接写 HTML。

## 首次加载：部署版面引擎与 OCR

版面检测用 MinerU 的 PP-DocLayoutV2 ONNX 模型（约 204MB），OCR 用 PP-OCRv6 ONNX（约 23MB），都跑 CPU。首次加载 skill 时在固定目录部署一次：

```bash
python skill/scripts/layout_setup.py            # 版面引擎：自动选源、只装最小依赖、下 Layout 权重
python skill/scripts/ocr_setup.py --install     # OCR：五个小包 + 两份 ONNX，02 必需
python skill/scripts/layout_setup.py --check    # 就绪退出 0，未就绪退出 3
python skill/scripts/ocr_setup.py --check       # 就绪退出 0，未就绪退出 3
```

版面引擎只装 `mineru` 本体加 numpy/Pillow/lxml/onnxruntime/docvortex 与几个小包，跳过完整依赖求解；pip 的版本自检已关闭（该检查会访问 pypi.org，不通时每条命令空等数分钟）；权重在 modelscope 与 hf-mirror 之间按实测带宽选源。OCR 单独装，不装完整 `mineru`；两个 `--check` 都退出 0 才能进 02。

默认目录是项目根下的 `.exam-layout/mineru/`（`EXAM_LAYOUT_HOME` 可覆盖），里面是 `venv/`、`models/MinerU-4_models_onnx/Layout/PP-DocLayoutV2/inference.onnx` 与 `config.json`。目录在 skill 之外，skill 本身不携带模型与 venv；之后所有版面脚本只读这个目录，不再问用户路径。细节见 [00-setup](workflow/00-setup.md)。

## 默认执行策略

用户只说“从试卷抽题、解析这些学生的答题卡、分别给报告”时，默认按完整流程跑到每个学生一份报告并通过 `verify_pack`，不要停在试卷结构化或裁图阶段，也不要等用户逐步催。

答题卡识别走四步：版面与 OCR、子空候选、题块与清单、两遍逐块读数。`page_layout.py detect` 先出 Layout 区域，做题块覆盖与图表区域的交叉验证；`ocr_page.py` 是必需步骤，用 PP-OCRv6 det+rec 读题号、小问号、空标签与候选文本；`page_blocks.py` 先抽子空候选，再按 OCR 题号行切题块，从 `paper.xml` 生成空号清单，并核对 Layout 的 `crosscheck.ok`；主链路只看题块裁图与清单，按 `prompts/02-read.md` 逐空写 `id/text/empty/flags`，不写任何坐标、带号或比例；同一页再独立读一遍落 `read-...-pass2.json`；`read_store.py` 校验清单覆盖、两遍文本、OCR 交叉，写规范 `read-p<页>.json`、题块截图与 `verify`。空答是文本结果，不由像素判；并排空由清单数量提示，不靠模型数。

识别是否可信由两遍独立读数与清单覆盖比出来：`verify@compared` 必须是 `pass1-vs-pass2`，清单里缺一个空号、重复一个空号、或读数里出现坐标字段，`read_store.py` 都直接失败，不进入判分。

题块按题号起，同一题可能有续页（`续18`）。题号、空号以 `paper.xml` 为准，OCR 标签只用于对齐；OCR 没读出标签的空仍然要在清单里，模型按清单回答。

同一份卷子只选一种源：DOCX/DOC > 可解析 PDF > 扫描 PDF/图片。若 PDF 是双栏拼版、文字层顺序错乱、页码与答题卡年份对不上，改用同卷图片；选源理由写进 `01-paper/source.json` 与 `00-run.log`。有多个年份时，以学生答题卡所在年份为准选卷，不把所有年份混进一次 run。

## 每次任务必须配一个 watchdog

接到需求就同步启动一个 watchdog，不必等用户提。watchdog 是审计者，不是第二个执行者：它只读规则与文件，逐步核对主链路有没有按 skill 做，发现偏差就把偏差表退回主链路要求纠正，改完复跑审计。

1. 两半都要有。机器那半跑 `watchdog.py --run <run> --audit --stage <阶段>`，覆盖能算的判据（输入登记、题分与空分、空答与墨迹、两遍读数、复核口径、配图来源、判分自检、归因覆盖、报告顺序、冻结后被改）；语义那半起一个空上下文 subagent，按 [prompts/00-watchdog.md](prompts/00-watchdog.md) 读运行目录与规则，补上算不出的部分（该看小图的地方有没有真看、归因是不是套话、叙述与截图对不对得上）。
2. 每过一个阶段闸门审一次。偏差表四列：阶段、违反的条款、偏差（到学生/页/空号/文件名）、怎么改（带要重跑的命令）。缺一列不算反馈。
3. 零偏差才能往下走，也才能对用户说「完成」。交付前的 `--stage 6` 必须退出码 0。
4. watchdog 只读，不写产物、不改判分、不替主链路做决定；发现是规则本身缺了，报给主链路与用户，由人决定改不改 skill。同一偏差两轮没改掉就停下报告。

细节与反馈格式见 [00-watchdog](workflow/00-watchdog.md)。

`题库` 是用户提供的外部资产；没有题库时配题写 `gap`，不阻塞报告。强校验只在用户明确要求或验收要求写明时执行；交付前至少跑 `verify_pack`。

## 路由

| 环节 | 单独跑的场景 | 需要什么 | 产出 | 入口 |
| --- | --- | --- | --- | --- |
| watchdog 审计 | 每次任务必备；每过一个阶段闸门跑一次 | 运行目录、各阶段产物 | `00-watchdog.md` 偏差表 | [00-watchdog](workflow/00-watchdog.md) |
| 部署版面引擎与 OCR | 换机器、首次加载、模型损坏 | Python 3.11–3.14；联网或本地 MinerU 环境 | 项目根 `.exam-layout/mineru/` 的 venv、Layout 权重、OCR 权重、`config.json` | [00-setup](workflow/00-setup.md) |
| 建立运行与登记输入 | 新批次开始，或只换输入 | 用户提供的卷面、答案、答题卡路径 | 运行目录、`inputs.json`、答案页图 | [00-run](workflow/00-run.md) |
| 试卷结构化 | 只补或改试卷结构、答案有改动 | 卷面页图、答案页图 | `paper.xml`、题目区与图表候选、L3 通过的图表、`figures.json` | [01-paper](workflow/01-paper.md) |
| 题库抽取 | 新一年真题入库，或补全往年 | 用户提供的历年真题 PDF/DOCX | 用户指定题库目录下 `<年份>/paper.xml`、图表 | [01b-bank](workflow/01b-bank.md) |
| 题块与清单读数 | 只重识别某个学生或某一页 | 答题卡图、`paper.xml`、已部署 OCR 与 Layout | `regions.json`、`ocr.json`、`subblanks`、`checklist-p*.json`、题块图、`read-p*.json`、`coverage-p*.json` | [02-recognition](workflow/02-recognition.md) |
| 判分 | 只重判某个学生或某个空 | `paper.xml`、转录 | `score.xml`、`scores.json` | [03-score](workflow/03-score.md) |
| 归因与配题 | 只补错因或变式 | `scores.json`、`paper.xml` | `analysis.xml`（含聚类） | [04-analysis](workflow/04-analysis.md) |
| 报告 | 只重渲染，或改文案 | `scores.json`、`analysis`、`paper.xml`、块 | `report.xml`、每生一份 `05-report/<姓名>/report.html` | [05-report](workflow/05-report.md) |
| 冻结与自检 | 任何阶段之后要定稿 | 已完成的运行目录 | `freeze.json`、`packet.md` | [06-freeze](workflow/06-freeze.md) |
| 强校验 | 用户要求时 | 冻结后的运行目录 | `review-*.md` | [07-review](workflow/07-review.md) |

## 资产

| 需要 | 位置 |
| --- | --- |
| 版面引擎 | `layout_setup.py` 部署到项目根 `.exam-layout/mineru/`；`page_layout.py` 出区域与候选 |
| OCR 辅助 | `ocr_setup.py` 装 PP-OCRv6 ONNX；`ocr_page.py` 出 `ocr.json` 与标签框 |
| 题块与清单 | `page_blocks.py` 切题块、生成空号清单；`read_store.py` 覆盖对账与落库 |
| 审计 | `watchdog.py`（`--audit` 阶段审计、常驻心跳）+ [prompts/00-watchdog.md](prompts/00-watchdog.md) |
| 输出结构 | [schema](schema)，八份 v1 xsd |
| 模型提示词 | [prompts](prompts)：`00-watchdog`、`01-paper`、`02-read`、`04-transcribe`、`06-score`… |
| 脚本 | [scripts](scripts) |
| 评审清单 | [templates/review-checklist.md](templates/review-checklist.md) |
| 图表与逐空裁剪协议 | [workflow/crop-protocol.md](workflow/crop-protocol.md) |
| 跨年题库 | 由用户提供，放在 skill 外；`bank_figures.py` 配图入库，`bank_check.py` 闸门 |
| 全局约束、串联顺序、通过线 | [workflow/README.md](workflow/README.md) |
| 排错与已知取舍 | [workflow/troubleshooting.md](workflow/troubleshooting.md) |

## 怎么开始

首次使用先跑 `layout_setup.py --check`，确认版面引擎就绪。

只做其中一步：按上表打开对应 workflow，文件开头的「单独运行」写了前置输入与命令。

跑完整批：先读 [workflow/README.md](workflow/README.md) 的「独立运行与串行」，再按阶段顺序执行 00、01、01b、02 到 07。
