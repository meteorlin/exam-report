# 流程索引

本目录按环节拆分。每个环节都能单独跑，只要它的输入已存在；本批只是把这些环节串起来。SKILL.md 只做介绍与路由。

## 环节表

| 顺序 | 环节 | 单独运行需要的输入 | 产出 | 入口 |
| --- | --- | --- | --- | --- |
| 0 | 建立运行 | 用户给的试卷、答案、答题卡路径 | 运行目录、`inputs.json`、答案页图 | `00-run.md` |
| 1 | 试卷结构化 | 卷面页图、答案页图 | `paper.xml`、L3 通过的 `figures/`、`figures.json` | `01-paper.md` |
| 1b | 题库抽取 | 用户给的历年真题 PDF/DOCX | 用户指定题库目录下 `<年份>/paper.xml`、图表 | `01b-bank.md` |
| 2 | 三步识别 | `paper.xml`、答题卡图 | 主链路锁死的逐空块与小图、每段一份 `transcribe-section`、`verify`、整页 `overlay` | `02-recognition.md` |
| 3 | 判分 | `paper.xml`、区段转录 `transcribe-section-*.xml`（可选 `verify`） | `score.xml`、`scores.json` | `03-score.md` |
| 4 | 归因与配题 | `scores.json`、`paper.xml` | `analysis.xml`（含聚类） | `04-analysis.md` |
| 5 | 报告 | `scores.json`、`analysis`、`paper.xml`、块 | `report.xml`、每生一份 `05-report/<姓名>/report.html` | `05-report.md` |
| 6 | 冻结与自检 | 已完成的运行目录 | `freeze.json`、`packet.md` | `06-freeze.md` |
| 7 | 强校验 | 冻结后的运行目录 | `review-*.md` | `07-review.md` |

提示词在 `../prompts/`，与环节一一对应；校验清单位于 `../templates/review-checklist.md`。故障排查与已知取舍见 `troubleshooting.md`。图表按 L0 到 L3 四级裁、答题卡逐空按网格一次读数，两个口径都写在 `crop-protocol.md`。

## 独立运行与串行

1. 每个流程文件开头有「单独运行」，写清前置输入、命令、产出与下游用途；输入齐全时不必先跑前面的环节。
2. 环节之间只靠文件交接。重跑某一环节后，依赖它的下游结果要重算，已冻结的结论作废。
3. 识别可以按学生、按页单独跑；判分可以按学生单独跑；报告默认按批次装配，单生重渲染要求该生的 `analysis.xml` 已存在。
4. 串行只用于跑完整批：0 到 7 依次执行，每一步先过本环节的闸门。

## 全局约束

1. 试卷输入可以是图片、PDF 或 DOCX，同一份只选一种；答题卡仍是图片目录，除图片外的文件不参与识别。答案 PDF 转图，转换记入 `00-run.log`。
2. 识别只写图上看得见的。识别环节不读答案文件，答案与转录分开存放。
3. 名为「Agent不允许读取」的目录不读、不写、不列，脚本里也不出现该路径。
4. 单份材料五分钟。超时先查链路，不靠等待。
5. 每轮新建 `runs/<时间戳>-<卷面标识>`，不复用旧产物。跨轮资产只有用户提供的考点枚举表、题库与本 skill；没有全局 `work/` 目录。每轮所有临时脚本、网格、叠框图、试裁图都放 `runs/<ts>/work/`，随这一轮一起丢弃。subagent 除用户给的输入、`skill/` 与当轮 `runs/<ts>/` 外看不到其他目录。
6. 模型输出一律 XML，按本 skill 的 `schema/` 校验；失败整体作废、按同一提示词重试一次，再失败记 `notes` 并停。

## 一次完整运行

1. 在项目根执行 `00-run.md` 的登记命令，拿到运行目录。
2. 按 `01-paper.md` 写试卷结构并校验。
3. 对每个学生的每一页执行 `02-recognition.md` 的三步：主链路在一张网格图上一次读出全部空的格子、脚本按格子裁块、区段 subagent 转录兼判块、主链路整页叠框回看只改被报出来的块；卷面图表已在 01 按 L0 到 L3 裁好，02 不重复裁整页。
4. 按 `03-score.md` 写逐空判分并汇总。
5. 按 `04-analysis.md` 写归因、配题与聚类。
6. 按 `05-report.md` 装配并渲染报告，看到一致性检查通过。
7. 按 `06-freeze.md` 冻结并跑机器自检。
8. 用户要求强校验时，按 `07-review.md` 起 watchdog 与两个空上下文 subagent。

每次修改产物后，冻结与评审都要重来；不要拿旧结论当新产物的通过结论。

## 通过线

| 检查 | 判据 |
| --- | --- |
| 格式 | 所有 XML 通过 xsd；单轮 schema 版本不混用 |
| 识别 | 格子由主链路在网格图上一次读出、落 `grids-<学生>.json`；每块一条转录加一条块级判定；`pack_verify` 未决块为零，整页叠框回看无漏块、无串行 |
| 判分 | 采分点合计等于题分；空答 0 分；判分与理由一致 |
| 同源 | 总分、热力图、聚类表由逐题数据现算；总分加可提分等于 100 |
| 交付 | 单文件 HTML，图片 base64 内嵌，断网可读 |
| 冻结 | 60 秒窗口内修改时间与 SHA256 不变 |
| 校验 | 两个空上下文 subagent 都无阻断项 |

## 产物落位

```
runs/<时间戳>-<卷面标识>/
  00-run.log、00-env.json、00-run-summary.json
  01-paper/paper.xml、answers/、pages/、inputs.json
  02-scan/<姓名>/coarse-part-*.xml、refine-part-*.xml、coarse-p*.xml、refine-p*.xml、blocks/、
                  transcribe-section-<区段>.xml、verify/page*.xml、overlay-p*.png
  work/grid-<姓名>-p<页>.png、grids-<姓名>.json、sheets/、brief-*.md、decisions-*.json
  03-score/<姓名>/score.xml、scores.json、heatmap.csv、topics.csv
  04-analysis/<姓名>/analysis.xml
  05-report/report.xml、report.html、teacher.txt
  06-review/freeze.json、packet.json、packet.md、review-*.md、watchdog.log、adjudication/
```

