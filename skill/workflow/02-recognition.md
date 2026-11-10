# 三步识别与两遍自校

## 单独运行

前置：`01-paper/paper.xml` 与答题卡图；不需要判分或报告产物。可以只跑某个学生、某一页。
命令：`crop.py refine`、`compare_passes.py`、`validate_xml.py`。
产出：`blocks/`、`transcribe-pass1`、`transcribe-pass2`、`verify`。
下游：03 判分读 pass1 与 verify，05 报告读块截图。

## 目标

对每个学生的每一页，先粗分到题，再精裁到空，再逐块转录两遍，差异逐块裁决，产出块清单、小图与可回溯的转录。

## 并行分工

按“学生 × 区段”扁平并行，不要依赖学生 agent 再派下一层。当前运行环境里 subagent 只有一层委派，学生 agent 再起子 agent 往往不会发生，最后又退化成串行。

主链路按 `paper.xml` 的题组起区段 subagent，不按固定题号：

1. 选择题：`type="choice"` 的所有题，合成一个区段；
2. 主观题：`type="blank"` / `type="draw"` 的每道题各一个区段，题号、题数都从 `paper.xml` 取。

一份卷子有几道主观题就几个区段，题数由 `paper.xml` 决定。

区段裁图优先用固定命令，不要现写测量脚本：

```
python skill/scripts/section_crop.py --run runs/<ts> \
  --image <本页原图> --paper runs/<ts>/01-paper/paper.xml \
  --student <姓名> --page <页> --section <choice|17|18|19|20> \
  --coarse 02-scan/<姓名>/coarse-part-<区段>.xml
```

它输出 `coarse-part-<区段>.xml`、`refine-part-<区段>.xml`、`blocks/<区段>/`；块只写 `grid`，区段 parent 固定为 `p<页>-<区段>-work`。

`section_crop.py` 的主观题模式必须加 `--allow-band`，产出的只是候选带，不能直接进转录；候选带要跟 `overlay-candidates` 一起交给主模型整页确认，确认拆成逐空后才允许裁块。没有整页确认的主观题线带结果一律作废。

每个区段 subagent 只读本区段的粗分范围和原图，只裁自己那一段，同时写两份：

- `coarse-part-<学生>-<区段>.xml`：本区段的 100px work 框，id 用 `p<页>-<区段>-work`
- `refine-part-<学生>-<区段>.xml`：本区段的块，`parent` 指向上面这个 id

主链路用固定命令合并，不要每个区段各写一套：

```
python skill/scripts/merge_parts.py --run runs/<ts> --student <姓名> --page 1
```

它把各区段的 coarse-part / refine-part 合并成 `coarse-p1.xml` / `refine-p1.xml`，按 id 去重，再生成整页叠框图。区段 agent 不写整页 coarse，避免多个 agent 抢同一个文件；合并后 `parent` 不能悬空。

派发前先跑：

```
python skill/scripts/plan_crops.py --run runs/<ts>
```

`02-scan/crop-plan.json` 会从每页 coarse 的 `topic` 自动生成“学生 × 页 × 区段”任务，带好 `source`、`coarse_ids` 和该区段的 `blanks`。主链路只按清单派 subagent，不需要人工指定哪道题在哪一页。跨页大题会自然出现在两页的 coarse 里，按题号各生成一个任务；subagent 只裁本页实际存在的空。

若平台确实支持二层委派，也可以让学生 agent 再派；但 skill 的默认编排必须是扁平的，保证不支持嵌套时仍然并行。

并行是硬约束：一个 task 一个 subagent，不允许一个 agent 串行跑多个区段。active child 上限不足时分波，不能退回串行；无法启动 subagent 时直接报 `parallel unavailable` 并停止。每个 task 的 `subagent`、`start`、`end` 写进 `02-scan/dispatch.json`，没有 dispatch 记录不准合并、不准 verify。

区段 subagent 不要“用 skill 自己读一遍文档”。主链路先为每个区段生成一页任务书：

```
python skill/scripts/make_brief.py --run runs/<ts> --student <姓名> \
  --page <页> --section <choice|17|18|19|20> --image <原图> --coarse <区段 coarse>
```

brief 里已写死本区段的输入、命令、产出和闸门；subagent 只读 brief，不读 SKILL/workflow。这样每个区段不会重复花时间读整套文档。

并发上限按平台处理：如果 active child 上限是 8，就按 8 个区段一波排队，跑完一批再起下一批；不要因为一次起不完就退回串行。

## 每页自动版面与一次确认

先检测这一页的印刷线，作为候选大区的辅助：

```
python skill/scripts/detect_layout.py --image <page.jpg> --out runs/<ts>/work/layout-p<页>.json
```

输出横线/竖线的 y/x 与覆盖率，只用来辅助划“大区”：选择题一个区，每道主观题一个区；题号、题数从 `paper.xml` 取。不要把横线逐个拆成十条候选带。

每页把所有大区框和编号一次画到 `overlay-candidates-p<页>.png`，主模型只做一次整页确认：大区边界是否对、有没有漏题。确认结果写 `02-scan/<姓名>/page-confirm-p<页>.json`，之后按大区派 subagent 裁子空和转录。

每页只确认一次，不逐空确认。

## 第一步 粗分区

1. 按 `../prompts/02-coarse.md` 看整页，按题给 `work` 框；试卷页另给 `stem`、`answer`、`figure`。
2. 写 `02-scan/<姓名>/coarse-p1.xml`，用 `grid="c0 r0 c1 r1"`、`grid_step="100"` 写格子范围，不写像素 bbox。
3. 只求不漏题、不漏作答区、不错位，不要求精确到空。

## 第二步 精裁

0. 没有 `coarse-p1.xml`、`coarse-p2.xml` 不得写 refine。refine 每条 `parent` 必须指向粗分块 id，不能直接写 `p1`/`p2`。粗分只给 100px 格子范围，精裁在粗分范围内用 25px 格子逐级数，禁止用一个整页全局线性变换套所有块。
1. 按 `../prompts/03-refine.md` 把每个粗框收紧到一处作答、一行答案或一张配图。
2. 在粗分格内继续数 25px 格子，收到作答行；多行分式按最上沿到最下沿给行范围。一个空只能一块，禁止按文本 chunk、段落或单格切成一格高的细条；短边小于 18px 的块 `crop.py` 直接拒绝。
3. 写 `refine-p1.xml`，每条带 `parent`、`crop`、`blank`、`grid`、`grid_step`；`grid` 是 0 起的列/行闭区间，如 `grid="7 55 31 56" grid_step="25"`，不写像素 `bbox`。已做整页配准的页才写 `quad/angle`。一行答案写 `lines="1"`，多行作答按实际行数写 `lines`；`crop.py` 检出块内行数超出声明就判带进邻行，并检查墨迹是否贴住裁框四边，贴边判切边/邻行。配图单独一条，`type="figure"`；确实满幅才写 `bleed="true"`。
4. 原图裁、裁完再摆正；不在旋转后的画布上量坐标。
5. 生成小图并回看：

```
python skill/scripts/crop.py refine --run runs/<ts> --xml 02-scan/<姓名>/refine-p1.xml --check
python skill/scripts/crop.py sheet --dir runs/<ts>/02-scan/<姓名>/blocks --out runs/<ts>/work/sheet-p1.png
```

6. 回看拼图：编号在不在、笔画贴不贴边、多行分式有没有切掉上半截、文字基线是否水平。基线倾斜超过 0.5° 或左右端高度差超过块高 2% 的块判 `skewed`，回配准做四点透视拉正后重裁，不能直接送转录。

### 整页一次检查

每个学生每页裁完后，跑：

```
python skill/scripts/overlay_boxes.py --run runs/<ts> --student <姓名> --page 1
```

生成 `02-scan/<姓名>/overlay-p1.png`，把所有空框和编号画在同一张页图上。把这一张图一次性交给主模型检查全部框，不要拆成逐框分别问；主模型只回“哪些编号不对”，学生 agent 把对应框打回该区段 subagent 重裁。一次全图检查能避免逐框检查时漏掉相邻框或意外豁免。

### 尺寸与数量

1. 单块短边不超过 400 像素，长边不超过 1200 像素；超限回本步拆块，不降分辨率。
2. 单页块数不超过 60；超限先查是否把同一道题切碎。

### 谁来数格子

几何由主链路或确定性脚本定，subagent 只转录已经锁定的 crop。不要给 subagent 一句“按 skill 找框”就让它交最终裁图：它看不到主链路的标尺、已知偏移和上一轮失败位置，L0 到 L3 会退化成猜格子。

格子一律本轮现数。可以复用程序、提示词、schema 与题库，不能复用某份卷子或某张答题卡的历史裁图、历史格子、历史脚本常量。旧 run 与本轮之外的材料级产物只作废件，不进入新 run；本轮临时脚本与图只放 `runs/<ts>/work/`，项目根不得建 `_tmp`/`tmp`/`work`。

每页、每块独立数格子。禁止用一个整页全局缩放套所有块；禁止把一套格子常量复制到另一份卷子或另一张答题卡。每块裁完必须 1:1 叠框回看，确认框内只有本空、最后一行与上下标完整、文字基线水平。

1. 主链路先按 `crop-protocol.md` 数出题目区、作答线的格子范围，跑 `crop.py` 出块。
2. 主链路逐块叠框回看，确认题号、作答线、最后一行、上下标都在框内；通过后把 crop 锁死。
3. subagent 只读锁死的块图做 pass1/pass2 转录；发现切边只报 `cut`，不自己改格子。
4. 任何格子改动回到主链路重跑 `crop.py`，并重做该块的两遍转录。

### 逐空取证（答题卡）

单块裁剪按 [crop-protocol.md](crop-protocol.md) 的四级细化执行：L0 整页 100px 网格、L1 题目区 50px 网格、L2 作答行 25px 网格、L3 裁剪回看与扩边。空答区域不按墨迹筛掉；没有作答线的空单独记「无线」。卷面图表已在 01 按卷面图表四级裁好，02 不重复裁整页。

1. 一个块含多个空时，在 refine 的 item 下加 `part`，这是逐空截图用的相对范围：
   `<part blank="某空 id" top="0.45" bottom="1" left="0" right="1"/>`，`top/bottom/left/right` 都是块内 0 到 1 的比例。
2. 生成逐空小图：

```
python skill/scripts/crop.py parts --run runs/<ts> --xml 02-scan/<姓名>/refine-p1.xml
```

产出 `02-scan/<姓名>/parts/*.png` 与 `parts.json`（空号到小图的映射）。报告优先用逐空小图；没有 part 的空先补 part 重裁，确实没有作答线才用文字占位，不拿整块截图顶替。
3. 页面里的图与表不靠整页截图。试卷结构阶段就把每题、每空的配图按 L0 到 L3 单独裁到 `01-paper/figures/`，在 `paper.xml` 的 `question@figure` 或 `blank@figure` 引用，多图用分号分隔；L3 未通过的图不进入报告。

## 第三步 区段初读 + 子空复读

不做“55 个空各读两遍”。先读整段，再读子空，按空号比。

1. **区段初读**：每个区段先看一张区段图，按 `paper.xml` 的空 id 输出带空号的初读，写 `transcribe-section-<区段>.xml`。不是自由文本，必须是 `blank=空 id` 的条目；区段初读是 pass=1。
2. **子空精裁**：在区段内按格子裁出每个子空，块只含本空，过贴边/行数/细条闸门。
3. **子空拼图复读**：把子空按 6–10 个一张拼图：

```
python skill/scripts/sheet_crops.py --run runs/<ts> --student <姓名> --page 1 --per-sheet 8
```

模型只看 `sheets/page1-*.png`，按编号写 `transcribe-pass2/page1.xml`，pass=2。不要 55 张小图逐个调用。
4. **同空号比对**：

```
python skill/scripts/compare_passes.py --run runs/<ts> --student <姓名> --page 1 \
  --pass1 02-scan/<姓名>/transcribe-section-<区段>.xml \
  --pass2 02-scan/<姓名>/transcribe-pass2/page1.xml \
  --out 02-scan/<姓名>/verify/page1.xml --write
```

5. 比对按 `blank` 对齐，不是按文本整段比。区段初读缺该空、子空图缺该空、文本不一致，都算差异。
6. 一致：该空通过。不一致：只把该空标 `recheck-crop`，回精裁重裁，再复读；不重跑整段。最多两轮，仍不一致标 `needs-human`。
7. 区段初读只作第一遍与对齐先验，最终以子空图复读为准；区段图含邻空，不能拿整段文本直接当最终答案。
8. 报告「识别提醒」逐条列差异、两遍文本与裁决，不隐藏。
9. 多行作答必须从第一行包到最后一行；最后一行「解得：…」被切到块外时，先扩格子再转录。

## 闸门

1. 每页每道题、每个作答区都在块清单里，没有漏块；配图单独成块。
2. 精裁截图回看通过：编号完整、笔画不贴边、分式与上下标完整。
3. 两遍原始差异全部有裁决，裁决后每个块有确定读法，四页一致率均为 100%；没有图上没有而转录多出的内容。
4. 多行作答块包含最后一行与最终表达式；划掉的笔迹不写进 `text`，只写在 `notes`。
5. 三步 XML 都过 xsd，`notes` 里每条问题都有处置结论。

## 本轮教训

块格子整体偏上一行时，两遍会各看半行，原始一致率被压到 10% 至 20%，报告截图也会挂错块。先按标尺重数格子、重裁，再谈裁决；不要靠调阈值或合并块掩盖错位。
