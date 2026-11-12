# 归因、配题与聚类

## 单独运行

前置：`03-score/scores.json` 与 `01-paper/paper.xml`；不需要报告产物。
命令：`validate_xml.py runs/<ts>/04-analysis/<姓名>/analysis.xml`。
产出：`04-analysis/<姓名>/analysis.xml`，含错因、配题与聚类。
下游：05 报告按空取配题与聚类，并回验可提分合计。

## 目标

对每个错空写清为什么错，配同考点同题型的变式，并把错空按问题性质聚成若干组。

## 做什么

1. 按 `../prompts/07-analysis.md` 写 `04-analysis/<姓名>/analysis.xml`。
2. 一个错因一条 `item`：`topic`、`blank`、`kind`、`cause`、`evidence`、`variant`、`gap`，内嵌 `practice`（`stem`、`answer`、`solution`，可选 `figure`）。
3. `blank` 可写多个空，用分号分隔；同一错因覆盖多个空时写在一起。
4. `evidence` 指向真实存在的块 id，报告卡片用它取截图。
5. 归因落到学生实际写法：选择题写他选了哪个、错在哪；主观题写错在第一步还是最后一步；空答写未作答。
6. 配题先查跨年题库 `<题库>/<年份>/paper.xml`（用户提供的各年都要有）；按 `topic` 找同考点同题型变式，找不到同考点再自编，`gap` 写缺口说明。只做当前卷、不建题库，训练题就没有题源。训练答案必须给过程：列式、代入、结果、判断依据。
7. 变式题带图时，把图从题库复制到 `04-analysis/figures/`，在 `practice/figure` 写相对运行目录的路径；题干提到图却没有图时，补图或改写题干，不留悬空引用。报告按 `practice/figure` 内嵌该图。

## 聚类

1. 在同一个 `analysis.xml` 的 `items` 下写 `cluster`：`id`、`name`、`topics`、`blanks`、`lost`、`advice`。
2. 聚类名写学生的问题，不写考点名。
3. 每个错空只归一个聚类；`lost` 等于组内各空失分之和。
4. 各聚类 `lost` 合计等于该生失分，总分加可提分等于 100。

## 校验

```
python skill/scripts/validate_xml.py runs/<ts>/04-analysis/<姓名>/analysis.xml
```

聚类合计与配题覆盖在 `render_report.py` 里回验，任一空没有归因与配题会直接报错。

## 闸门

1. 错题清单里的每个空都有 `item`，且有 `variant` 或 `gap`；配题优先来自 `题库/` 的同考点变式。
2. 每个聚类只覆盖错空，`lost` 与逐空失分一致。
3. 训练答案含过程，不是只给结论。
4. 聚类名指向学生的问题，不是考点复述。
5. 变式题题干提到图时，`practice/figure` 有真实存在的图；题图不得指向运行目录之外。

## 常见错误

1. 归因写考点名。写成「该考点薄弱」不可用，要写「只会套一个固定公式，未用题设条件」。
2. 同一空被两组聚类重复计入，导致可提分合计大于失分。
3. 配题只换数字不换考点，或答案只给结果不给过程。

