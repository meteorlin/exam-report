---
name: exam-report
description: 把一份试卷与一批学生答题卡做成每个学生一份的单文件 HTML 学情报告。试卷可以是图片、PDF 或 DOCX；DOCX 直接读文字与内嵌图片，PDF 先读文字层，图片或扫描件才走 OCR。逐空判分、错因归因、同考点变式与热力图。全程本地、纯 CPU，识别由多模态主模型完成，脚本只做切图、校验、判分汇总与渲染。
---

# 学情报告 skill

把一份试卷和一批答题卡做成每个学生一份的学情报告。试卷源按类型分支：DOCX 直接读文字与内嵌图片，PDF 先读文字层，图片或扫描件才走 OCR；卷面图表与答题卡逐空都按 L0 到 L3 裁图，识别走三步，判分逐空，报告单文件，全程本地。

## 这个 skill 的结构

一组可拆开执行的环节：建立运行、试卷结构化（含图表四级裁图）、跨年题库抽取、三步识别（含答题卡逐空四级裁图）、判分、归因配题、报告、冻结自检、强校验。每个环节有自己的输入、产出与校验，可以单独跑；本批按顺序串起来。环节之间只靠文件交接，不共享内存状态。

## 什么时候用

1. 手头有试卷（图片、PDF 或 DOCX）和一批学生答题卡照片，要做学情报告。
2. 需要逐空得分、错因归因、同考点变式、按题号与考点的热力图。
3. 不接受整页图直接送模型、不接受降分辨率换速度、不接受模型直接写 HTML。

## 默认执行策略

用户只说“从试卷抽题、解析这些学生的答题卡、分别给报告”时，默认按完整流程跑到每个学生一份报告并通过 `verify_pack`，不要停在试卷结构化或裁图阶段，也不要等用户逐步催。

答题卡识别走三步：网格读数、区段转录、整页校验。主链路只看 `grid_page.py` 出的一套网格图（1 张整页加若干分块图，分块图自带绝对坐标标签），一次读出每个空的格子并落 `work/grids-<学生>.json`，由 `fine_parts.py` 机械裁块；读数只有一次，不调测量或试裁工具反复校准，不自己切图放大，`check_reading.py` 会把自造切片抓出来。区段 subagent 拿到锁死的小图，只做转录和块级判定；主链路最后整页叠框回看一次，只改被报出来的块。不要退回“先粗候选、区段自己裁、再两遍比”的多次往返。

区段按 `paper.xml` 的题组起：`type="choice"` 合成一个区段，每道主观题各一个区段；题号、题数从 `paper.xml` 取，不按固定题号写死。一个区段一个 subagent，扁平并行，不让 subagent 再派下一层。

并行是硬要求，不允许串行回退：一个 task 必须一个 subagent；平台并发上限是 8 就分波，但不得让一个 agent 串行跑多个区段。不能启动 subagent 时直接报 `parallel unavailable` 并停止，不准退回串行。主链路必须写 `02-scan/dispatch.json`，每个 task 记录 `subagent`、`start`、`end`；没有 dispatch 记录，后续合并/verify 直接拒绝。

同一份卷子只选一种源：DOCX/DOC > 可解析 PDF > 扫描 PDF/图片。若 PDF 是双栏拼版、文字层顺序错乱、页码与答题卡年份对不上，改用同卷图片；选源理由写进 `01-paper/source.json` 与 `00-run.log`。有多个年份时，以学生答题卡所在年份为准选卷，不把所有年份混进一次 run。

`题库` 是用户提供的外部资产；没有题库时配题写 `gap`，不阻塞报告。强校验只在用户明确要求或验收要求写明时执行；交付前至少跑 `verify_pack`。

## 路由

| 环节 | 单独跑的场景 | 需要什么 | 产出 | 入口 |
| --- | --- | --- | --- | --- |
| 建立运行与登记输入 | 新批次开始，或只换输入 | 用户提供的卷面、答案、答题卡路径 | 运行目录、`inputs.json`、答案页图 | [00-run](workflow/00-run.md) |
| 试卷结构化 | 只补或改试卷结构、答案有改动 | 卷面页图、答案页图 | `paper.xml`、按 L0 到 L3 裁好的图表、`figures.json` | [01-paper](workflow/01-paper.md) |
| 题库抽取 | 新一年真题入库，或补全往年 | 用户提供的历年真题 PDF/DOCX | 用户指定题库目录下 `<年份>/paper.xml`、图表 | [01b-bank](workflow/01b-bank.md) |
| 三步识别 | 只重识别某个学生或某一页 | `paper.xml`、答题卡图 | 网格图、`grids-<学生>.json`、锁死的逐空块与小图、每段一份 `transcribe-section`、`verify`、整页 `overlay` | [02-recognition](workflow/02-recognition.md) |
| 判分 | 只重判某个学生或某个空 | `paper.xml`、转录 | `score.xml`、`scores.json` | [03-score](workflow/03-score.md) |
| 归因与配题 | 只补错因或变式 | `scores.json`、`paper.xml` | `analysis.xml`（含聚类） | [04-analysis](workflow/04-analysis.md) |
| 报告 | 只重渲染，或改文案 | `scores.json`、`analysis`、`paper.xml`、块 | `report.xml`、每生一份 `05-report/<姓名>/report.html` | [05-report](workflow/05-report.md) |
| 冻结与自检 | 任何阶段之后要定稿 | 已完成的运行目录 | `freeze.json`、`packet.md` | [06-freeze](workflow/06-freeze.md) |
| 强校验 | 用户要求时 | 冻结后的运行目录 | `review-*.md` | [07-review](workflow/07-review.md) |

## 资产

| 需要 | 位置 |
| --- | --- |
| 输出结构 | [schema](schema)，八份 v1 xsd |
| 模型提示词 | [prompts](prompts)，按阶段对应 |
| 脚本 | [scripts](scripts) |
| 评审清单 | [templates/review-checklist.md](templates/review-checklist.md) |
| 图表与逐空裁剪协议 | [workflow/crop-protocol.md](workflow/crop-protocol.md) |
| 跨年题库 | 由用户提供，放在 skill 外；skill 不内置、不写入 |
| 全局约束、串联顺序、通过线 | [workflow/README.md](workflow/README.md) |
| 排错与已知取舍 | [workflow/troubleshooting.md](workflow/troubleshooting.md) |

## 怎么开始

只做其中一步：按上表打开对应 workflow，文件开头的「单独运行」写了前置输入与命令。

跑完整批：先读 [workflow/README.md](workflow/README.md) 的「独立运行与串行」，再按阶段顺序执行 00、01、01b、02 到 07。

