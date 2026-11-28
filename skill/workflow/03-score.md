# 判分

## 单独运行

前置：`01-paper/paper.xml` 与至少一个区段转录 `transcribe-section-*.xml`；`verify` 里有未决块时先裁决再判分。
命令：`score.py --run runs/<ts> --report`。只放一个学生的 `score.xml` 时，汇总只统计该生。
考点名来自考点枚举表：`--topics <csv>`、`EXAM_TOPICS`、run 内 `00-topics.json` 登记，或项目根唯一的考点表 CSV；都没有时只显示编号，不报错。
产出：`03-score/<姓名>/score.xml`、`scores.json`。
下游：04 归因与 05 报告都以 `scores.json` 为准。

## 目标

按采分点逐空判分，产出可回溯到裁剪图的 `03-score/<姓名>/score.xml` 与汇总数据。

## 做什么

1. 按 `../prompts/06-score.md` 写 `score.xml`，一个采分点一条 `item`。
2. 每条带 `topic`、`blank`、`rule`、`max`、`got`、`basis`；需要解释时写 `reason`。
3. `got` 之和等于该空得分；同一空各条 `max` 之和等于该空分值。
4. 空答写 `empty="true"`，记 0 分，理由不得写「与标准等价」。
5. 先做严格匹配与归一化（空白、中英标点、全半角）；不严格相等的作答看小图判断，不直接判错，判断理由落到作答内容上。
6. 表达式只比结构是否等价，不比字面；系数、条件、单位有争议时看小图判断并记录依据。
7. 参考答案先核官方原件。发现答案本身有误，在 `notes` 记录并停下报告。

## 汇总

```
python skill/scripts/score.py --run runs/<ts> --report
```

产出 `03-score/scores.json`、`heatmap.csv`、`topics.csv`。

## 错题复读

判分定稿前，把每个错空的小图单独放大再看一遍，与转录文本逐条比对：

```
python skill/scripts/recheck_blocks.py --run runs/<ts>
```

只看错题块，不看整页，也不看参考答案。整页叠框与 `pack_verify` 只能查出裁到邻行、漏空、串行，查不出「字读错」「划掉的笔迹被当成作答」「两个选项并成一项」，本环节是唯一的拦截点。

发现不一致，回 `work/read-<学生>-p<页>.json` 改文本，重新执行 `read_store.py` 与判分；改过判分的，`04-analysis` 的归因与聚类要跟着重算。

## 检查

1. 每题分值合计等于卷面满分。
2. 每空采分点 `max` 合计等于该空分值。
3. 每个空都有判分，不出现未知空。
4. `got` 不超过 `max`，也不超过空分。
5. 空答确实为 0。
6. 每页都有 `verify/page<N>.xml`，且 `meta@compared` 为 `pass1-vs-pass2`；只有一遍读数的页，`score.py` 直接报错拒绝出分。

## 闸门

1. `score.py` 的报告零错误。
2. 执行过 `recheck_blocks.py`，错题块复读没有未决差异。
3. 逐题得分与总分可加，且与报告一致。
4. 判分与理由一致：写「不能得分」就不记半分；给半分要指出对在哪、错在哪。

## 常见错误

1. 同一错误两人判法不同。先定尺度再判，例如缺一个关键步骤统一扣一半，并在 `notes` 说明。
2. 把部分分写成整分。半分只用于确实只对了一部分的空，理由要写清缺哪一步。
3. 只看字符串。标点、全半角、上下标差异交给看图判断，不得用一条条规则穷举。
