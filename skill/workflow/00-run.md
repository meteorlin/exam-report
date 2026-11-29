# 执行前确认与建立批次

## 单独运行

前置：用户给出试卷、答案、学生答题卡的实际路径；没给路径时，数据目录下要有唯一候选。
命令：`preflight.py`（确认）→ `ingest.py`（登记）。
产出：`工作区/00-preflight.json`（confirmed）、`工作区/批次/<卷面标识>/01-paper/inputs.json`、答案页图、`00-env.json`、`00-workspace.json`。
下游：01 到 05 都在这个批次目录里工作。

## 第一步：执行前确认

动手之前先体检、定位，把结果摆给用户逐项确认。脚本只读，唯一写入是确认清单。

```
python skill/scripts/preflight.py --paper <试卷> --answers <答案> --scan <答题卡目录> \
  [--bank <题库>] [--topics <考点枚举表.csv>] [--subject <学科>] [--batch <批次名>]
```

退出码 3 表示清单是 `pending`，此时必须把清单呈现给用户，不得接着建批次。用户逐项确认后，同一条命令加 `--confirm` 再跑一次，退出码 0 才算过。

清单七项：

1. 版面引擎与 OCR 是否就绪。未就绪先部署；本次只做纯文本建库（DOCX 抽题）时，用户同意后加 `--allow-not-ready`。
2. 工作区位置。默认 `<项目根>/工作区`；要换位置就 `--workspace` 或 `EXAM_WORKSPACE`。学科用 `--subject` 指定（默认取工作区登记或 `EXAM_SUBJECT`），决定考点表放 `工作区/学科/<学科>/` 的哪一格。
3. 试卷与答案用哪份文件。数据目录下有多个候选时会列出来，要求用户点名；答案默认取文件名带「答案」的那份。
4. 学生答题卡目录，识别出多少学生、每人几页。目录结构是「每生一个子目录，子目录里是整页图」。
5. 题库位置与已有年份。**没有题库是阻塞项，不是「说明一下」就过**：两条路二选一——把历年真题建库（`01b`），或用户明确说本次不建库，加 `--no-bank` 把这句话记进清单（`bank.mode=self-made`）。只回一句「确认，开始分析」不算同意自编：那是同意输入清单，不是同意放弃题库。`verify_pack.py` 见到成片自编却没有 `bank.mode` 记录会阻断。
6. 批次名。默认取卷面文件名；同名批次已存在时会并进已有学生。换一个班用 `<卷面标识>__<班级>`。
7. 卷面资产。已有就复用、不再重做 01；没有就本班发布。

三项边界：

1. 同一份 PDF 既装试卷又装答案（文档版「含答案卷尾」）时，登记必须给页段：`--paper-pages` / `--answer-pages`。preflight 会在清单里提示。
2. 用户改了其中一项，就换掉对应参数重跑，再确认一次；不得带着未确认的路径往下走。
3. 确认清单是硬闸门：`ingest.py` 见到 `工作区/00-preflight.json` 不是 confirmed 会直接退出。

## 第二步：建立批次

```
python skill/scripts/ingest.py --batch <卷面标识> \
  --paper-source <试卷图片/PDF/DOCX> \
  --answers-source <答案PDF/DOCX> \
  --scan-source <答题卡目录>
```

不给 `--batch` 时用确认清单里的批次名；清单里也没有就取卷面文件名。批次目录是 `工作区/批次/<卷面标识>/`，不带时间戳。

确认过的试卷、答题卡、答案、页段与考点表会从清单里自动沿用，所以确认之后直接 `python skill/scripts/ingest.py` 就能登记，不必再把路径抄一遍；要临时换其中某项，再用对应参数覆盖。

没有指定路径时，`ingest.py` 在数据目录（默认 `<项目根>/data/`，`EXAM_DATA_DIR` 可覆盖）里找唯一候选：文档按扩展名扫，答题目录按「每生一个子目录」的结构认。只有一个候选才自动用，多个候选要求显式传路径。

**同一份 PDF 既装试卷又装答案时**（常见于「文档版（含答案）卷尾」这种文件），必须按页段分开转图，否则答案页会被当成卷面页登记：

```
python skill/scripts/ingest.py --batch <卷面标识> \
  --paper-source "<同一份 PDF>" --paper-pages 1-12 \
  --answers-source "<同一份 PDF>" --answer-pages 13-24 \
  --scan-source <答题卡目录>
```

`--paper-source` 与 `--answers-source` 解析成同一个文件、又没给页段时，`ingest.py` 直接报错退出（退出码 1）并打印两种做法，不会静默把 24 页全记成卷面。另一种做法是先用 `pdfseparate` + `pdfunite`（或 `qpdf --pages`）把答案段抽成单独 PDF 再登记；两条路都会让 `inputs.json` 记成「卷面 12 页 / 答案 12 页 / dropped_tail_pages 空」。

### 换一个班（同一份卷子）

第二个班不重做试卷结构化。批次名写成 `<卷面标识>__<班级>`，`ingest.py` 看到 `工作区/试卷/<卷面标识>/`
就把卷面资产复制进批次的 `01-paper/`（小文件复制，页图与答案页用硬链接共享字节），从 02 开始跑：

```bash
python skill/scripts/preflight.py --paper <同一份试卷> --scan <新班答题卡目录> \
  --batch "<卷面标识>__<班级>" --confirm
python skill/scripts/ingest.py                 # 日志里会出现「复用卷面资产」
python skill/scripts/paper_asset.py --check --batch "工作区/批次/<卷面标识>__<班级>"
```

复用的是 `paper.xml`、图表与页图；判分、归因、报告仍然按班各算一份，互不覆盖。

### 同一批次再交一批学生

同一份卷子、同一个班补交材料，用同一个批次名再跑一次 `ingest.py`，学生并进已有 `inputs.json`，先前登记的学生不丢：

1. 新增学生记「新增学生」，同名学生重登记记「更新」（以新照片为准），本次目录里没有的记「保留既有」。
2. 换卷面（页数或哈希变了）直接拒绝：一份卷子一个批次，换卷面就换批次名，先重跑 preflight。
3. 同一批次重登记某个学生后，该生的 `02-scan` 读数要按新照片重跑，旧报告作废。

### 工作区结构

```text
<项目根>/工作区/
  workspace.json          工作区登记
  00-preflight.json       本次执行的确认清单（pending / confirmed）
  索引.md、index.json     卷面、批次、学生、报告一览（workspace_index.py）
  题库/<年份>/             抽取出来的题目，跨年累加
  学科/<学科>/             学科相关的长期资产：考点枚举表.csv（本体）、考点树.md、跨批次统计.md、knowledge.json
  试卷/<卷面标识>/         卷面资产（paper.xml、figures/、页图、asset.json），跨班复用
  批次/<卷面标识>[__<班级>]/
    00-preflight.json 00-manifest.json 00-workspace.json 00-env.json 00-run.log
    01-paper/ 02-scan/ 03-score/ 04-analysis/ 05-report/ 06-review/ work/ _ui/
    04-analysis/知识点.md   本批知识点与失分
```

批次清单 `00-manifest.json` 记三件事：本批用的卷面资产与哈希、题库路径与年份、考点枚举表路径与哈希。
换一个班时把批次名写成 `<卷面标识>__<班级>`，`ingest.py` 见到卷面资产就直接复制进来，不再转图。

`--batch` 也接受路径：绝对路径、相对当前目录、相对项目根、或工作区里的批次名，四种写法都认。`--run` 是旧写法，仍可传。

## 目标

新建批次目录，登记用户给的试卷、答案与学生答题卡，记录输入类型、页数、原始像素与哈希；一次确认到位，后面不再回头问路径。

## 做什么

0. 先起 watchdog（见 [00-watchdog](00-watchdog.md)）：一个空上下文的语义审计 subagent，之后每过一关让它审一次；机器那半用 `watchdog.py --batch <卷面标识> --audit`。不得等建完批次目录才起，它要能核对确认与登记这一步本身。
1. 跑 `preflight.py`，把清单给用户逐项确认。**这是第一个动作**：不得先用 `Get-ChildItem` 摸目录、不得先抽试卷文本或先写 `paper.xml`。路径没给全就先只带 `--scan`，让 preflight 列候选。
2. 确认两个引擎检查都退出 0，或用户明确本次只做纯文本建库。
3. 确认试卷源、答案源、答题卡目录可读；没给路径时按数据目录的唯一候选。
4. 同一份试卷只选一种源，按优先级：DOCX/DOC > 可解析 PDF > 扫描 PDF/图片。其他格式不混入、不重复登记。
5. DOCX 直接读文字、表格、内嵌图片；PDF 先读文字层，页图只服务图表；只有文字层缺失的扫描件或图片才走 OCR。
6. 带 `--confirm` 重跑 preflight，再执行 `ingest.py` 登记。
7. 需要单独解析文字/内嵌图时：

```
python skill/scripts/extract_paper.py --source <试卷源> --out 工作区/批次/<卷面标识>/01-paper
```

8. 打开 `01-paper/inputs.json`，核对页数、学生数、每张图的宽高与哈希；答案 PDF 页数记在 `conversions`。

输入源以用户当轮给出的路径为准。项目内的说明文件（例如 `ReadMe.md`）与用户指令冲突时，先问用户，不自行换源；同一份卷子的文字与图必须来自同一个文件。`paper.xml` 的 `meta@source` 与 `figures.json` 的 `source_image` 都要落在这套登记源里。

## 常见走偏（实测踩过）

1. **先探索再确认**：接到请求先去 `ls`、去读目录、去检查引擎，最后才想起确认。正确顺序是先跑
   `preflight.py`，它本身就是体检与定位工具，探索目录是它的活。
2. **先抽文本再确认**：`extract_paper_text.py`、`extract_paper.py` 属于 01 阶段，必须等清单 confirmed、
   `ingest.py` 登记完再跑；提前跑等于先把卷面选定了，再让用户确认就没有意义。
3. **在项目根建临时目录**：所有临时产物只许放批次的 `work/`；项目根出现 `work/`、`_tmp/` 就是走偏。

## 并发：哪里必须并行，哪里只能串行

阶段之间有硬依赖，阶段内部的独立单元必须一次发满，不得一个一个来、更不得 `sleep` 轮询等结果（用完成通知）。

| 阶段 | 独立单元 | 要求 |
| --- | --- | --- |
| 01b 题库 | 每年一册 | 四册并行，每册只写自己目录下的 `paper.xml`/`figures.json`/`source.json` |
| 02 识别 | 每生每页 × 两遍 | 一次发满（2 名学生 × 2 页 × 2 遍 = 8 个空上下文 subagent），两遍之间互不可见 |
| 04 归因 | 每生一份 | 按学生并行，每个 subagent 只写自己那份 `04-analysis/<姓名>/analysis.xml` |
| 05 渲染 | 每生一份 HTML | `build_report.py` 生成共享 `report.xml` 必须串行一次；`render_report.py` 按学生并行 |

只能串行的：03 判分（要等全部读数）、`build_report.py`（要等全部 `analysis.xml`）、06 冻结（要等全部产物）。

并行时的三条硬规矩：

1. **只写自己那份产物**。子代理不得改 `01-paper/paper.xml`、`05-report/report.xml`、`06-review/`、`freeze.json`。
2. **合并后只执行一次闸门**（`verify_pack.py` + `freeze_check.py`），不是每个子代理各执行一次。
3. **每次并行都记一行**：`python skill/scripts/log_parallel.py --batch <卷面标识> --stage 02 --units 4 --agents 8 --note "每生每页 pass1/pass2"`。这一行是核对“是否一次发满”的唯一依据，`watchdog.py --audit` 会检查 02 与 04 有没有记。

## 产出

1. `00-run.log`：阶段起止、输入统计、脚本日志。
2. `00-env.json`：Python/Pillow 版本、可用工具、输入清单。
3. `00-workspace.json`：工作区、学科、题库、批次四处的实际路径，下游默认值从这里取。
4. `01-paper/inputs.json`：试卷、答案、每个学生的输入与原始像素。
5. `01-paper/answers/`：答案页图。

## 闸门

1. `preflight.py --confirm` 退出码 0，`工作区/00-preflight.json` 的 `status` 是 `confirmed`。
2. 批次目录有 `00-manifest.json`：卷面资产与哈希、题库路径与年份、考点枚举表路径与哈希都写清。
3. `layout_setup.py --check` 与 `ocr_setup.py --check` 都退出 0；只做纯文本建库时也要在清单里写明原因。
4. 页数、学生数与用户给的输入一致；答案页数记在 `conversions`。
5. 所有临时文件、转换页、OCR 图、题块图、叠框图只允许在批次的 `work/` 与 `02-scan/<学生>/` 下；项目根不得出现 `_tmp`、`tmp`、`work` 等跨轮目录。
6. 输入只读用户指定路径；不读、不列、不写 `Agent不允许读取`。
7. 原始像素留档，后续像素框都基于这个原图坐标系。
8. 答题卡目录里除图片外的文件不进入 `inputs.json`。
