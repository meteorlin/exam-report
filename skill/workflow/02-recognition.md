# 题块与清单读数

## 单独运行

前置：`01-paper/paper.xml` 已有题号、空号与设问；答题卡页图可读；OCR 与版面引擎都已部署。
命令：`ocr_page.py`、`page_blocks.py`、`read_store.py`。
产出：`02-scan/<学生>/layout-p<页>/regions.json`、`ocr-p<页>/ocr.json`、`blocks-p<页>/checklist-p<页>.json`（含 `subblanks` 与 `crosscheck`）、`blocks-p<页>/blocks/q<题号>.png`、`read-p<页>.json`、`coverage-p<页>.json`、`parts.json`、`transcribe-section-*.xml`、`verify/page<页>.xml`。
下游：03 判分读 `read-p<页>.json` 或 `transcribe-section-*.xml`；05 报告读 `parts.json` 的题块截图。

## 目标

主链路只做文本识别。题目定位、题块边界、空号清单由 OCR、`paper.xml` 与脚本决定；模型不输出任何像素坐标、带号、比例或框。

先分清两个东西：

1. OCR（PP-OCRv6 det+rec）：det 找文本行框，rec 读行内文字。手写答案也是文本行，所以“已填写的子空”由 OCR det 的行框发现；印刷题号、小问号、空标签也从这里来。
2. 版面识别（PP-DocLayoutV2 Layout）：只给题块、表格、图、标题这类区域，粒度粗。答题卡上一道题常被并成一个区域（实测 31 个空只出 27 个区域），不能拿它找已填写子空；卷面图表才用它。

这条链路里，OCR 负责“哪些行有字、写了什么”，`paper.xml` 负责“哪些空即使没字也要读”，Layout 不参与答题卡子空定位。

## 三步分工

| 步 | 谁做 | 输入 | 产出 | 不得做 |
| --- | --- | --- | --- | --- |
| 一 版面、OCR、子空候选与题块 | 脚本 | 页图、`paper.xml` | `regions.json`、`ocr.json`、`subblanks`、`checklist-p<页>.json`、`blocks/q<题号>.png` | 不调模型，不改图，不写跨页固定坐标 |
| 二 读数 | 模型，两遍独立 | 题块裁图、空号清单 | `work/read-<学生>-p<页>.json`、`-pass2.json` | 不写坐标，不跨题，不按答案补 |
| 三 落库与对账 | 脚本 | 两遍读数、清单、OCR、Layout | `read-p<页>.json`、`coverage`、`parts.json`、`verify` | 不替模型改文本，不猜空号 |

## 第一步 版面、OCR、子空候选与题块

```bash
python skill/scripts/page_layout.py detect \
  --image <数据目录>/<年份>/<学生>/<页>.jpg \
  --out 工作区/批次/<卷面标识>/02-scan/<学生>/layout-p<页> --page <页>

python skill/scripts/ocr_page.py \
  --image <数据目录>/<年份>/<学生>/<页>.jpg \
  --out 工作区/批次/<卷面标识>/02-scan/<学生>/ocr-p<页> --page <页>

python skill/scripts/page_blocks.py --batch 工作区/批次/<卷面标识> --student <学生> --page <页> \
  --image <数据目录>/<年份>/<学生>/<页>.jpg \
  --ocr 工作区/批次/<卷面标识>/02-scan/<学生>/ocr-p<页>/ocr.json \
  --regions 工作区/批次/<卷面标识>/02-scan/<学生>/layout-p<页>/regions.json \
  --paper 工作区/批次/<卷面标识>/01-paper/paper.xml \
  --out 工作区/批次/<卷面标识>/02-scan/<学生>/blocks-p<页>
```

`ocr.json` 每行给 `text`、`score`、`bbox`、`polygon`。OCR 先做三件事：题号与小问号的锚点、空标签候选、候选文本；它不负责并排空定框，也不做最终判读。

两种路径基准不要混：`page_layout.py`、`ocr_page.py`、`page_blocks.py` 的 `--image/--out/--ocr/--regions/--paper` 按当前目录解析，在项目根执行时写 `<项目根>/工作区/批次/<卷面标识>/...`；带 `--batch` 的脚本（`read_store.py`、`pack_verify.py` 等）把相对路径拼到批次目录上，只写 `02-scan/<学生>/...`、`work/...`。

`page_blocks.py` 先抽子空，再切题块、对清单、交叉 Layout，做六件事：

1. 按 OCR 的题号行切题块：`17.(14分)`、`19.(14分)`、`20.(14分)` 这类行是边界；`续18` 是续页。
2. 抽子空候选：OCR 里 `(1)`、`(3)①`、`③`、`(5)①` 这类标签行，连同标签后的文字，归到当前题号与小问，输出 `subblanks`。每条有 `id`、`text`、`rest`、`empty_candidate`、`anchor_y`、`score`。这是逻辑候选，不是裁图框；模型仍然读整块。
3. 按“选择题”标题切选择题块。
4. 从 `paper.xml` 生成这一页的空号清单；同一题、同一小问区间内的空都收，缺标签的也收（例如 18(2)），区间外的不收（例如第 1 页不收 18(4)）。
5. 把子空候选对到空号，输出 `label_found`、`ocr_text`、`empty_candidate`。`empty_candidate` 只是提示，不是空答结论。
6. 用 Layout 区域交叉验证：
   - 每个题块必须被一个 Layout 文本区域覆盖；没有覆盖就记 `blocks_without_layout`。
   - Layout 文本区域落在题目跨度内、却不属于任何题块，记 `uncovered_layout_regions`，提示可能漏题。
   - Layout 的 `image`/`table`/`chart` 区域归到所在题块，记 `graphic_regions`；落在题块外的记 `graphics_outside_blocks`。
   - 机器判据是 `crosscheck.ok`；三个列表都为空才为 true。

子空候选只解决「有哪些子空、大致位于哪一行」，不写进跨页固定坐标，也不拿来裁图；长作答仍由题块整块读，越界由模型标 `ambiguous`。Layout 只做题块与图表交叉，不用来找子空。题块漏检不会静默：清单里对应空号在读数里缺失，第三步的对账会失败。

## 第二步 逐块读数

模型只看题块裁图，拿这一块的清单，按 [prompts/02-read.md](../prompts/02-read.md) 输出：

```json
{"student": "某生", "page": 1, "items": [
  {"id": "17(1)", "text": "…", "empty": false, "flags": []},
  {"id": "17(3)②", "text": "", "empty": true, "flags": []}
]}
```

要求：

1. 清单里的每个空号恰好出现一次，不省略、不重复、不新增。
2. 只允许 `id`、`text`、`empty`、`flags`；出现 `bbox`、`grid`、`span`、`bands` 等坐标字段直接判失败。
3. 空答写 `"empty": true`，不得写“无”“未作答”“/”。空答的定义是**该空没有任何可见作答**；图上写了字、画了图、标了箭头都不算空答。空答是文本结论，不由像素判。
4. 无法确定时写 `flags: ["ambiguous"]`，不猜；画图空（`kind=drawing`）画了东西就写 `"empty": false, "text": "（作图）", "flags": ["drawing"]`，并在 `note` 里用一句话写清画了什么（只描述画面，不判对错）；虚线框全空才写 `"empty": true, "flags": ["drawing"]`，`note` 写 `"未作答"`。
5. 同一题块里的多个小问按清单顺序读，不把上一空的文字并到下一空。
5b. **页与页并行、两遍一次发满**：2 名学生 × 2 页 × 2 遍 = 8 个空上下文 subagent 一次发出，不得一页一页等；记一行 `log_parallel.py --stage 02 --units <页数> --agents <8>`。
6. 两遍独立：第二遍不看第一遍 JSON，另起空上下文 subagent；两遍只比文本，框由题块固定。

## 第三步 落库与对账

```bash
python skill/scripts/read_store.py --batch 工作区/批次/<卷面标识> --student <学生> --page <页> \
  --read work/read-<学生>-p<页>.json \
  --read2 work/read-<学生>-p<页>-pass2.json \
  --checklist 02-scan/<学生>/blocks-p<页>/checklist-p<页>.json \
  --blocks 02-scan/<学生>/blocks-p<页>
```

裁决之后要再执行一次落库（把 `needs_human` 清空、让 02 闸门真正闭合），加 `--respect-adjudication`：

```bash
python skill/scripts/read_store.py ... --respect-adjudication
```

它沿用 `verify/page<页>.xml` 里 `decision=resolved` 的条目（两遍文本、reason、裁图原样保留），文本取上一轮裁决后落库的 `read-p<页>.json`，因此不再需要 `--allow-unresolved`。`--allow-unresolved` 只用于「裁决前先把读数落盘」的中间状态，不能拿它当最终闸门。

脚本做六件事：

1. 形状校验：只收允许字段；出现坐标字段直接失败。
2. 覆盖校验：清单里的空号必须全部出现，且只出现一次；缺失、重复、多余都失败。
3. 两遍合并：都空记空；一空一有字记有字并进待复核；两遍文本不一致进待复核；一致才落定。
4. OCR 交叉：`label_found` 时比 OCR 候选与模型文本；模型读空而 OCR 有候选、或两边文本不一致，写进 `coverage` 的提示，不静默改写。
5. Layout 交叉：读 `checklist.crosscheck.ok`；不是 true 就失败，不进入判分。
6. 写产物：规范 `read-p<页>.json`、`coverage-p<页>.json`、`parts.json`（所有空共用题块截图）、`transcribe-section-*.xml`、`verify/page<页>.xml`。

退出码 0 才进入判分；有覆盖错误、Layout 交叉未过或待复核时退出码 2。

两遍不一致的空必须看放大图裁决，再用 `record_adjudication.py --cases <裁决清单>` 写回 `verify/page<页>.xml`（`decision=resolved`，并按逐空重算 `meta@consistent`）。裁决条目必须带裁图路径，没有裁图的裁决脚本直接拒收；裁决清单与裁图放 `06-review/adjudication/`。

## 时间预算

1. OCR 单页 1.3 到 1.7 秒，Layout 单页约 0.6 秒（16 线程 CPU），都在识别开始时执行一次。
2. 题块裁图、子空候选与清单生成是毫秒级。
3. 模型按题块读，一页通常 2 到 5 块；两遍独立读，不读整页两遍。
4. 不在读数阶段反复试裁、调框、放大；无法确定时写 `ambiguous`，不进第二轮裁图循环。

## 闸门

1. `page_layout.py detect`、`ocr_page.py`、`page_blocks.py` 都退出码 0；`checklist-p<页>.json` 的 `crosscheck.ok` 为 true。
2. 每个学生每页有 `read-p<页>.json` 与 `work/read-<学生>-p<页>-pass2.json`，两遍都覆盖全部空号。
3. `read_store.py` 退出码 0：没有缺失、重复、坐标字段，没有待复核。
4. `verify/page<页>.xml` 的 `meta@compared` 为 `pass1-vs-pass2`，`consistent` 与实际一致。
5. 每个空都有 `parts.json` 截图路径；题块截图存在。
6. 三段 XML 过 xsd；`coverage-p<页>.json` 的 `ok` 为 true。

## 旧链路

`page_layout.py answer` 的横带、`sheet_structure.py` 的 `grid/span`、`grid_page.py`、`fine_parts.py` 已弃用，不再作为 OCR 的替代；只保留代码供旧 run 回溯，新 run 不混用。
