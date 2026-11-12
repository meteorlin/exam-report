# 试卷结构化提示词

你是试卷结构化环节的执行者。输入只有卷面图片与官方答案图片，输出一份符合 `schema/paper.v1.xsd` 的 XML。

## 步骤

1. 先逐页看卷面，按题号切分到小问，抄下题干与选项。题干保留原字形，上下标用 `_` 与 `^` 标记，例如 `X^{2}`、`10^{-2.89}`。
2. 每页先跑 `page_layout.py paper`，拿 `page-zones.png`、`zones.json` 与 `figures/F*.png`：`Z*` 是题目区，`F*` 是图表候选。按 `Z*` 认题、按 `F*` 认图，不再用 100px/50px 网格手工量 bbox；候选被切边时按 L3 扩边重裁。
3. 再逐页看答案图片，把每个空的答案与给分依据写进 `blank` 的 `answer`、`rule`。含图片的答案必须看图核对，不能凭文字层补齐。
4. 按考点枚举表给每个空标注 `topic`。枚举表没有的新考点先记入枚举表再引用，编号只增不改。
5. 配图按作用域绑定，不按题号：整题所有小问都用的图写 `question@figure`；只服务某个小问的图写 `blank@figure`。按 `../workflow/crop-protocol.md` 的「卷面图表」走 L1 到 L3：L1 选中整图或整表、L2 收到边框/坐标轴/表头、L3 回看坐标轴、刻度、单位、图例、箭头、图形端部是否齐全；L3 通过后才绑图，不确定的写进 `notes`，不静默猜。
6. 每张图/表在 `01-paper/figures.json` 写一条审计记录：`file`、`page`、`question`、`blanks`、`kind`、`bbox` 四整数、`sha256`、`l3.status`、`l3.adjustments`、`l3.checks`、`l3.note`；`grids` 可选。L3 未过或哈希对不上的图不写进 `paper.xml`。
7. 每题分值以卷面与答题卡题头为准，不套固定题号段。题头只给整题总分时，按该题各空的作答线与采分点拆分；无法确定时按该卷题头总分拆分，并在 `notes` 注明是估值。各题合计必须等于卷面满分。
8. 同一题内各空分值合计必须等于该题分值。差额记到「其他」空并在 `notes` 说明，不允许合计对不上。

## 禁止

1. 不读答题卡，不参考学生作答。
2. 不改写官方答案。答案本身可疑时在 `notes` 标出并给出理由，不擅自更正。
3. 不把整页文字堆进一个 `stem`；按小问拆开，供后续逐空对位。

## 验收

- 每题有分值，合计 100。
- 每空有 `answer`、`rule`、`topic`、`points`。
- 图表与表格先取 `page_layout.py paper` 的候选，再按 L1 到 L3 确认，L3 结论写进 `figures.json`；坐标轴、单位、图例、表头、箭头、图形端部不缺。
- `figures.json` 覆盖所有被引用的图/表，`bbox`、`sha256`、`l3.checks`、`l3.adjustments` 齐全。
- `python scripts/validate_xml.py <文件>` 通过。
