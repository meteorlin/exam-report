# 网格读数、区段转录与整页校验

## 单独运行

前置：`01-paper/paper.xml` 与答题卡图；不需要判分或报告产物。可以只跑某个学生、某一页。
命令：`grid_page.py`、`check_reading.py`、`fine_parts.py`、`merge_parts.py`、`make_brief.py`、`pack_verify.py`、`validate_parts.py`。
产出：`work/grid-<学生>-p<页>.png`、`work/grids-<学生>.json`、`coarse-part-*.xml`、`refine-part-*.xml`、`blocks/<区段>/`、`work/sheets/`、`transcribe-section-<区段>.xml`、`verify/page<N>.xml`、`overlay-p<N>.png`。
下游：03 判分读 `transcribe-section-*.xml` 与 `verify`，05 报告读块截图。

## 目标

主链路只看一张已经叠好网格与坐标标签的整页图，一次读出每个空的格子范围，脚本按格子机械裁块；区段 subagent 拿锁死的小图转录并判这块图能不能用；主链路最后整页叠框回看一次，只处理被报出来的问题块。

## 三步分工

| 步 | 谁做 | 输入 | 产出 | 不许做 |
| --- | --- | --- | --- | --- |
| 一 读数 | 主链路 | 一张网格图、`paper.xml` | `grids-<学生>.json`、`refine-part-*.xml`、`blocks/`、`work/sheets/` | 不调测量或裁剪工具反复校准，不回看改框 |
| 二 转录 | subagent，一区段一个 | 任务书、逐空拼图 | `transcribe-section-<区段>.xml` + 每块一条块级判定 | 不改格子、不读答案、不派下一层 |
| 三 校验 | 主链路 | 全部块、转录、整页叠框图 | `verify/page<N>.xml`、定点回改记录 | 不用整页截图替代逐空小图 |

区段划分按 `paper.xml` 的题组：`type="choice"` 的题合成 `choice` 一个区段；每道 `type="blank"` 或 `type="draw"` 的题各一个区段。题号、题数从 `paper.xml` 取，不写死。

## 第一步 网格读数

1. 出一套网格图，一页一套：

```
python skill/scripts/grid_page.py --run runs/<ts> \
  --image data/答题情况/2025/<学生>/<页>.jpg --out work/grid-<学生>-p<页>.png
```

产出 1 张整页图加若干张分块图（默认按 `600,860` 均分成 2×2，1.6 倍放大、30px 重叠）。整页图看题目分布；每张分块图的上缘标 x、左缘标 y，数字都是原图像素坐标，所以读数只靠这套图，不需要自己再切、再放大。

读数前先确认没有自造图：

```
python skill/scripts/check_reading.py --run runs/<ts>
```

`work/` 下只允许 `grid-*.png` 与 `sheets/*.png`；出现 `slice-*`、`zoom-*`、`xaxis-*` 这类自造切片就是读数退化成多轮测量，脚本退出码 2，删掉重来。

2. 一次读数。只看这一套网格图（整页图加全部分块图，一次看完），把每个空写成格子范围 `[c0, r0, c1, r1]`（0 起、闭区间），落到 `work/grids-<学生>.json`：

```json
{"student": "某生", "page": 1, "step": 25,
 "source": "data/答题情况/2025/某生/1.jpg",
 "sections": {"17": [{"blank": "17(1)", "grid": [8, 35, 18, 38], "lines": 1},
                     {"blank": "17(2)", "grid": [8, 38, 12, 41], "lines": 1}]}}
```

3. 给框判据：
   - 上下边界落在两行墨迹之间的空白；行距只有几像素时贴着本行笔画给，不要为了留白把邻行包进来。
   - 同一行有两个空时按印刷题号切开，各给一块，不合并；相邻块可以共用边界，不能重叠。
   - 印刷题号（`（4）`、`①`）留在块内，回看时靠它认块。
   - 整段作答（多行推导、方程式、画图区）从一个空的第一行给到最后一行。
4. 落库并裁块：

```
python skill/scripts/fine_parts.py --run runs/<ts> --spec work/grids-<学生>.json
```

每块写 `snap="false"`：格子就是最终框，`crop.py` 不再按墨迹行带二次吸附，也不做贴边与行数判定，只按格子裁并去白边。脚本报阻断只有三种：格子超出原图、同段两块重叠、算出来的块短边小于 18px。

5. 合并整页、出派发清单、出任务书，直接进第二步：

```
python skill/scripts/merge_parts.py --run runs/<ts> --student <姓名> --page <页>
python skill/scripts/plan_crops.py --run runs/<ts>
python skill/scripts/make_brief.py --run runs/<ts> --student <姓名> --page <页> --section <区段>
```

这一步没有“看拼图改框”的循环：拼图是给区段 subagent 用的，主链路不在读数之后再回头调。

### 读数纪律

1. 一次机会。主链路只读一遍这套网格图，读完就落库裁块；禁止用测量脚本、自造切片、临时叠框、逐块试裁去反复校准坐标。看不准的地方按“宁可贴边不包邻行”给，交给第二步的块级判定。
2. 允许定点回改的只有两种情况：区段 subagent 报 `cut`，或整页叠框发现漏块、重叠、串行。这两种都只改 `grids-<学生>.json` 里对应的那一行，重跑该区段，不重读整页。
3. 误差上限就是格距（默认 25px）。行距小于一格时，边界只能落在格线上，块可能带进邻行的一点点笔画；这类块由区段校验报 `cut`，主链路再定点改那一行格子。不要为了消除这点误差去放大重数。

### 尺寸与数量

单块短边不超过 400 像素、长边不超过 1200 像素；单页块数不超过 60，超限先查是不是把同一道题切碎。

## 第二步 区段转录兼校验

1. 派发：一个区段一个 subagent，扁平并行，不让 subagent 再派下一层。平台并发上限是 8 就分波，不得让一个 agent 串行跑多个区段；启动不了 subagent 时直接报 `parallel unavailable` 并停止。每个 task 的 `subagent`、`start`、`end` 写进 `02-scan/dispatch.json`，派发口径用 `validate_dispatch.py` 查。

2. 任务书里写死本段拼图路径、空号清单、产出路径与判定要求。subagent 只读任务书，不读 SKILL/workflow。

3. subagent 做两件事：
   - 按空号写文本；空答写 `<text empty="true"/>`；不确定写 `flag`，`kind` 只取 `ambiguous` / `cut` / `missing`。
   - 对每个块回一条块级判定：这块图能不能用，切了哪条边，有没有带进邻行。切了带 `flag kind="cut"`，写进 notes。

4. 这是裁图质量的第一道闸：subagent 没报 `cut` 的块，主链路不再逐块复查。

## 第三步 整页全局校验

1. 整页叠框，一次看全部块：

```
python skill/scripts/overlay_boxes.py --run runs/<ts> --student <姓名> --page <页>
```

只回“哪些编号不对”，不逐块分别问。看四件事：框有没有漏、相邻块有没有重叠或串行、同一行的两个空有没有被切成一个、多行作答的最后一行有没有被切掉。

2. 只改被报出来的块：把 `grids-<学生>.json` 对应那行的格子改掉，重跑 `fine_parts.py` 裁这一段，再让该区段只重读这几块。其他块的格子和转录都不动。

3. 裁决与落盘：

```
python skill/scripts/pack_verify.py --run runs/<ts> --student <姓名> --page <页> \
  --decisions work/decisions-<学生>-p<页>.json
```

`decisions` 里每条写 `decision` 与 `reason`：`resolved`（回看小图能定）、`recheck-crop`（切边，已改格子重裁）、`needs-human`（图上两种读法都成立，交老师）。脚本把每块写成 `verify/page<N>.xml`，未决块退出码 2。

4. 空号完整性：

```
python skill/scripts/validate_parts.py --run runs/<ts> --student <姓名> --page <页>
```

跨页大题在本页只有部分小问时，`缺空` 是输入本身决定的，不当作漏裁；把这句话写进 `00-run.log` 与报告。

## 闸门

1. 每页每道题的每个作答区都在块清单里，没有漏块；配图单独成块。
2. 每个块都有格子与裁图，`fine_parts.py` 退出码 0（无超图、无重叠、无细条）。
3. 每块一条转录加一条块级判定；`pack_verify.py` 退出码 0，未决块为零。
4. 整页叠框回看没有漏块、重叠、串行；有问题的块都改过格子并重读过。
5. 三步 XML 都过 xsd，`notes` 里每条问题都有处置结论。

## 抽检与升级

单遍转录查不出自己的误读。对不放心的块，让第二个 subagent 只看该块小图复读一遍，用 `compare_passes.py` 比两份文本；它是抽检手段，不改变三步分工。
