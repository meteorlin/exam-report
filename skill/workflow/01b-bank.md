# 01b 题库（四册）

题库每一年一册：`工作区/题库/<年份>/paper.xml`（v2）+ `figures/`（题图）+ `figures/answers/`（答案图）
+ `figures.json` + `source.json`。结构、每空答案、空与小问的对应，全部由**模型读文本**产出，
见 `prompts/01b-paper.md`；脚本只做抽取与校验。题库是工作区里跨批次长期保留的资产，建库不依赖任何批次；
`--bank` 不给时就是 `工作区/题库`，换位置用 `--bank` 或 `EXAM_BANK`。

```bash
# 1) 抽文本 + 导出图片（WMF/EMF 自动转 PNG；两张图分两个目录，互不覆盖）
#    中间文本放题库下的 .work/：以点开头，不进指纹、不算题库内容
python skill/scripts/extract_paper_text.py --source <卷子.docx> --out 工作区/题库/.work/<年>-text.txt \
    --fig-dir 工作区/题库/<年>/figures/answers --question-source docx

# 2) 模型据文本写 工作区/题库/<年>/paper.xml（答案图引用 figures/answers/<文件>）

# 3) 校验与绑图
python skill/scripts/validate_xml.py --schema paper --file 工作区/题库/<年>/paper.xml
python skill/scripts/bank_figures.py --bank 工作区/题库 --source-dir <真题目录>   # 只写 figures/，不动 figures/answers/
python skill/scripts/bank_captions.py --bank 工作区/题库 --list 工作区/题库/.work/caption-todo.txt
python skill/scripts/bank_captions.py --bank 工作区/题库 --apply captions.json   # 模型写好的 caption

# 4) 闸门；只交了一部分年份就用 --years 限定，避免覆盖检查误报
python skill/scripts/bank_check.py --bank 工作区/题库 --source-dir <真题目录> --years 2025
```

## 题目区取哪个源

`--question-source` 三档：`docx`（默认，稳妥）、`pdf`、`auto`。

- DOCX 里的公式/专业符号常以 OLE 对象给出，文本层里是空的；但表格结构、选项顺序是对的。
- PDF 文字层里式子就是文本，但**双栏/A3 拼版会打乱表格行序与选项顺序**，且电荷、上下标常被拆行。
- 经验：单栏 PDF 用 `pdf` 更合适；双栏或 A3 拼版用 `docx`，表格由 DOCX 补（行首 `表格｜`）。

## 图属于哪一问

bank_figures.py 按图在卷面出现的位置记 sub（图片落在两个 （n） 之间就属于第 n 问；
落在第一个小问之前属于题干），并给多小问的题写 sub@figure。
bank_check.py 的 P0 会查：

- 多小问的题，图必须能落到某一问，或题干本身在说图/工艺/操作/下列；
- 落到的小问文字里要能看出它在说图（图/表/装置/曲线/流程/示意/操作/下列/如下/工艺/设备）；
- 都对不上就阻断，确属特殊情况在 source.json 的 figure_sub_waivers 登记文件与理由。

bank_figures.py 默认不收 VML/OLE 图（公式对象多是 VML，收进来会把公式碎片当配图）；
确实有真题图只以 VML 存在时加 --include-vml，再人工核一遍。

## 并发

四册（2022–2025）互相独立，**按年并行**：每册只写自己目录下的 `paper.xml`/`figures.json`/`source.json`，
不得碰别的册，也不得改 `01-paper/`。发满后记一行：
`python skill/scripts/log_parallel.py --batch <run> --stage 01b --units 4 --agents 4 --note "按年"`。
合并后只执行一次 `bank_check.py`。

## 硬规矩

1. 每个空都有答案；没有就是读错了。禁止「待补」「以图片给出」「答案缺失」。
2. 空与答案的对应由模型判断，代码不按序号硬配。
3. 终检：让模型按题把卷子重做一遍，逐空核对；结论写 `source.json` 的 `self_check`
   （`checked_blanks` 必须等于空白数）。
4. 每张图都要有 caption（`figures.json`）；答案图的内容说明写 `source.json` 的 `answer_images`。
   4d. **答案图必须是不透明的白底图**：报告会把图压成 JPEG 内嵌，带透明通道的 PNG 透明区会变黑，黑线条的答案图整张看不见。`extract_paper_text.py` 落盘时已自动压白底；手工补图也要先压白底，再放进 `figures/answers/`。
4b. **答案是图的空必须挂 `answerImage`，不能只写文字转写**：答案区里是「⟦图:doc-NNN.png⟧」的位置
   （轨道表示式、结构简式、装置图、曲线、晶胞投影），把那张图复制到 `<年份>/figures/answers/`，
   在该空写 `<answerImage>figures/answers/<文件名></answerImage>`，`<answer>` 只留一句概括
   （如「基态 Fe^{2+} 的 3d 电子轨道表示式」），细节交给图。`source.json` 的 `answer_images` 按空号
   登记 `file` 与 `caption`。把图转写成「↑↓ ↑ ↑ ↑ ↑」这类文字，`bank_check.py` 会按
   「答案写成了图片的文字说明」阻断（确属特殊情况在 `answer_text_waivers` 登记理由）。
   图是下游配题时行内引用的唯一来源：题库丢了这张图，变式只能用 caption 顶，学生就看不到图。
4c. **每张图要记 `order`（出现顺序）**：`figures.json` 里每张图必须有 `order`。卷面来源（有 `page` 与真实 `bbox`）按 `(page, y, x)` 排，`order_basis: page_bbox`；DOCX 来源（`bbox` 是 `[0,0,w,h]`、没有版面坐标）只能按 `(题号, 小问号或 0, 文档内先后)` 重建，`order_basis: question_sub`。`sub@figure` 里挂多张图时，必须按 `order` 从小到大用 `;` 拼，`bank_check.py` 会核对。下游配题、报告排版都按这个顺序，不靠模型判断「哪张先」。
5. 题库必须覆盖真题源的每一年；**只交部分年份时用 `--years` 限定**，覆盖检查就不会误报。
6. 不得按常识改原卷数据（Ksp、数值、条件）；不确定标 `ambiguous` 写进 `source.json`。
7. 新考点编号只增不改，写进 `source.json` 的 `topics_added`，交人补录进考点枚举表。
8. 题库没有表格元素，题干里的表格用 `表：列1｜列2｜列3；行1｜…｜…；行2｜…｜…` 内联进 `<sub>`/`<stem>`（列用全角 `｜`，行用 `；`，整段以 `。` 结束）；
   `bank_check.py` 见到内联表格就不再按「缺图」拦。
