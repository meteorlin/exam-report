---
name: exam-report
description: 把一份试卷与一批学生答题卡做成每个学生一份的单文件 HTML 学情报告。试卷可以是图片、PDF 或 DOCX；DOCX 直接读文字与内嵌图片，PDF 先读文字层，图片或扫描件才走 OCR。首次加载时把 MinerU 版面检测部署到 skill 内固定目录；答题卡先由 OCR 与 paper.xml 生成题块与空号清单，再由多模态主模型逐块读文本，脚本负责覆盖对账、判分汇总与渲染。主模型不参与题目定位。逐空判分、错因归因、同考点变式与热力图。全程本地、纯 CPU。用户说 help 时用 help.py 给出 16 项能力与可直接照抄的触发说法。
---

# 学情报告 skill

把一份试卷和一批答题卡做成每个学生一份的学情报告。试卷源按类型分支：DOCX 直接读文字与内嵌图片，PDF 先读文字层，图片或扫描件才走 OCR；卷面图表按“版面候选 + L3 回看”裁图，答题卡按“OCR 题块与空号清单 + 逐块读数”识别，判分逐空，报告单文件，全程本地。

本 skill 与学科无关：文档、提示词与脚本里的例子只写通用说法（题干、小问、空、图表、表达式、知识板块），不绑定任何学科术语，各科老师可直接使用。

## 这个 skill 的结构

一组可拆开执行的环节：部署版面引擎与 OCR、建立运行、试卷结构化（版面候选 + 图表 L3 确认）、跨年题库抽取、子空候选与题块读数、判分、归因配题、批次审阅（出报告前老师核转录）、报告、冻结自检、强校验。每个环节有自己的输入、产出与校验，可以单独执行；本批按顺序串起来。环节之间只靠文件交接，不共享内存状态。题库与报告之间的配图走同一条链：题库 `figures/` → `04-analysis/figures/` → `practice/figure` → 报告内嵌，缺一环图就到不了学生手里。

## 什么时候用

1. 手头有试卷（图片、PDF 或 DOCX）和一批学生答题卡照片，要做学情报告。
2. 需要逐空得分、错因归因、同考点变式、按题号与考点的热力图。
3. 不接受整页图直接送模型、不接受降分辨率换速度、不接受模型直接写 HTML。

## 首次加载：部署版面引擎与 OCR

版面检测用 MinerU 的 PP-DocLayoutV2 ONNX 模型（约 204MB），OCR 用 PP-OCRv6 ONNX（约 23MB），都运行于 CPU。首次加载 skill 时在固定目录部署一次：

```bash
python skill/scripts/layout_setup.py            # 版面引擎：自动选源、只装最小依赖、下 Layout 权重
python skill/scripts/ocr_setup.py --install     # OCR：五个小包 + 两份 ONNX，02 必需
python skill/scripts/layout_setup.py --check    # 就绪退出 0，未就绪退出 3
python skill/scripts/ocr_setup.py --check       # 就绪退出 0，未就绪退出 3
```

版面引擎只装 `mineru` 本体加 numpy/Pillow/lxml/onnxruntime/docvortex 与几个小包，跳过完整依赖求解；pip 的版本自检已关闭（该检查会访问 pypi.org，不通时每条命令空等数分钟）；权重在 modelscope 与 hf-mirror 之间按实测带宽选源。OCR 单独装，不装完整 `mineru`；两个 `--check` 都退出 0 才能进 02。

默认目录是项目根下的 `.exam-layout/mineru/`（`EXAM_LAYOUT_HOME` 可覆盖），里面是 `venv/`、`models/MinerU-4_models_onnx/Layout/PP-DocLayoutV2/inference.onnx` 与 `config.json`。目录在 skill 之外，skill 本身不携带模型与 venv；之后所有版面脚本只读这个目录，不再问用户路径。细节见 [00-setup](workflow/00-setup.md)。

## 用户说 help 时（先给流程，再给提问表）

用户表达 help、帮助、你能做什么、我该怎么跟你说时，执行：

```bash
python skill/scripts/help.py              # 4 步使用流程 + 7 项「提问 / 结果」
python skill/scripts/help.py --check      # 依赖就绪状态与各项路径（回答第 1、2 项时使用）
python skill/scripts/help.py --full       # 16 项能力清单（维护用途，不默认呈现）
```

默认输出约二十行：4 步使用流程（环境准备 → 题库建设 → 学情报告生成 → 后续批次）、7 项「提问 / 结果」表，以及两条修改路径说明。将该输出原样呈现给用户；用户就其中一项继续询问时，再按该项展开。

必须确保：

1. 修改识别结果与修改判分、归因的入口不同。识别结果通过批次审阅页批量校对，导出 `.reviewpatch` 回传，修改记录保留在审阅历史中；判分、错因与聚类无页面入口，由用户描述修改点、agent 修改对应 XML 后重出报告。不得将后者表述为「在页面上修改」。
2. 跨批次不自动合并。每批次对应独立运行目录，同一学生不同批次的报告相互独立；如需合并，按学生姓名汇集。不得表述为「自动建档」。

输出长度控制在二十行左右，不展开 16 项能力清单，不列命令清单，不讲解流程细节；用户需要时再提供 [HELP.md](HELP.md) 或 `--full`。

## 默认执行策略

用户只说“从试卷抽题、解析这些学生的答题卡、分别给报告”时，默认按完整流程运行至每名学生一份报告并通过 `verify_pack`，不得停留在试卷结构化或裁图阶段，也不得等待用户逐步催促。

顺序上有一项硬性要求：**判分与归因完成后、渲染每名学生报告之前，先生成批次审阅页供教师校对转录**。教师完成校对、补丁落盘（脚本自动重判并重出报告）后方可交付。不得先行分发学情报告、再请教师逐份核对。用户明确表示无需校对时方可跳过，并在 `notes` 中记录。

## 目录可写性

用户常把 题库/、data/、skill/ 一起标成“只读”。data/ 与 skill/ 确实只读；
但 题库/ 是产出目录，写不进去就没法建库。遇到这种情况：

1. 不得停下问一句就完事，也不得往只读目录里硬写；
2. 用 --bank 指到可写位置（默认 
uns/<时间戳>-<卷面>/bank），照常把库建完、把闸门执行完毕；
3. 在交付里写清“题库因只读改写到 <路径>，需要的话再挪回 题库/”。

同理，
uns/ 必须可写；data/ 里只读的答题卡与真题一份都不得改。

## P0 硬约束（不满足不留交付）

1. 小问与题干分离：`paper.xml` 用 v2，`stem` 只放整题共用材料，每个小问一条 `<sub>`，每个空用 `sub` 挂到小问。报告按小问逐行，不靠字符串换行。
2. 配题带图：变式引自题库某题且该题有图时，`practice/figure` 必须有图、文件必须存在，而且**必须是那道题的图**（哈希对得上）。不允许把有图的题改写成纯文字题干绕过，也不允许拿本卷或其他题的图顶上。
3. **禁止用脚本批量改写变式的 `stem`/`answer`/`solution`/`figure`**。变式只能逐条写、逐条核：题干的条件必须够答出答案，设问必须和答案对得上，图必须属于这个设问。批量替换一律按不合格处理，返工重写。
4. 变式交付前做四要素核对（题干条件、设问、答案、图），由独立 subagent 逐条抽，抽到一条对不上就阻断。
5. 空答只指「没有任何可见作答」；作图空画了东西要记 `empty:false` + `text:（作图）` + `note`（一句话写清画了什么），报告里不得把它写成「（空答）」。真正没有可见作答的空，报告里按 05-report 的写法标「（空答）」或「未作答」均可，不得与作图空混淆。
5b. 归因（cause）必须自包含：只讲这道题与这次作答，禁止「转录改为…」「改成…」「原来写…」「此前…」这类依赖修改过程的表述。报告是独立交付物，读者看不到补丁与改前改后；`report_lint.py` 会拦。
6. **聚类名＝知识板块＋短板**：老师只看标题就应知道学生哪块知识薄弱、薄弱在哪一步（如「实验设计：变量控制漏项」）。禁止用「整段空答」「放弃作答」「粗心」「选择题失分」「19 题」这类临场表现或卷面形式命名；空答要按所属知识点并入相应聚类，在 `cause` 里写「未作答」。只写知识板块不说短板也不算通过。
7. 配题优先来自题库的同考点同题型题；**选题只看考点与题型，不按“有没有图”筛选**——抽到有图的题就用它，图必须一起带进来。题库确实没有同考点同题型题时才自编，并在 `gap` 写明。
8. 题库必须覆盖用户提供的真题源的每一年：`bank_check.py --source-dir <真题源目录>` 的覆盖检查，缺年份直接阻断；没给源目录就跳过这项检查并在 `notes` 说明。缺年份时配题只能写 `variant="自编"` 并在 `gap` 说明，不得拿本卷图充当他题图。
9. **每个空都有答案**。看起来没有，就是读取方式错了：先查文本被截断、公式是对象、答案区被切掉。禁止写「待补」「以图片给出」「答案缺失」，禁止留空执行过去。答案区文本由 `extract_paper_text.py` 摊平，模型读文本写 `paper.xml`（含每个空的答案），不得用正则去猜。答案只在对象图里的空，`answerImage` 挂对象图，`answerKind="image"`。
10. **空与答案的对应由模型判断**，不交给代码按序号硬配。答案条目比小问多、少、串位，都按题意配；配不出的回到原文复核，不得猜。
11. **入库终检：让模型按题把这张卷子重做一遍**，逐空比对自己写的答案；答案与题面矛盾、两空答案相同而题面不同、图与小问对不上，都是错配，返工。结论写进 `source.json` 的 `self_check`。
12. **图的归属（P0）**：多小问的题，每张图必须落到具体小问（sub@figure 或 igures.json 的 sub），
    或明确属于题干共用材料（题干里能看出在说图/工艺/操作/下列）。落不下、或落到的小问文字里毫无指涉，
    ank_check.py 直接阻断；确实特殊就在 source.json 的 igure_sub_waivers 登记理由。
13. **题库每张图都要有 caption**（写进 `figures.json`），说清「这是什么图」；没有 caption 的图不得入库。

答题卡识别走四步：版面与 OCR、子空候选、题块与清单、两遍逐块读数。`page_layout.py detect` 先出 Layout 区域，做题块覆盖与图表区域的交叉验证；`ocr_page.py` 是必需步骤，用 PP-OCRv6 det+rec 读题号、小问号、空标签与候选文本；`page_blocks.py` 先抽子空候选，再按 OCR 题号行切题块，从 `paper.xml` 生成空号清单，并核对 Layout 的 `crosscheck.ok`；主链路只看题块裁图与清单，按 `prompts/02-read.md` 逐空写 `id/text/empty/flags`，不写任何坐标、带号或比例；同一页再独立读一遍落 `read-...-pass2.json`；`read_store.py` 校验清单覆盖、两遍文本、OCR 交叉，写规范 `read-p<页>.json`、题块截图与 `verify`。空答是文本结果，不由像素判；并排空由清单数量提示，不靠模型数。

识别是否可信由两遍独立读数与清单覆盖比出来：`verify@compared` 必须是 `pass1-vs-pass2`，清单里缺一个空号、重复一个空号、或读数里出现坐标字段，`read_store.py` 都直接失败，不进入判分。

题块按题号起，同一题可能有续页（`续18`）。题号、空号以 `paper.xml` 为准，OCR 标签只用于对齐；OCR 没读出标签的空仍然要在清单里，模型按清单回答。

同一份卷子只选一种源：DOCX/DOC > 可解析 PDF > 扫描 PDF/图片。若 PDF 是双栏拼版、文字层顺序错乱、页码与答题卡年份对不上，改用同卷图片；选源理由写进 `01-paper/source.json` 与 `00-run.log`。有多个年份时，以学生答题卡所在年份为准选卷，不把所有年份混进一次 run。同一份 PDF 既装试卷又装答案（文档版「含答案卷尾」常见）时，必须用 `--paper-pages` / `--answer-pages` 把页段分开登记；`ingest.py` 见到两个来源是同一个文件又没给页段会直接报错，不会把答案页静默算成卷面。

## 每次任务必须配一个 watchdog

接到需求即同步启动一个 watchdog，不必等用户提出。watchdog 是审计者，不是第二个执行者：它只读规则与文件，逐步核对主链路是否按 skill 执行，发现偏差即将偏差表退回主链路要求纠正，修改后重新执行审计。

1. 两半都要有。机器那半执行 `watchdog.py --run <run> --audit --stage <阶段>`，覆盖能算的判据（输入登记、题分与空分、空答与墨迹、两遍读数、复核口径、配图来源、判分自检、归因覆盖、报告顺序、冻结后被改）；语义那半起一个空上下文 subagent，按 [prompts/00-watchdog.md](prompts/00-watchdog.md) 读运行目录与规则，补上算不出的部分（该看小图的地方有没有真看、归因是不是套话、叙述与截图对不对得上）。
2. 每过一个阶段闸门审一次。偏差表四列：阶段、违反的条款、偏差（到学生/页/空号/文件名）、怎么改（带要重新执行的命令）。缺一列不算反馈。
3. 零偏差才能往下走，也才能对用户说「完成」。交付前的 `--stage 6` 必须退出码 0。
4. watchdog 只读，不写产物、不改判分、不替主链路做决定；发现是规则本身缺了，报给主链路与用户，由人决定改不改 skill。同一偏差两轮没改掉就停下报告。

细节与反馈格式见 [00-watchdog](workflow/00-watchdog.md)。

`题库` 是用户提供的外部资产；没有题库时配题写 `gap`，不阻塞报告。强校验只在用户明确要求或验收要求写明时执行；交付前至少执行 `verify_pack`。

## 交付前自检（每次交付前执行）

报告渲染完成不等于交付完成。以下各项是实际交付中最容易出现问题的环节，需逐条核对：

1. **表格**：题库里 `表：…｜…；…` 或 `序号｜…；…` 必须渲染成 `<table>`，不能在报告里留 `表：`/`｜` 原文；`report_lint.py` 会查列数。
2. **图**：练习题干写「如图/下图/下表」就必须有图或表；一题多图时 `practice/figure` 用分号分隔，按题干顺序排，图注取自题库 `figures.json`。
3. **卡片数**：一条归因一张卡；同一 `item` 覆盖多个空时并列在一张卡内，不能按空拆成多张。卡片数应等于该生 `analysis.xml` 的 `item` 数。
4. **标签**：报告里统一用「参考答案」，不出现「标准答案」。
5. **聚类**：标题是「知识板块＋短板」，空答按知识点并入；`verify_pack.py` 会阻断不合规命名。
6. **配题**：优先题库同考点同题型题，选题不受“有没有图”限制；自编必须写 `gap`。
7. **数字**：总分、失分、热力图、考点聚合、聚类可提分互相对得上，总分+可提分=满分。
8. **单文件**：HTML 不引用外部资源，图片 base64 内嵌。

命令：

```bash
python skill/scripts/validate_xml.py runs/<ts>/04-analysis/<姓名>/analysis.xml
python skill/scripts/report_lint.py --run runs/<ts>
python skill/scripts/verify_pack.py --run runs/<ts> --bank <题库> [--topics <考点枚举表.csv>]
python skill/scripts/freeze_check.py --run runs/<ts>
python skill/scripts/watchdog.py --run runs/<ts> --audit --stage 6
```

前四条是内容硬伤，后一条是流程闸门；任何一条不过都不算交付。

## 路由

| 环节 | 单独执行的场景 | 需要什么 | 产出 | 入口 |
| --- | --- | --- | --- | --- |
| 能力清单（help） | 用户表达 help / 你能做什么 / 我该怎么跟你说 | 运行目录（可无） | 4 步使用流程 + 7 项「提问 / 结果」；`--check` 给出就绪状态与路径；`--full` 提供 16 项能力清单 | [help.py](scripts/help.py)、[HELP.md](HELP.md) |
| watchdog 审计 | 每次任务必备；每过一个阶段闸门执行一次 | 运行目录、各阶段产物 | `00-watchdog.md` 偏差表 | [00-watchdog](workflow/00-watchdog.md) |
| 部署版面引擎与 OCR | 换机器、首次加载、模型损坏 | Python 3.11–3.14；联网或本地 MinerU 环境 | 项目根 `.exam-layout/mineru/` 的 venv、Layout 权重、OCR 权重、`config.json` | [00-setup](workflow/00-setup.md) |
| 建立运行与登记输入 | 新批次开始，或只换输入 | 用户提供的卷面、答案、答题卡路径 | 运行目录、`inputs.json`、答案页图 | [00-run](workflow/00-run.md) |
| 试卷结构化 | 只补或改试卷结构、答案有改动 | 卷面页图、答案页图、考点枚举表（可选，`--topics` 传入） | `paper.xml`、题目区与图表候选、L3 通过的图表、`figures.json` | [01-paper](workflow/01-paper.md) |
| 题库抽取 | 新一年真题入库，或补全往年 | 用户提供的历年真题 PDF/DOCX | 用户指定题库目录下 `<年份>/paper.xml`、图表 | [01b-bank](workflow/01b-bank.md) |
| 题块与清单读数 | 只重识别某个学生或某一页 | 答题卡图、`paper.xml`、已部署 OCR 与 Layout | `regions.json`、`ocr.json`、`subblanks`、`checklist-p*.json`、题块图、`read-p*.json`、`coverage-p*.json` | [02-recognition](workflow/02-recognition.md) |
| 判分 | 只重判某个学生或某个空 | `paper.xml`、转录 | `score.xml`、`scores.json` | [03-score](workflow/03-score.md) |
| 归因与配题 | 只补错因或变式 | `scores.json`、`paper.xml` | `analysis.xml`（含聚类） | [04-analysis](workflow/04-analysis.md) |
| 批次审阅 | 报告生成前的默认环节：教师逐空校对转录，或回传一个 `.reviewpatch` | 运行目录、`scores.json`、`score.xml`、`02-scan` 读数与块图（`analysis.xml` 存在时附带错因） | `_ui/review/batch-review.html`、落盘记录、重判后的 `scores.json` 与报告 | [05b-review](workflow/05b-review.md) |
| 报告 | 只重渲染，或改文案 | `scores.json`、`analysis`、`paper.xml`、块 | `report.xml`、每生一份 `05-report/<姓名>/report.html` | [05-report](workflow/05-report.md) |
| 题库浏览与补丁 | 老师要看题库，或交回一个 `.bankpatch` | 题库目录、补丁文件 | `_ui/bank-view.html`、落盘记录 | [08-edit](workflow/08-edit.md) |
| 冻结与自检 | 任何阶段之后要定稿 | 已完成的运行目录 | `freeze.json`、`packet.md` | [06-freeze](workflow/06-freeze.md) |
| 强校验 | 用户要求时 | 冻结后的运行目录 | `review-*.md` | [07-review](workflow/07-review.md) |

## 资产

| 需要 | 位置 |
| --- | --- |
| 考点枚举表 | 用户提供，**位置不限**（不要求放在项目根）。建 run 时 `ingest.py --topics <csv>` 登记进 `00-topics.json`；也可用 `EXAM_TOPICS` 或 `score.py --topics` 指定。`score.py` / `verify_pack.py` / `bank_ui.py` 共用同一套查找顺序；未提供时只显示编号，`verify_pack` 将「同一聚类同一板块」标记为跳过 |
| 用户帮助 | `help.py` 默认输出 4 步使用流程与 7 项「提问 / 结果」；`--check` 给出就绪状态与路径，`--full` 提供 16 项能力清单；[HELP.md](HELP.md) 为同一内容的说明书 |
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
| 题库浏览与编辑 | `bank_ui.py` 出浏览页或编辑页（含换图）；`bank_patch.py` 补丁格式与三方合并；`apply_bank_patch.py` 落盘、执行闸门、失败回滚；`pack_bank_patch.py` 压成 zip 载体 |
| 重配题与重渲染 | `split_practice.py` 把变式抽成 `practice.json`；`rerender.py` 重新执行 `build_report` 与每生 HTML，不重新执行识别 |
| 批次审阅与准出 | `review_ui.py` 出审阅页；`review_store.py` 管评论与清单；`apply_review_patch.py` 合并评论、改判分、重出报告；`set_cause.py` 改写归因；`release.py` 准出闸门 |
| 全局约束、串联顺序、通过线 | [workflow/README.md](workflow/README.md) |
| 排错与已知取舍 | [workflow/troubleshooting.md](workflow/troubleshooting.md) |

## 怎么开始

首次使用先执行 `layout_setup.py --check`，确认版面引擎就绪；不确定自己能介入哪些环节时先执行 `python skill/scripts/help.py`。

只做其中一步：按上表打开对应 workflow，文件开头的「单独运行」写了前置输入与命令。

运行完整批次：先读 [workflow/README.md](workflow/README.md) 的「独立运行与串行」，再按阶段顺序执行 00、01、01b、02 到 07。
