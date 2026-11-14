# 裁剪协议：卷面图表四级，答题卡题块与清单

裁剪分两条轨道，规矩不同：

1. 卷面图表（01 阶段）：版面模型先给图表候选，按 L0 到 L3 四级确认，允许 L3 回看后扩边重裁。
2. 答题卡（02 阶段）：OCR 给题号与小问号锚点，`paper.xml` 给空号清单，脚本按题号行切题块；模型只读题块内文本，不报坐标、不带号、不给比例。

## 卷面图表

1. L0：`page_layout.py paper` 先给题目区 `Z1..Zn` 与图表候选 `F1..Fm`；候选已按版面区域加 10px 边距裁出，模型只看 `page-zones.png` 与 `figures/F*.png` 定位。
2. L1：从候选中选中整张图或整张表，不把相邻题干带进来；候选被切边时按 L3 扩边重裁，最多两次。
3. L2：收到印刷边框、坐标轴、表格线或图例边界；曲线要含两端坐标与单位，表格要含表头与全部行列，流程图要含箭头与条件，示意图要含完整边界与图例。
4. L3：裁完回看，检查坐标轴、刻度、单位、图例、表头、箭头、图形端部是否齐全；缺了就按方向扩 10 到 20px 再裁，最多两次。
5. 表格要把表头、全部行列和单位收进来；跨页表分开裁，不拼整页。
6. 多联图先判断是一张整图还是多个独立小图；独立小图分别裁，共用题干时在 `question@figure` 用分号列出。
7. L3 通过后才写 `question@figure` 或 `blank@figure`，不先绑图再补裁。

## 答题卡：题块与清单

1. OCR 层：`ocr_page.py` 用 MinerU PP-OCRv6 ONNX 读整页，给每行 `text`、`score`、`bbox`。题号行（`17.(14分)`）、小问号（`(1)`、`①`）、空标签（只有 `(1)` 没有文字）都从这里来。
2. 题块层：`page_blocks.py` 按题号行的 y 切题块，`续18` 当续页；页面上有“选择题”标题时单独切选择题块。题块裁图给模型，不再给整页。
3. 清单层：`paper.xml` 决定这一页有哪些空；同一题、同一小问区间内的空都收，缺 OCR 标签的也收（如 18(2)），区间外的不收（如第 1 页不收 18(4)）。
4. 读数组：模型按清单逐空输出 `id/text/empty/flags`，两遍独立；不写 `bbox`、`grid`、`span`、`bands`、`polygon`。
5. 落库层：`read_store.py` 校验清单覆盖与两遍文本，写 `read-p<页>.json`、`coverage-p<页>.json`、`parts.json`、`transcribe-section-*.xml`、`verify/page<页>.xml`。
6. 兜底层：OCR 未部署时，`ocr_page.py` 退出码 3，`page_blocks.py` 可用 `--questions` 手工指定题号，仍按清单读数；旧横带与网格链路只在题块也不可用时兜底，同一次运行不混用。

### 边界怎么给

1. 题块边界由 OCR 题号行与脚本算，模型不给像素。
2. 题块内的小问归属由 `paper.xml` 的清单决定；OCR 标签只用于对齐，不作为唯一依据。
3. 并排空没有独立标签时，清单数量负责提示模型分开；P0 不给逐空框，报告用题块截图。
4. 空答照样在清单里，不因没有墨迹就跳过。
5. 画图区在清单里标 `kind=drawing`：画了东西写 `empty: false` + `text: "（作图）"` + `flags: ["drawing"]`，并在 `note` 里一句话写清画了什么；虚线框全空才写 `empty: true` + `drawing`。

### 谁执行

1. `ocr_page.py` 出 `ocr-p<页>/ocr.json` 与 `ocr-overlay.png`。
2. `page_blocks.py` 出 `blocks-p<页>/checklist-p<页>.json`、`blocks.json`、`blocks/q<题号>.png`、`blocks/choice.png`。
3. 主链路按 `prompts/02-read.md` 两遍读数，写 `work/read-<学生>-p<页>.json` 与 `-pass2.json`。
4. `read_store.py` 落库；有缺失、重复、坐标字段或待复核就退出码 2，不进判分。

### 记录

1. `checklist-p<页>.json` 记题块 y 范围、清单、OCR 标签与 `empty_candidate`；`ocr.json` 记每行框与分数。
2. `read-p<页>.json` 只记 `id/text/empty/flags`；`coverage-p<页>.json` 记清单数、读数、缺失、待复核、OCR 分歧。
3. `parts.json` 把每个空指向题块截图；P0 同一题多个空共用一张题块图。
4. 卷面图表的 L3 记录写 `01-paper/figures.json`：`file`、`page`、`question`、`blanks`、`kind`、原图 `bbox`、`sha256`、`l3.status`、`l3.adjustments`、`l3.checks`、`l3.note`；`grids` 可选。
5. 只记录本轮学生页的题块、清单与读数；不复用历史坐标，不把别的卷子的框搬过来。
