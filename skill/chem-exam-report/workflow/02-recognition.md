# 三步识别与两遍自校

## 单独运行

前置：`01-paper/paper.xml` 与答题卡图；不需要判分或报告产物。可以只跑某个学生、某一页。
命令：`crop.py refine`、`compare_passes.py`、`validate_xml.py`。
产出：`blocks/`、`transcribe-pass1`、`transcribe-pass2`、`verify`。
下游：03 判分读 pass1 与 verify，05 报告读块截图。

## 目标

对每个学生的每一页，先粗分到题，再精裁到空，再逐块转录两遍，差异逐块裁决，产出块清单、小图与可回溯的转录。

## 第一步 粗分区

1. 按 `../prompts/02-coarse.md` 看整页，按题给 `work` 框；试卷页另给 `stem`、`answer`、`figure`。
2. 写 `02-scan/<姓名>/coarse-p1.xml`，`bbox` 用原图像素整数。
3. 只求不漏题、不漏作答区、不错位，不要求精确到空。

## 第二步 精裁

0. 没有 `coarse-p1.xml`、`coarse-p2.xml` 不得写 refine。refine 每条 `parent` 必须指向粗分块 id，不能直接写 `p1`/`p2`。每页先记四角配准点或单页 homography，再逐块量 bbox；禁止用一个整页全局线性变换套所有块。
1. 按 `../prompts/03-refine.md` 把每个粗框收紧到一处作答、一行答案或一张配图。
2. bbox 对齐到作答行，上下各留 8 到 15 像素；多行分式按最上沿到最下沿给高度。
3. 写 `refine-p1.xml`，每条带 `parent`、`bbox`、`crop`、`blank`；配图单独一条，`type="figure"`。
4. 原图裁、裁完再摆正；不在旋转后的画布上量坐标。
5. 生成小图并回看：

```
python skill/chem-exam-report/scripts/crop.py refine --run runs/<ts> --xml 02-scan/<姓名>/refine-p1.xml --check
python skill/chem-exam-report/scripts/crop.py sheet --dir runs/<ts>/02-scan/<姓名>/blocks --out runs/<ts>/work/sheet-p1.png
```

6. 回看拼图：编号在不在、笔画贴不贴边、多行分式有没有切掉上半截。不通过就改 bbox 重裁。

### 尺寸与数量

1. 单块短边不超过 400 像素，长边不超过 1200 像素；超限回本步拆块，不降分辨率。
2. 单页块数不超过 60；超限先查是否把同一道题切碎。

### 谁来定 bbox

几何由主链路或确定性脚本定，subagent 只转录已经锁定的 crop。不要给 subagent 一句“按 skill 找 bbox”就让它交最终裁图：它看不到主链路的标尺、已知偏移和上一轮失败位置，L0 到 L3 会退化成猜坐标。

bbox 一律本轮现算。可以复用程序、提示词、schema 与题库，不能复用某份卷子或某张答题卡的历史裁图、历史坐标、历史脚本常量。旧 run 与本轮之外的材料级产物只作废件，不进入新 run；本轮临时脚本与图只放 `runs/<ts>/work/`，项目根不得建 `_tmp`/`tmp`/`work`。

每页、每块独立配准。禁止用一个整页全局线性变换套所有块；禁止把一套 bbox 常量复制到另一份卷子或另一张答题卡。每块裁完必须 1:1 叠框回看，确认框内只有本空、最后一行与上下标完整。

1. 主链路先按 `crop-protocol.md` 标定题目区、作答线与 bbox，跑 `crop.py` 出块。
2. 主链路逐块叠框回看，确认题号、作答线、最后一行、上下标都在框内；通过后把 crop 锁死。
3. subagent 只读锁死的块图做 pass1/pass2 转录；发现切边只报 `cut`，不自己改 bbox。
4. 任何 bbox 改动回到主链路重跑 `crop.py`，并重做该块的两遍转录。

### 逐空取证（答题卡）

单块裁剪按 [crop-protocol.md](crop-protocol.md) 的四级细化执行：L0 整页 100px 网格、L1 题目区 50px 网格、L2 作答行 25px 网格、L3 裁剪回看与扩边。空答区域不按墨迹筛掉；没有作答线的空单独记「无线」。卷面图表已在 01 按卷面图表四级裁好，02 不重复裁整页。

1. 一个块含多个空时，在 refine 的 item 下加 `part`，这是逐空截图用的相对范围：
   `<part blank="某空 id" top="0.45" bottom="1" left="0" right="1"/>`，`top/bottom/left/right` 都是块内 0 到 1 的比例。
2. 生成逐空小图：

```
python skill/chem-exam-report/scripts/crop.py parts --run runs/<ts> --xml 02-scan/<姓名>/refine-p1.xml
```

产出 `02-scan/<姓名>/parts/*.png` 与 `parts.json`（空号到小图的映射）。报告优先用逐空小图；没有 part 的空先补 part 重裁，确实没有作答线才用文字占位，不拿整块截图顶替。
3. 页面里的图与表不靠整页截图。试卷结构阶段就把每题、每空的配图按 L0 到 L3 单独裁到 `01-paper/figures/`，在 `paper.xml` 的 `question@figure` 或 `blank@figure` 引用，多图用分号分隔；L3 未通过的图不进入报告。

## 第三步 转录与两遍自校

1. 第一遍按 `../prompts/04-transcribe.md` 看小图，写 `transcribe-pass1/page1.xml`。
2. 第二遍交给空上下文 subagent：只给块清单与 `crops`，禁止读 `transcribe-pass1`、`paper.xml` 与答案，写 `transcribe-pass2/page1.xml`。
3. 比对：

```
python skill/chem-exam-report/scripts/compare_passes.py --run runs/<ts> --student <姓名> --page 1 \
  --pass1 02-scan/<姓名>/transcribe-pass1/page1.xml \
  --pass2 02-scan/<姓名>/transcribe-pass2/page1.xml \
  --out 02-scan/<姓名>/verify/page1.xml --write
```

4. `compare_passes.py` 的比对规则：
   - 空白、句号、逗号、括号、引号、分号、冒号、问号、叹号都不参与比对，只看实质字符与 `= + - → ⇌ ↑ ↓`；
   - 作图题按 `paper.xml` 的 `kind="draw"` 或题干含“画出/作图/示意图/虚线框”识别，按要素比对（电极、电源、溶液、电解装置等），两边都有算一致，不逐字比 caption；
   - 实质字符不同仍报差异，不静默放过。
5. 差异块写进 `verify/*.xml`：保留两遍文本，`decision` 取 `resolved`、`needs-human`、`recheck-crop`，`reason` 写裁决依据。
6. 需要老师裁决时，生成 `02-scan/裁决表.md`：每块列空号、两遍文本和空着的「最终读法」；老师填完，按最终读法同时回填 pass1 与 pass2，再重跑比对，四页都到 100% 才能判分。
7. 字符级与结构级差异看小图裁决；块被切就标 `recheck-crop` 回精裁；两种读法都成立时标 `needs-human` 交老师裁一次。
8. 报告「识别提醒」逐条列出差异与裁决，不隐藏。
9. 多行作答的块必须从第一行包到最后一行，不能把最后一行「解得：…」切到块外；块被切到只剩前两行时，先扩 bbox 再转录，不要用两个块拼一个答案。

## 闸门

1. 每页每道题、每个作答区都在块清单里，没有漏块；配图单独成块。
2. 精裁截图回看通过：编号完整、笔画不贴边、分式与上下标完整。
3. 两遍原始差异全部有裁决，裁决后每个块有确定读法，四页一致率均为 100%；没有图上没有而转录多出的内容。
4. 多行作答块包含最后一行与最终表达式；划掉的笔迹不写进 `text`，只写在 `notes`。
5. 三步 XML 都过 xsd，`notes` 里每条问题都有处置结论。

## 本轮教训

块 bbox 整体偏上一行时，两遍会各看半行，原始一致率被压到 10% 至 20%，报告截图也会挂错块。先按标尺重定 bbox、重裁，再谈裁决；不要靠调阈值或合并块掩盖错位。
