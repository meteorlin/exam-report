# 报告装配与渲染

## 单独运行

前置：`scores.json`、每个要出报告学生的 `analysis.xml`、`paper.xml`、`02-scan` 的块与 pass1；不需要冻结记录。
命令：`build_report.py --run runs/<ts>`，再对每个学生执行 `render_report.py --run runs/<ts> --student <姓名> --out 05-report/<姓名>/report.html`。
产出：`05-report/report.xml`、每生一份 `05-report/<姓名>/report.html`。
下游：06 冻结与 07 强校验；报告一改，冻结要重来。

## 目标

把判分、归因、聚类与识别差异装配成报告 XML，再渲染成单文件 HTML。数字只从判分数据来。整份报告是连续长页，不插入分页符；打印时按内容自然分页。

## 做什么

1. 确认 `03-score/scores.json` 与每个学生的 `score.xml`、`04-analysis/*/analysis.xml` 已经通过校验。
2. 装配报告 XML：

```
python skill/scripts/build_report.py --run runs/<ts>
```

`build_report.py` 从 score、analysis、refine、transcribe 与 `scores.json` 取数：错题卡、答案、学生作答、截图路径、聚类、识别提醒、班级汇总与教师分析文本（`05-report/teacher.txt`）。

3. 逐生渲染：

```
python skill/scripts/render_report.py --run runs/<ts> --student <姓名> --out 05-report/<姓名>/report.html
```

每个学生一份独立 HTML；`--student` 只保留该生的识别提醒、得分表、热力图行、考点、聚类与错题卡，报告里不出现其他学生的姓名、分数、聚类或教师分析。班级平均可作为背景，但不能把另一生的原始数据带进来。`report.xml` 仍是整批一份，脚本从同一份数据过滤。

4. 打开 `05-report/<姓名>/report.html` 抽查：识别提醒在前，结论居中，逐问题拆解在后；卡片里的学生作答、标准答案、截图三者对得上。

## 报告内容

1. 首页写明识别方式（OCR 题块与空号清单、两遍逐块读数、清单覆盖对账）、样本量限制、采分点为按题面估值；目录用锚点链接跳到四大部分和各问题聚类。
2. 识别提醒逐条写学生、题号、空号、块 id、不确定点与处置。
3. 结论含总分、按题号热力图（格内原始得分、颜色表得分率、扣分题加框）、被扣分考点、按考点聚合、问题聚类与可提分、全班汇总与教师层面分析。
4. 逐问题拆解按问题聚类组织，一类问题一张卡；卡内列出该类的全部错空，每个错空含题干、选项、学生作答、标准答案、为什么错、答题卡截图、同考点变式与训练答案过程。最后给“接下来两周怎么练”，按聚类写建议与可提分。
5. 题干引用图的卡片只贴经版面候选并按 L3 确认过的图或表，不贴整页；配图解析规则固定为：`blank@figure` 优先；没有才用 `question@figure`；两者都没有就不放图。`question@figure` 只应放整题通用的图，只服务某个小问的图必须放 `blank@figure`，否则会被错误回退给其他小问。
6. 变式题带图时贴 `practice/figure` 指向的图，图来自题库并已复制到 `04-analysis/figures/`；题干提到图却没有图时，渲染器会标红提示，不静默放过。
7. 答题卡截图按空取：`02-scan/<姓名>/parts.json` 由 `sheet_structure.py` 或 `read_store.py` 写入；清单式读数（P0）用题块截图，同一题的多个空共用一张题块图。需要逐空截图时，人工裁切该页对应区域，不建跨页固定坐标，不把 bbox 写进 skill。缺该空时先补读，确实没有作答线才用文字占位。

## 渲染器的回验

`render_report.py` 从 `scores.json` 现算总分、热力图、考点聚合，并逐项回验：

1. `report.xml` 的 `student@total` 与 `@lost` 等于计算值。
2. 每个 `cluster@lost` 等于组内逐空失分之和。
3. 聚类覆盖的空与错题清单完全一致。
4. 每个 `wrong@got` 与判分一致，满分题不出现在错题里。
5. 总分加可提分等于 100。

任一不一致即退出码 2，不静默改数。

## 闸门

1. 一致性检查通过。
2. 单文件 HTML，图片 base64 内嵌，无外部链接。
3. 错题卡数量等于错空数，每张都有截图与配题。
4. 识别提醒没有空题号或空号。

## 常见错误

1. 卡片显示整块文本。一个块含多个空时按空号取行，取不到写「（空答）」。
2. 「为什么错」用聚类层 cause。应优先用该空 `score.xml` 的 reason，聚类 cause 只作补充。
3. 重建报告后忘记重新冻结。`build_report.py` 会改写 `report.xml` 与 `report.html`，冻结必须重来。
