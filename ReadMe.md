# 考试学情报告需求（2026-11-14 版）

本文是这套学情报告系统的当前需求与实现口径。读者可以没接触过项目：只读这一份，就知道现在跑什么链路、哪些做法已经废弃、做到什么程度算合格。

本文件是项目说明，例子只用于说明流程；`skill/` 保持学科通用，不写任何学科专有知识，换学科只替换 `paper.xml` 与答题卡，不换流程。

## 一、目标与交付物

1. 输入：一份试卷（图片、PDF 或 DOCX）和一批学生答题卡照片。
2. 输出：每个学生一份单文件 HTML 学情报告，图片 base64 内嵌，断网可打开。
3. 报告固定三部分：
   1. 识别提醒：哪些空识别不可靠、需要人工核对，逐条列位置与原因。
   2. 结论：总分、按题号热力图、问题聚类表（问题描述、涉及题号、可提分）。
   3. 逐问题拆解：错题归因（学生作答、标准答案、为什么错、答题卡截图）、同类题训练、训练答案与过程。
4. 中间产物：`paper.xml`、逐空读数、覆盖对账、判分、归因、报告 XML；全部可丢弃、可重建。工作区里有两类东西不可丢弃：`题库/` 是跨年积累的题目资产，`学科/<学科>/` 是跨批次积累的考点表与错因索引。
5. 全程本地、纯 CPU。版面与 OCR 用 MinerU 的 ONNX 模型；文本理解与判分用主模型。

## 二、全局约束

1. 遵守工作目录的 `AGENT.md`；它只读，不编辑、不删除。
2. `data/`、`skill/` 只读；`工作区/` 是固定产物目录，题库、学科、批次都在里面。一份卷子一个批次，批次目录按卷面标识命名，不带时间戳；同一份卷子再交一批学生就并进同一个批次。
3. 名为「Agent不允许读取」的目录不读、不写、不列，脚本里也不出现该路径。
4. 识别只写图上看得见的内容；识别环节不读答案文件，不按答案补全。
5. 答题卡不做固定 bbox，不做跨学生槽位表，不假设某个空在固定位置。模型不参与题目定位，也不输出坐标。
6. 答题卡识别必须跑 Layout 与 OCR，二者缺一不可；不跳过、不降级。
7. 单份材料五分钟是目标；当前脚本阶段（Layout + OCR + 题块 + 对账）约 3 到 5 秒/页，模型读数另计。
8. 不为了速度降分辨率，不把整页直接送模型；模型只读题块。
9. skill 不写死某一学科的知识；本文件里的例子只用于说明流程。

## 三、当前流程

```text
试卷 → 01 试卷结构化 → paper.xml（题号、空号、设问、答案、分值、考点、图表）
答题卡页
  ├─ Layout：题块/表/图区域 → regions.json
  ├─ OCR：文本行、题号、小问号、空标签、候选文本 → ocr.json
  ├─ page_blocks.py
  │    1. 抽子空候选 subblanks
  │    2. 按 OCR 题号行切题块
  │    3. 用 paper.xml 生成空号清单
  │    4. 用 Layout 做交叉验证 crosscheck
  ├─ 模型逐块读两遍：id/text/empty/flags
  ├─ read_store.py：覆盖、两遍文本、OCR 交叉、Layout 交叉
  └─ 判分 → 归因配题 → 报告 → 冻结
```

### 3.1 试卷结构化（01）

1. 产出 `01-paper/paper.xml`：题号、题型、分值、题干、选项、空号、设问、答案、采分点、考点、图表引用。
2. 卷面图表按 L0 到 L3 裁图，`figures.json` 记 `file`、`page`、`question`、`blanks`、`kind`、`bbox`、`sha256`、`l3`。这里的 bbox 是卷面图表裁图审计，不是答题卡子空框。
3. 抽题侧暂时仍走 01 的现有流程；P2 再改成“文本层优先、图片卷用 MinerU + OCR 行框、题与设问分离”。

### 3.2 Layout（PP-DocLayoutV2）

1. 每页跑 `page_layout.py detect`，出 `regions.json`：题块、表、图、画图区。
2. Layout 在答题卡上粒度粗，不找子空。它的职责只有两个：
   - 题块完整性：每个 OCR 题块必须被 Layout 文本区域覆盖；题目跨度内的 Layout 文本区域必须归到某个题块；否则 `crosscheck.ok=false`。
   - 图表/画图区：`image`、`table`、`chart` 区域归到所在题块，落在题块外就报。
3. Layout 单页约 0.6 秒。

### 3.3 OCR（PP-OCRv6 det+rec）

1. 每页跑 `ocr_page.py`，出 `ocr.json`：每行 `text`、`score`、`bbox`、`polygon`，以及 `ocr-overlay.png`。
2. det 找文本行框，包括手写答案、印刷题号、小问号、空标签；rec 读行内文字。
3. OCR 只做锚点、空标签候选、候选文本；不做最终判据，不拿它的行框裁子空。
4. OCR 单页 1.3 到 1.7 秒。

### 3.4 子空候选

`page_blocks.py` 从 OCR 行里抽 `subblanks`：

1. `(1)`、`(2)`、`(3)①`、`③`、`(5)①` 这类标签归到当前题号与小问。
2. 标签后的文字记 `rest`；只有标签没有文字的记 `empty_candidate`。
3. 记 `anchor_x`、`anchor_y` 只用于排序与调试，不是裁图框，不跨页复用。
4. 子空候选对不上清单时进 `warnings`，由覆盖对账兜住。

### 3.5 题块

1. 按 OCR 题号行切：`17.(14分)`、`19.(14分)`、`20.(14分)`；`续18` 是续页。
2. 题块从题号行上方 8px 起，到下一题号行上方 8px 止；最后一题到页底。
3. 题块留边距，长作答在题块内读完；写出题块或看不清，模型标 `ambiguous`。
4. 题块每页现切，不跨学生复用；没有“模板”或“槽位表”。

### 3.6 空号清单

1. `paper.xml` 决定这一页有哪些空。
2. 同一题、同一小问区间内的空都收；OCR 漏了某个小问标签也收（例如 18(2)）。
3. 页面上没有的小问不收（第 1 页不收 18(4)）。
4. 清单里每个空必须被模型回答一次；空答写 `empty`，不靠像素检测。

### 3.7 模型读数

1. 输入只有题块图与这一块的清单。
2. 输出 JSON，两遍独立：

```json
{
  "student": "学生乙",
  "page": 2,
  "items": [
    {"id": "19(2)", "text": "不能", "empty": false, "flags": []},
    {"id": "19(3)④", "text": "", "empty": true, "flags": []}
  ]
}
```

3. 只允许 `id`、`text`、`empty`、`flags`，作图空另带 `note`（一句话写清画了什么）；出现 `bbox`、`grid`、`span`、`bands`、`polygon` 直接失败。
4. 空答写 `empty: true`；画图空写 `empty: true` 加 `flags: ["drawing"]`。
5. 同一题多个小问按清单顺序读，不把上一空文字并到下一空。
6. 第二遍另起空上下文，不看第一遍结果。

### 3.8 落库与对账

`read_store.py` 做六件事：

1. 形状校验：只收允许字段；坐标字段直接失败。
2. 覆盖校验：清单里的空号必须全部出现且只出现一次。
3. 两遍合并：都空记空；一空一有字记有字并进待复核；两遍不一致进待复核。
4. OCR 交叉：模型读空而 OCR 有候选，或两边文本不一致，写进 `coverage` 提示，不静默改写。
5. Layout 交叉：`checklist.crosscheck.ok` 不是 true 就失败。
6. 写产物：`read-p<页>.json`、`coverage-p<页>.json`、`parts.json`（题块截图）、`transcribe-section-*.xml`、`verify/page<页>.xml`。

退出码 0 才进入判分；有覆盖错误、Layout 交叉未过或待复核时退出码 2。

### 3.9 判分、归因、报告、冻结

1. 判分按 `paper.xml` 的答案与采分点；空答零分；判分与理由一致。
2. 归因按错空写“为什么错”，配同考点同题型变式；题库无覆盖时标缺口。
3. 报告按三部分装配，单文件 HTML，图片内嵌。
4. 冻结在 60 秒窗口内文件修改时间与 SHA256 不变；冻结后再评审。
5. 审阅改成“老师只改转录”：分数、错因、参考答案都只读；agent 落盘后按新作答重判、重写归因，再 `rerender.py` 重出报告。

### 3.10 题库浏览与编辑（旁路）

1. `bank_ui.py` 出单文件 HTML：`--mode readonly` 是浏览页，不渲染任何编辑控件；`--mode edit` 是编辑页，带补丁导出。
2. 编辑页是 IDE 式布局：最左 46px 图标栏切“目录 / 待提交”，中左 300px 功能区，右侧作业区；目录按年份列题号，点一条跳转并跟随滚动高亮。
3. 每个可改字段是一圈虚线框：点一下变成编辑框，框顶提示“按 Esc 返回预览”，Esc 或点到别处回到渲染态。
4. 可改字段：`stem`、`option`、`sub`、`answer`、`rule`、`caption`（图注）、`figure`（换图按 SHA-256 校验并走 `media/`）。
5. “待提交”实时列 diff，图标角标显示条数；导出 `.bankpatch`（JSON，可再打成 zip）后页面锁定。
6. 落盘走 `apply_bank_patch.py`：校验格式与 `edit_id`、三方合并（`base_fingerprint` + 旧值）、备份、跑 `validate_xml.py` 与 `bank_check.py`，任一步失败整份回滚。
7. 题库在 `工作区/题库`，不在批次目录里；改题库不影响已有批次的冻结。已交付批次的报告要跟着改，得重跑 04 归因与 05 渲染，再重新冻结那一批。

### 3.11 批次审阅与重判

1. `review_ui.py` 出 `_ui/review/batch-review.html`：每个空一行，列“空 / 学生作答 / 参考答案 / 得分 / 错因”。
2. 老师只改“学生作答”（作图空改的是 `note` 里那句画面描述）；参考答案、得分、错因都只读——参考答案属于卷面 gt，改它要让全批重判。
3. 答题卡按题块吸顶展示，跨页的题并排两张；截图不叠任何 bbox 框。
4. 目录列出每个题块并标“失 X/Y”，按丢分程度着色。
5. 导出 `.reviewpatch`（version 2，字段 `text` / `note` / `got`）；`answer`、`cause` 会被拒。
6. agent 侧 `apply_review_patch.py --check|--write`：写 `read-p*.json` 的同时同步 `transcribe-section-*.xml`（报告读的是后者）；有得分改动跑 `score.py` 与聚类收拢，再 `rerender.py`。
7. 转录改过的空必须重判：按新作答重新给分、重写 `cause`，再重渲染。脚本结束会打印“待重判”清单。
8. `cause` 必须自包含：只写这道题与这次作答，禁止“转录改为…”“原来写…”“此前…”这类依赖修改过程的表述；`report_lint.py` 直接阻断。

### 3.12 交付

1. 报告就是 `05-report/<姓名>/report.html`，单文件、图片 base64 内嵌；审阅补丁落盘后由 `rerender.py` 自动重出。
2. 交付前依次跑：`score.py`（分数同源）→ `report_lint.py`（报告体检）→ `release.py --write`（记一轮准出清单与哈希）→ `freeze_check.py`（重新冻结）→ `verify_pack.py`（结论必须“通过”）。
3. 交给老师的是每人一份 HTML 附件；当前没有 zip 打包脚本。

## 四、判据总表

| 检查项 | 判据 |
| --- | --- |
| 部署 | `layout_setup.py --check` 与 `ocr_setup.py --check` 都退出码 0 |
| 答题卡版面 | `page_layout.py detect` 退出码 0，`regions.json` 非空 |
| 答题卡 OCR | `ocr_page.py` 退出码 0，`ocr.json` 非空 |
| 题块与清单 | `page_blocks.py` 退出码 0；清单非空；`crosscheck.ok=true` |
| 空号覆盖 | 每个空在读数里恰好出现一次，无缺失、无重复、无多余 |
| 坐标字段 | 读数里没有 `bbox/grid/span/bands/polygon` |
| 两遍读数 | 每页有 `read-p<页>.json` 与 `-pass2.json`；`verify@compared=pass1-vs-pass2` |
| 空答 | 空答写 `empty:true`，不由像素判；画图标 `drawing` |
| Layout 交叉 | `blocks_without_layout`、`uncovered_layout_regions`、`graphics_outside_blocks` 都为空 |
| 判分 | 采分点合计等于题分；空答 0 分；判分与理由一致 |
| 分数同源 | 总分、热力图、聚类表由逐题数据现算；总分加可提分等于 100 |
| 报告 | 单文件 HTML，图片 base64 内嵌，断网可读 |
| 题库补丁 | 格式与 `edit_id` 通过、三方合并无冲突、`validate_xml` 与 `bank_check` 退出码 0；失败整份回滚 |
| 审阅补丁 | 指纹与 session 校验通过；字段只允许 `text/note/got`；冲突逐条报；写盘失败整份回滚 |
| 转录改动 | 改过 `text` 的空必须重判并重写 `cause`，报告随之重出 |
| 错因写法 | 自包含，不出现「转录改为」「原来写」等依赖上下文的词（`report_lint.py` 阻断） |
| 冻结 | 观察窗口内修改时间与 SHA256 不变 |
| 时限 | 单页脚本阶段约 3 到 5 秒；整批目标 5 分钟，模型读数另计 |

## 五、模型输出规范

1. 02 的逐空读数是 JSON，这是唯一例外；形状由 `read_store.py` 强制，不允许自由文本。
2. 02 读数只允许 `id`、`text`、`empty`、`flags` 与作图空的 `note`；不允许任何坐标。
3. 03 到 05 的判分、归因、报告仍用 XML，按 `skill/schema/` 的 xsd 校验；根节点写 `schema` 与 `version`，下挂 `meta`、`items`、`notes`。
4. `transcribe-section-*.xml` 由 `read_store.py` 从读数生成，不是模型直接写。
5. `paper.xml` 当前为 v1：题号、空号、设问、答案、分值、考点、图表。v2 的“题与设问分离”在 P2 迁移。
6. 模型不写 HTML；报告由 `build_report.py` 与 `render_report.py` 生成。

## 六、已知限制与待办

1. `18(2)` 这类“清单 4 个、图上 3 条清楚系数线”的矛盾，P0 标 `needs-human`；单学生不建槽位表，需要逐空时人工裁那一页。
2. P0 报告截图是题块级，不是逐空小图；需要逐空截图时人工裁，不写固定坐标。
3. OCR 会把 `ABC` 读成 `ARC`、把系数读成 `452+30=34`；只做候选与交叉提示。
4. Layout 区域可能误报或漏报；`crosscheck.ok=false` 先修 OCR 题号行/题块边界，确认是 Layout 误报也要留记录，不能直接把 false 改成 true。
5. 抽题侧仍是 01 的现有流程；题树、小问结构、paper v2 是 P2。
6. 单学生没有第二份冗余，空答判断靠清单与两遍读数；存疑就停。
7. 改造前的 `runs/<时间戳>` 目录已废弃：它的冻结与产物不能当新链路的通过结论，要按工作区结构重跑一遍。
8. 真实模型两遍读数还没有在脚本里自动派发；`read_store.py` 只负责校验与落库。
9. 选择题没有逐题坐标，审阅页的答题卡不框选择题区域；要框得先在解析阶段补每行的 y 范围。
10. 审阅页不提供参考答案与错因入口；这两样影响全批，改它们要走题库编辑或重跑 04。
11. 报告交付暂无 zip 打包脚本，学生多时逐个附件发。

## 七、目录与产物

```text
skill/                          跨资产：SKILL.md、workflow、prompts、schema、scripts，只读
.exam-layout/mineru/            部署目录：venv、Layout 权重、OCR 权重、config.json
data/                           输入，只读
工作区/                         固定产物目录，跨批次长期保留（EXAM_WORKSPACE 可改）
  workspace.json                工作区登记
  索引.md、index.json            卷面、批次、学生与报告的一览（workspace_index.py 生成）
  00-preflight.json             本次执行的确认清单（pending / confirmed）
  题库/<年份>/                   抽取出来的题目：paper.xml、figures.json、source.json、figures/
  学科/<学科>/                    学科相关的长期资产
    考点枚举表.csv               知识点本体：编号、名称、上级考点、首次出现的试卷、备注
    考点树.md                    由表生成的考点树（不含批次数据）
    跨批次统计.md                跨批次失分与典型错因（可重建）
    knowledge.json              考点 → 题目、失分、错因的索引
  试卷/<卷面标识>/               卷面资产：paper.xml、figures/、页图、asset.json（跨班复用）
  批次/<卷面标识>[__<班级>]/      一次考试 × 一个班
    00-preflight.json、00-manifest.json、00-workspace.json、00-env.json、00-run.log
    01-paper/paper.xml、figures/、figures.json、inputs.json
    02-scan/<姓名>/
      layout-p<页>/regions.json
      ocr-p<页>/ocr.json、ocr-overlay.png
      blocks-p<页>/checklist-p<页>.json、blocks.json、blocks/q<题号>.png
      read-p<页>.json、coverage-p<页>.json、parts.json
      transcribe-section-*.xml、verify/page*.xml
    work/read-<姓名>-p<页>.json、-pass2.json
    03-score/<姓名>/score.xml、scores.json
    04-analysis/<姓名>/analysis.xml
    04-analysis/知识点.md          本批知识点与失分
    05-report/report.xml、report.html
    06-review/freeze.json、packet.md、review-*.md
    _ui/
      review/batch-review.html、review-history.json
      release/recheck-r<轮>.json、archive/
```

## 八、历史方案（已废弃）

1. **三步识别：粗分区 → 精裁 → 转录复核。** 问题在“精裁到空”依赖模型报 bbox；行距一密就整体偏上一行，长作答被切，空答靠猜。已废弃。
2. **网格读数。** 让模型数格子报坐标，行距密时整体偏移，返工多。已废弃。
3. **版面横带读数。** `page_layout.py answer` 切横带、模型报带号与 `span`；一条带并两个小问时要反复调 `span`，且空答成带依赖横线。已废弃。
4. **固定槽位表 / 模板配准。** 假设同一个空在所有答题卡上位置固定；拍摄、缩放、长作答越界都会让 bbox 失效。已明确不进入 skill。
5. 现行做法只保留“题块”这一级几何：题块按每页 OCR 题号行现切，留边距；子空只做逻辑候选，不做裁图框；空号完整性靠 `paper.xml` 清单。

### 实测依据

1. MinerU Layout 是区域检测器：学生甲第 1 页 31 个空只出 27 个区域，17(5)② 整段并成一个区域，第 18 题三小问并成一个区域。
2. 自由目测空答会漏并排空：学生乙第 2 页 9 个空答只找到 7 个，漏 19(3)④、20(5)②-2；给清单后 9/9 全中。
3. OCR 能补锚点与空标签：学生乙第 1 页 63 行 1.7 秒，第 2 页 33 行 1.29 秒；第 2 页认出 7 个只有标签没有文字的空答。
4. Layout 交叉：学生乙第 1 页 21 个区域、第 2 页 25 个区域，两页 `crosscheck.ok=true`；第 2 页把 18 题画图区识别为 `image` 区域并归到 18 题块。
5. 现链路回归：第 1 页 31/31、第 2 页 24/24；坐标字段反例退出码 2；`verify_pack` 的覆盖、无坐标、复核、题块截图、Layout 交叉五项通过。

## 九、当前状态

| 环节 | 状态 |
| --- | --- |
| 版面引擎与 OCR 部署 | 已部署，两个 `--check` 退出码 0 |
| 执行前确认 | `preflight.py` 已实现：七项清单（含学科、卷面资产能否复用）、pending/confirmed 两态、`ingest.py` 闸门 |
| 工作区（题库、学科、试卷、批次） | 固定目录；卷面单独成资产、跨班复用；批次按 `<卷面标识>[__<班级>]` 命名；`00-manifest.json` 记本批用的卷面哈希、题库与考点表；`workspace_index.py` 出一页索引 |
| 知识点 | `学科/<学科>/考点枚举表.csv` 为体（74 个考点、11 个板块，恢复自 dadca73 删除的那份表）；`knowledge.py --sync/--build/--check/--add-missing` 生成学科级 `考点树.md` 与 `跨批次统计.md`，`--build --batch` 另写本批 `04-analysis/知识点.md` |
| 试卷结构化 01 | 有旧目录产物；抽题侧未按 P2 改造 |
| 答题卡 02 清单式读数 | 脚本已实现并回归；真实模型两遍读数待按新链路重跑 |
| 判分 03 / 归因 04 / 报告 05 | 沿用现有脚本；P0 分支已接 |
| 冻结 06 / 评审 07 | 沿用现有；旧 runs/ 目录的冻结不适用于新链路 |
| 题库浏览与编辑页 | 已实现；补丁校验、落盘、闸门与回滚已回归 |
| 批次审阅页 | 已实现；老师只改转录，分数与归因由 agent 重判重写 |
| 交付打包 | 每人一份 HTML；暂无 zip 打包脚本 |
| 全流程重跑 | 待做 |

## 十、运行入口

1. 先读 `skill/SKILL.md`，再读 `skill/workflow/README.md`。
2. 首次部署：

```bash
python skill/scripts/layout_setup.py
python skill/scripts/ocr_setup.py --install
python skill/scripts/layout_setup.py --check
python skill/scripts/ocr_setup.py --check
```

3. 每次任务先确认（不可跳过）：

```bash
python skill/scripts/preflight.py --paper <试卷> --answers <答案> --scan <答题卡目录>
# 退出码 3：把清单给用户逐项确认，改参数再跑，确认后加 --confirm
```

清单覆盖版面引擎与 OCR 是否就绪、工作区位置、试卷与答案、学生答题卡与人数、题库位置与年份、批次名、卷面资产七项。

4. 单页答题卡识别：

```bash
python skill/scripts/page_layout.py detect --image <页图> --out 工作区/批次/<卷面标识>/02-scan/<学生>/layout-p1 --page 1
python skill/scripts/ocr_page.py --image <页图> --out 工作区/批次/<卷面标识>/02-scan/<学生>/ocr-p1 --page 1
python skill/scripts/page_blocks.py --batch 工作区/批次/<卷面标识> --student <学生> --page 1 \
  --image <页图> --ocr 工作区/批次/<卷面标识>/02-scan/<学生>/ocr-p1/ocr.json \
  --regions 工作区/批次/<卷面标识>/02-scan/<学生>/layout-p1/regions.json \
  --paper 工作区/批次/<卷面标识>/01-paper/paper.xml \
  --out 工作区/批次/<卷面标识>/02-scan/<学生>/blocks-p1
python skill/scripts/read_store.py --batch 工作区/批次/<卷面标识> --student <学生> --page 1 \
  --read work/read-<学生>-p1.json --read2 work/read-<学生>-p1-pass2.json \
  --checklist 02-scan/<学生>/blocks-p1/checklist-p1.json \
  --blocks 02-scan/<学生>/blocks-p1
```

5. 题库浏览/编辑与批次审阅（旁路，随时可开）：

```bash
python skill/scripts/bank_ui.py --bank 工作区/题库                       # 浏览页
python skill/scripts/bank_ui.py --bank 工作区/题库 --mode edit --filter year=2025
python skill/scripts/review_ui.py --batch 工作区/批次/<卷面标识>
python skill/scripts/apply_review_patch.py --batch 工作区/批次/<卷面标识> --patch x.reviewpatch --check
python skill/scripts/apply_review_patch.py --batch 工作区/批次/<卷面标识> --patch x.reviewpatch --write
```

6. 交付前：`knowledge.py --build` → `workspace_index.py --build` → `score.py` → `report_lint.py` → `release.py --write` → `freeze_check.py` → `verify_pack.py`（结论必须“通过”）。

7. 换一个班：`preflight.py --batch <卷面标识>__<班级>` 确认复用后跑 `ingest.py`，卷面与答案沿用资产，从 02 开始即可；`paper_asset.py --publish` 只在该卷面结构改动后重跑。

8. 全流程仍按 `skill/workflow/README.md` 的 0 到 7 串行；每个阶段过闸门再进下一步。

## 十一、许可与数据

1. 代码、提示词、模板与文档：Apache License 2.0，全文见 `LICENSE`。
2. 第三方组件：MinerU（Apache-2.0 + 附加条款，含在线服务标识义务）、PP-DocLayoutV2 / PP-OCRv6 权重
   （不随仓库分发）、onnxruntime 等 Python 依赖、Poppler / Ghostscript 外部命令。版本、许可与分发说明见
   `THIRD_PARTY.md`，署名见 `NOTICE`。
3. 数据：真题、答题卡、题库与工作区产物不入库；版权、学生个人信息与清理方式见 `DATA.md`。
4. 对外提供在线服务时，需在界面或文档中显著标明使用了 MinerU；本仓库的 Apache-2.0 不改变这一义务。
