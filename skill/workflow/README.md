# 流程索引

本目录按环节拆分。每个环节都能单独执行，只要它的输入已存在；本批只是把这些环节串起来。SKILL.md 只做介绍与路由。

## 环节表

| 顺序 | 环节 | 单独运行需要的输入 | 产出 | 入口 |
| --- | --- | --- | --- | --- |
| 0 | 建运行前：部署版面引擎 | Python 3.11–3.14；联网或本地 MinerU 环境 | 项目根 `.exam-layout/mineru/` 的 venv、Layout 权重、`config.json` | `00-setup.md` |
| 0a | watchdog 审计（每关一次） | 运行目录、各阶段产物 | `00-watchdog.md` 偏差表 | `00-watchdog.md` |
| 0b | 建立运行 | 用户给的试卷、答案、答题卡路径 | 运行目录、`inputs.json`、答案页图 | `00-run.md` |
| 1 | 试卷结构化 | 卷面页图、答案页图 | `paper.xml`、L3 通过的 `figures/`、`figures.json` | `01-paper.md` |
| 1b | 题库抽取 | 用户给的历年真题 PDF/DOCX | 用户指定题库目录下 `<年份>/paper.xml`、图表 | `01b-bank.md` |
| 2 | OCR 题块、空号清单与逐块读数 | 答题卡图、`paper.xml`、可选 OCR | `ocr.json`、`checklist-p*.json`、题块图、`read-p*.json`、`coverage-p*.json`、`transcribe-section-*.xml` | `02-recognition.md` |
| 3 | 判分 | `paper.xml`、区段转录 `transcribe-section-*.xml`（可选 `verify`） | `score.xml`、`scores.json` | `03-score.md` |
| 4 | 归因与配题 | `scores.json`、`paper.xml` | `analysis.xml`（含聚类） | `04-analysis.md` |
| 5 | 报告 | `scores.json`、`analysis`、`paper.xml`、块 | `report.xml`、每生一份 `05-report/<姓名>/report.html` | `05-report.md` |
| 6 | 冻结与自检 | 已完成的运行目录 | `freeze.json`、`packet.md` | `06-freeze.md` |
| 7 | 强校验 | 冻结后的运行目录 | `review-*.md` | `07-review.md` |
| 旁路 | 题库浏览与补丁 | 题库目录；老师导出的 `.bankpatch` | `_ui/bank-view.html`、落盘记录 | `08-edit.md` |
| 旁路 | 用户帮助（help） | 运行目录（可无） | 可介入环节清单、页面路径、当前进度 | `../HELP.md`、`../scripts/help.py` |

提示词在 `../prompts/`，与环节一一对应；校验清单位于 `../templates/review-checklist.md`。故障排查与已知取舍见 `troubleshooting.md`。卷面图表先取版面候选再按 L1 到 L3 确认；答题卡按 OCR 题块、`paper.xml` 空号清单与两遍逐块读数，两个口径都写在 `crop-protocol.md`。

## 独立运行与串行

1. 每个流程文件开头有「单独运行」，写清前置输入、命令、产出与下游用途；输入齐全时不必先执行前面的环节。
2. 环节之间只靠文件交接。重新执行某一环节后，依赖它的下游结果要重算，已冻结的结论作废。
3. 识别可以按学生、按页单独执行；判分可以按学生单独执行；报告默认按批次装配，单生重渲染要求该生的 `analysis.xml` 已存在。
4. 串行只用于运行完整批次：0 到 7 依次执行，每一步先过本环节的闸门。

## 全局约束

1. 试卷输入可以是图片、PDF 或 DOCX，同一份只选一种；答题卡仍是图片目录，除图片外的文件不参与识别。答案 PDF 转图，转换记入 `00-run.log`。
2. 识别只写图上看得见的。识别环节不读答案文件，答案与转录分开存放。
3. 名为「Agent不允许读取」的目录不读、不写、不列，脚本里也不出现该路径。
4. 单份材料五分钟。OCR 单页 1.3 到 1.7 秒，题块裁图毫秒级，模型只读题块不读整页；全流程控制在 2 到 3 分钟；超时先查链路，不靠等待。
5. 每轮新建 `runs/<时间戳>-<卷面标识>`，不复用旧产物。跨轮资产只有用户提供的考点枚举表、题库、本 skill 与项目根 `.exam-layout/mineru/` 的版面引擎；没有全局 `work/` 目录。每轮所有临时脚本、OCR 图、题块图、试裁图都放 `runs/<ts>/work/` 或 `02-scan/<学生>/`，随这一轮一起丢弃。subagent 除用户给的输入、`skill/` 与当轮 `runs/<ts>/` 外看不到其他目录。
6. 模型输出一律 XML，按本 skill 的 `schema/` 校验；失败整体作废、按同一提示词重试一次，再失败记 `notes` 并停。

## 一次完整运行

0. 接到需求先起 watchdog：语义审计 subagent 一个（按 `prompts/00-watchdog.md`），机器审计用 `watchdog.py --audit`。
1. 首次使用先按 `00-setup.md` 部署版面引擎与 OCR；`layout_setup.py --check` 与 `ocr_setup.py --check` 都退出码 0 才继续。
2. 在项目根执行 `00-run.md` 的登记命令，拿到运行目录。
3. 按 `01-paper.md` 写试卷结构并校验；每页先执行 `page_layout.py paper` 拿题目区与图表候选。
4. 对每个学生的每一页执行 `02-recognition.md`：`page_layout.py detect` 出 Layout 区域 → `ocr_page.py` 出 OCR 标签与子空候选 → `page_blocks.py` 先抽子空、再切题块、生成空号清单与题块图，并核对 Layout `crosscheck.ok` → 第一遍逐块读数 → 第二遍独立读数 → `read_store.py` 校验覆盖、合并两遍、交叉 OCR，写 `read-p<页>.json` 与 `verify`。OCR 与 Layout 都是必需步骤。
5. 按 `03-score.md` 写逐空判分并汇总。
6. 按 `04-analysis.md` 写归因、配题与聚类。
7. **按 `05b-review.md` 生成批次审阅页，供教师逐空校对转录**：`review_ui.py` 生成页面 → 教师完成修改并导出 `.reviewpatch` → `apply_review_patch.py` 落盘（重判并重出报告）；随后按新转录重判相关空格、重写其 `cause`，再执行 `score.py` 与 `rerender.py`。本环节位于报告生成之前，教师核对完成后才产出第一版报告。
8. 按 `05-report.md` 装配并渲染报告，看到一致性检查通过（补丁落盘时 `rerender.py` 已经生成过一版；改过判分或归因才需要重新执行）。
9. 按 `06-freeze.md` 冻结并执行机器自检。
10. 每个阶段闸门后执行一次 `watchdog.py --audit --stage <阶段>`，偏差清零再进下一步；交付前 `--stage 6` 必须退出码 0。
11. 用户要求强校验时，按 `07-review.md` 起两个空上下文 subagent。

每次修改产物后，冻结与评审都要重来；不得拿旧结论当新产物的通过结论。

## 通过线

| 检查 | 判据 |
| --- | --- |
| watchdog | 每个阶段闸门后有一份 `00-watchdog.md`，四列齐全；交付前 `watchdog.py --audit --stage 6` 退出码 0 |
| 格式 | 所有 XML 通过 xsd；单轮 schema 版本不混用；paper 为 v2 |
| 小问 | `paper.xml` 里每空有 `sub`、每个 `sub` 有文本；`stem` 里不再串着小问标记；卡片按小问逐行 |
| 配题带图 | 引自题库且题库该题有图的变式，`practice/figure` 非空且文件存在；`verify_pack --bank` 与 `watchdog --stage 4` 都查 |
| 空答 | 空答＝没有任何可见作答；作图空画了东西要写 `empty:false` + `text:(作图)`，报告里不得出现「（空答）」 |
| 版面 | 试卷 `page_layout.py paper` 退出码 0；答题卡 `page_layout.py detect` 与 `ocr_page.py` 退出码 0；`page_blocks.py` 退出码 0，`crosscheck.ok=true` |
| 识别 | `read-p<页>.json` 覆盖清单全部空号，无重复、无坐标字段；`read_store.py` 退出码 0；`verify/page<页>.xml@compared` 为 `pass1-vs-pass2` |
| 空答 | 空答由模型按清单写 `empty`，两遍文本不一致进复核；不像素判空，不按作答线判空；画图空标 `drawing` |
| 两遍读数 | 每页 `verify/page<N>.xml@compared` 必须是 `pass1-vs-pass2`；只有一遍读数 `score.py` 拒绝出分 |
| 裁决 | 两遍不一致的空有裁图、有 `decision=resolved`，`meta@consistent` 与条目一致 |
| 判分 | 采分点合计等于题分；空答 0 分；判分与理由一致 |
| 同源 | 总分、热力图、聚类表由逐题数据现算；总分加可提分等于 100 |
| 配图来源 | `figures.json` 每条有 `source_image`，且落在 `inputs.json` 登记的试卷源内；换源即阻断 |
| 交付 | 单文件 HTML，图片 base64 内嵌，断网可读 |
| 题库 | `bank_check.py --bank <题库>` 退出码 0；缺答案的空必须在 `source.json` 登记 |
| 冻结 | 60 秒窗口内修改时间与 SHA256 不变 |
| 校验 | 两个空上下文 subagent 都无阻断项 |

## 产物落位

```
<项目根>/.exam-layout/mineru/       # 首次部署，固定目录，不在 skill 内
  venv/、models/MinerU-4_models_onnx/Layout/、OCR/、config.json

runs/<时间戳>-<卷面标识>/
  00-run.log、00-env.json、00-run-summary.json
  01-paper/paper.xml、answers/、pages/、inputs.json、page-layout-p<页>/
  02-scan/<姓名>/layout-p<页>/regions.json
                  ocr-p<页>/ocr.json、ocr-overlay.png
                  blocks-p<页>/checklist-p<页>.json、blocks.json、blocks/q<题号>.png、blocks/choice.png
                  read-p<页>.json、coverage-p<页>.json、parts.json
                  transcribe-section-*.xml、verify/page*.xml
  work/read-<姓名>-p<页>.json、read-<姓名>-p<页>-pass2.json
  03-score/<姓名>/score.xml、scores.json、heatmap.csv、topics.csv
  04-analysis/<姓名>/analysis.xml
  05-report/report.xml、report.html、teacher.txt
  06-review/freeze.json、packet.json、packet.md、review-*.md、watchdog.log、adjudication/
```

