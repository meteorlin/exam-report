# 试卷结构化

## 单独运行

前置：运行目录已建，`01-paper/answers/` 有答案页图；不需要识别或判分产物。
命令：`validate_xml.py runs/<ts>/01-paper/paper.xml`，再用 `score.py --check-paper` 查分值合计。
产出：`01-paper/paper.xml`、按 L0 到 L3 裁好并通过 L3 的 `01-paper/figures/`、记录每张图 bbox 与 L3 结论的 `01-paper/figures.json`。
下游：02 识别按题号定位，03 判分取答案与采分点，05 报告取题干、考点与已裁好的图表。

## 目标

把卷面与官方答案做成逐空可对位的 `01-paper/paper.xml`，并把图表按卷面图表四级裁到 `01-paper/figures/`，供识别、判分、归因与报告引用。

## 输入

1. 试卷源：同一份卷子只选一种，优先级 DOCX/DOC > 可解析 PDF > 扫描 PDF/图片。DOCX 直接读段落/表格/内嵌图片，PDF 先读文字层，只有文字层缺失的扫描件与图片才走 OCR；其他格式不混入。解析结果在 `01-paper/paper.txt`、`01-paper/source.json` 与 `01-paper/page-images/`。
2. 官方答案：答案 PDF 转出的 `01-paper/answers/` 页图。
3. 考点枚举表：用户提供的 CSV 路径；skill 不预设它必须在项目根。

## 做什么

1. 按 `../prompts/01-paper.md` 逐页看卷面，按题号切到小问。
2. 再逐页看答案图，写每空的 `answer` 与 `rule`；含结构式、装置图、晶胞的答案必须看图核对。
3. 给每空标 `topic`，取自用户提供的考点枚举表；出现新考点先追加到表里，编号只增不改。
4. 配图按作用域绑定，不按题号硬编码：
   - `question@figure` 只放对整道题所有小问都适用的图，例如整题共用的流程图、反应式、装置全图；
   - `blank@figure` 只放只服务某一个小问的图，例如某一问的操作图、滴定曲线、晶胞、结构式；
   - 一道题只有一张图且所有小问都看它，才写题级；一张图只服务某个小问，就写空级，不写题级。
   - 渲染规则固定为：空级有图用空级；否则用题级；题级没有就不放图。不允许“题级有图就回退给所有小问”。
   - 多图用分号分隔。不要把整页图放进报告。图表按 [crop-protocol.md](crop-protocol.md) 的「卷面图表」四级裁：L0 定位题目区、L1 选中整图或整表、L2 收到边框/坐标轴/表头、L3 回看坐标轴、刻度、单位、图例、箭头、结构式端基是否齐全；L3 通过后才绑图。
5. 图表只能从本轮卷面页图按 L0 到 L3 现裁。禁止拿题库、旧 run 或上一份卷子的图表做模板匹配来反推 bbox；模板匹配会在双栏、缩放、页码不同的页面上整体错位，且纯白/页脚图也能骗过相似度。每张图/表在 `01-paper/figures.json` 写一条审计记录，字段见下节。L3 未过、bbox 缺失、哈希对不上的图不进入 `paper.xml`。
6. 每题分值以卷面与答题卡题头为准，不套固定题号段。题头只给整题总分时，按该题各空作答线与采分点拆分；无法确定时按该卷题头总分拆分，并在 `notes` 注明是估值。
7. 每空给 `prompt`，写该空的设问句；题干含多个小问时不要把整段题干塞进一个空。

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
      "grids": {"l0": "01-paper/crop-work/L0-q17ops.png",
                "l1": "01-paper/crop-work/L1-q17ops.png",
                "l2": "01-paper/crop-work/L2-q17ops.png"},
      "l3": {"status": "pass", "adjustments": 1,
             "checks": ["坐标轴", "刻度", "单位", "图例"],
             "note": "左缘扩 10px 后四个操作图完整"}
    }
  ]
}
```

1. `file` 与 `paper.xml` 的 `figure` 路径一致；`sha256` 是最终图文件的哈希。
2. `bbox` 是原图像素四整数，不能用缩放后坐标。
3. `l3.status` 只允许 `pass` 或 `needs-human`；进报告必须是 `pass`。
4. `l3.adjustments` 是 L3 扩边次数，0 到 2；超过 2 次标 needs-human，不进报告。
5. `l3.checks` 至少写实际检查过的项：坐标轴、刻度、单位、图例、表头、箭头、结构式端基。
6. `grids` 可选，有就写相对路径；冻结清单会一起收。
7. `figures.json` 是审计元数据，不替代 `paper.xml` 的 XSD 校验；模型转录仍只写 XML。

## 写 XML 的要点

1. 公式用 `_` 与 `^` 标记，例如 `SO_4^{2-}`、`10^{-2.89}`；不要在 XML 里写 LaTeX 或 HTML。
2. `bbox` 不在这里写；这里是题目结构，坐标留给识别阶段。
3. 根节点固定 `schema="paper"`、`version="1"`，子节点 `meta`、`items`、`notes`。

## 校验

```
python skill/chem-exam-report/scripts/validate_xml.py runs/<ts>/01-paper/paper.xml
```

只查试卷结构的分值与采分点合计：

```
python skill/chem-exam-report/scripts/score.py --run runs/<ts> --check-paper
```

## 闸门

1. 所有题分值合计等于 100，每空采分点合计等于该题分值。
2. 每空有 `answer`、`rule`、`topic`、`points`、`prompt`。
3. 参考答案与官方答案页逐条对过；发现答案本身可疑时在 `notes` 标出并停下报告，不按错答案判。
4. 配图有归属题号，逐页人工核对，且 L3 已通过（坐标轴、单位、图例、表头、箭头、结构式端基齐全）。
5. `figures.json` 覆盖所有被引用的图/表，每条有 bbox、sha256、L3 检查项与调整次数；`verify_pack.py` 的审计检查全过。

## 常见错误

1. 把步骤说明当成空。卷面「③第三步，合成II：……」没有作答线时不是空，不给分、不写进逐空表；逐页核对每个空是否真有作答线。
2. 把系数填空当成一个方程式空。像「4Fe^{2+}+O_2+4H_2O=2Fe_2O_3+8H^{+}」这种只填系数的题，按每个系数拆成独立空分别给分，不要求写整条方程式。
2. 采分点差额不处理。某题各空合计与题分不一致时，把差额记到「其他」空并在 `notes` 说明。
3. 答案只看文字层。公式、结构式、晶胞必须以答案页图为准，文字层只作机械核对。
