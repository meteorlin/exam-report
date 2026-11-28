# 试卷结构化

## 单独运行

前置：批次目录已建，`01-paper/answers/` 有答案页图；不需要识别或判分产物。
命令：`page_layout.py paper`（图表候选与题目区）、`validate_xml.py 工作区/批次/<卷面标识>/01-paper/paper.xml`，再用 `score.py --check-paper` 查分值合计。
产出：`01-paper/page-layout-p<页>/zones.json`、`page-zones.png`、`figures/F*.png`；`01-paper/paper.xml`、按 L3 确认后的 `01-paper/figures/`、记录每张图 bbox 与 L3 结论的 `01-paper/figures.json`。
下游：02 识别按题号定位，03 判分取答案与采分点，05 报告取题干、考点与已裁好的图表。

## 目标

把卷面与官方答案做成逐空可对位的 `01-paper/paper.xml`，并把图表按卷面图表四级裁到 `01-paper/figures/`，供识别、判分、归因与报告引用。

## 两条硬规矩（违反即返工）

1. **不许用文字层或自制脚本直接拼 `paper.xml`**。看到 `work/build_paper.py`、`build_scores.py` 这类「把题目硬编码进 Python 再吐 XML」的做法，视为本环节没做：文字层里没有图，题干一旦靠人脑补写「（配图：…）」「（表格：…）」，报告就永远只有文字。`paper.xml` 必须是从页图逐题读出来的。
2. **题干提到图/表就必须绑图**。`stem`/`option`/`sub` 里出现「如图、下图、如图所示、图中、示意图、图表、图 1、图 a、表格、下表」这类**跨学科的图/表指代**，而该题 `question@figure` 与所有 `blank@figure` 都为空，`verify_pack.py` 直接阻断。要么把图按 L1–L3 裁出来绑上，要么改写题干让它不再依赖图（几乎不会成立——那就老实裁图）。
   - 各科自己的名物（物理/化学的装置、电路，地理的地图，历史的漫画，生物的显微照片……）不在硬判据里：它们只进「回头看一眼」的提示。看到提示就回原页确认，有图就绑。
   - `01-paper/figures.json` **不论引用多少张都必须存在**：一张图都没引用时写 `{"figures": []}`，表示「已逐题核过、本题确无图表」。文件缺失时，「本题无图表」和「压根没核图表」在产物里长得一模一样，闸门分不出来。

## 输入

1. 试卷源：同一份卷子只选一种，优先级 DOCX/DOC > 可解析 PDF > 扫描 PDF/图片。DOCX 直接读段落/表格/内嵌图片，PDF 先读文字层，只有文字层缺失的扫描件与图片才走 OCR；其他格式不混入。解析结果在 `01-paper/paper.txt`、`01-paper/source.json` 与 `01-paper/page-images/`。
2. 官方答案：答案 PDF 转出的 `01-paper/answers/` 页图。
3. 考点枚举表：用户提供的 CSV，**位置不限，不要求在项目根**。建 run 时 `ingest.py --topics <csv>` 将其登记到 `00-topics.json`（记录路径与 sha256）；也可设置 `EXAM_TOPICS`。两者均未提供时，`topic` 填写题目自带的知识板块或编号，`verify_pack.py` 将「同一聚类同一知识板块」一项标记为跳过。

## 做什么

1. 按 `../prompts/01-paper.md` 逐页看卷面，按题号切到小问。
2. 每页先执行一次版面候选，拿题目区与图表候选，再结构化成题：

```
python skill/scripts/page_layout.py paper \
  --image 工作区/批次/<卷面标识>/01-paper/pages/<页>.png \
  --out 工作区/批次/<卷面标识>/01-paper/page-layout-p<页> --page <页>
```

`zones.json` 给 `Z1..Zn` 题目区与 `F1..Fm` 图表候选（`image`/`table`/`chart`，已加 10px 边距裁到 `figures/`）。模型按 `page-zones.png` 认题、按 `F*` 认图，不再用 100px/50px 网格手工量 bbox。候选只是起点，进报告前仍过 L3 回看。

3. 再逐页看答案图，写每空的 `answer` 与 `rule`；含图、表、示意图的答案必须看图核对。
4. 给每空标 `topic`，取自用户提供的考点枚举表；出现新考点先追加到表里，编号只增不改。
5. 配图按作用域绑定，不按题号硬编码：
   - `question@figure` 只放对整道题所有小问都适用的图，例如整题共用的流程图、示意图、装置全图；
   - `blank@figure` 只放只服务某一个小问的图，例如某一问的流程图、曲线、表格、示意图；
   - 一道题只有一张图且所有小问都看它，才写题级；一张图只服务某个小问，就写空级，不写题级。
   - 渲染规则固定为：空级有图用空级；否则用题级；题级没有就不放图。不允许“题级有图就回退给所有小问”。
   - 多图用分号分隔。不得把整页图放进报告。图表按 [crop-protocol.md](crop-protocol.md) 的「卷面图表」四级裁：L0 定位题目区、L1 选中整图或整表、L2 收到边框/坐标轴/表头、L3 回看坐标轴、刻度、单位、图例、箭头、图形端部是否齐全；L3 通过后才绑图。
6. 图表只能从本轮卷面页图按 L0 到 L3 现裁，而且页图必须是 `inputs.json` 里登记的那套卷面源（同一份卷子只选一种源）。禁止拿题库、旧 run 或上一份卷子的图表做模板匹配来反推 bbox；模板匹配会在双栏、缩放、页码不同的页面上整体错位，且纯白/页脚图也能骗过相似度。同一份卷子的文字与图来自两个不同文件（例如文字读 DOCX、图裁自另一套扫描图）时，页码与配图都会错位，`figures.json` 的 `source_image` 必须写登记源的真实路径，`verify_pack.py` 会逐条核对，换源直接阻断。每张图/表在 `01-paper/figures.json` 写一条审计记录，字段见下节。L3 未过、bbox 缺失、哈希对不上的图不进入 `paper.xml`。
7. 每题分值以卷面与答题卡题头为准，不套固定题号段。题头只给整题总分时，按该题各空作答线与采分点拆分；无法确定时按该卷题头总分拆分，并在 `notes` 注明是估值。
8. 题干与小问必须分开（paper v2）：
   - `stem` 只放整题共用的材料与总述，不把小问逐条塞进去；
   - 每个小问一条 `<sub no="1">（1）……</sub>`，文本就是卷面上这个小问的设问句；
   - 每个 `<blank>` 必须带 `sub="<小问序号>"`，指到它所属的小问；
   - 一道题只有一个小问（多数选择题）时也写一条 `sub`，`no="1"`，空挂 `sub="1"`。
   渲染按 `sub` 逐段输出，换行由结构保证，不靠字符串里的 `\n`。每空的 `prompt` 仍写该空的设问句，但不再复制整段题干。

## 图表审计清单

`01-paper/figures.json` 是 L3 的审计记录，随冻结清单一并定稿。每张被 `paper.xml` 引用的图/表一条：

```json
{
  "version": 1,
  "figures": [
    {
      "id": "q17ops",
      "file": "01-paper/figures/q17ops.jpg",
      "page": 4,
      "question": "17",
      "blanks": ["某空 id"],
      "kind": "diagram",
      "bbox": [20, 1320, 1100, 340],
      "sha256": "…",
      "candidate": "01-paper/page-layout-p4/figures/F2.png",
      "l3": {"status": "pass", "adjustments": 1,
             "checks": ["坐标轴", "刻度", "单位", "图例"],
             "note": "版面候选左缘扩 10px 后四个操作图完整"}
    }
  ]
}
```

1. `file` 与 `paper.xml` 的 `figure` 路径一致；`sha256` 是最终图文件的哈希。
2. `bbox` 是原图像素四整数，不能用缩放后坐标。
3. `l3.status` 只允许 `pass` 或 `needs-human`；进报告必须是 `pass`。
4. `l3.adjustments` 是 L3 扩边次数，0 到 2；超过 2 次标 needs-human，不进报告。
5. `l3.checks` 至少写实际检查过的项：坐标轴、刻度、单位、图例、表头、箭头、图形端部。
6. `candidate` 可选，写版面候选 `F*` 的相对路径；冻结清单会一起收。
7. `figures.json` 是审计元数据，不替代 `paper.xml` 的 XSD 校验；模型转录仍只写 XML。

## 写 XML 的要点

1. 上下标用 `_` 与 `^` 标记，例如 `X^{2+}`、`10^{-2.89}`；不得在 XML 里写 LaTeX 或 HTML。
2. `bbox` 不在这里写；这里是题目结构，坐标留给识别阶段。
3. 根节点固定 `schema="paper"`、`version="1"`，子节点 `meta`、`items`、`notes`。

## 校验

```
python skill/scripts/validate_xml.py 工作区/批次/<卷面标识>/01-paper/paper.xml
```

只查试卷结构的分值与采分点合计：

```
python skill/scripts/score.py --batch 工作区/批次/<卷面标识> --check-paper
```

## 发布卷面资产

试卷结构通过校验后发布一次；同一个卷子的其他班直接复用，不再重做 01：

```bash
python skill/scripts/paper_asset.py --publish --batch 工作区/批次/<卷面标识>
```

`01-paper/figures.json` 缺失时发布直接失败：没有它，下一个班复用的资产就缺了图表审计清单。

资产写在 `工作区/试卷/<卷面标识>/`：`paper.xml`、`figures/`、`figures.json`、`source.json`、页图与
`asset.json`（论文哈希、来源、发布自哪个批次）。批次清单 `00-manifest.json` 会记下这笔哈希；
之后再改 `paper.xml` 要重新发布，否则 `watchdog --audit --stage 1` 会报「卷面资产与批次不一致」。

## 闸门

1. 所有题分值合计等于 100，每空采分点合计等于该题分值。
2. 每空有 `answer`、`rule`、`topic`、`points`、`prompt`、`sub`；每个 `sub` 指向的小问存在。
3. 参考答案与官方答案页逐条对过；发现答案本身可疑时在 `notes` 标出并停下报告，不按错答案判。
4. 配图有归属题号，逐页人工核对，且 L3 已通过（坐标轴、单位、图例、表头、箭头、图形端部齐全）。
   **题干提到图/表却没有绑图，直接不合格**（`verify_pack.py`「题干提到图/表就绑了图」会点名到题）。
5. `figures.json` 覆盖所有被引用的图/表，每条有 bbox、sha256、L3 检查项与调整次数；`verify_pack.py` 的审计检查全过。**没有引用任何图时也要有这份文件**（`{"figures": []}`），否则视为没核过图表。

## 常见错误

1. 把步骤说明当成空。卷面「③第三步，合成II：……」没有作答线时不是空，不给分、不写进逐空表；逐页核对每个空是否真有作答线。
2. 把并排的一组空当成一个空。同一行有几条作答线就拆几个空分别给分，不合并成一整条作答。
2. 采分点差额不处理。某题各空合计与题分不一致时，把差额记到「其他」空并在 `notes` 说明。
3. 答案只看文字层。公式、图表必须以答案页图为准，文字层只作机械核对。
