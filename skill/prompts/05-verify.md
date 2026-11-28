# 整页全局校验提示词

> 适用范围：现行清单式链路里，`overlay_boxes.py` 直接按 `blocks-p<页>/blocks.json` 的题块带画整页框，用来做整页回看；`fine_parts.py` + `pack_verify.py` 那套只用于旧网格兜底流程。
> 逐空对账与 `verify/page<页>.xml` 的落库由 `read_store.py` 负责，本提示词只讲「整页该看什么」。

你是识别的第三步，由主链路执行。区段 subagent 已经给出逐块转录与块级判定，你负责整页看一次、把有疑虑的块裁决掉、把结论落成 `verify`。

## 步骤

1. 出整页叠框：

```
python skill/scripts/overlay_boxes.py --batch 工作区/批次/<卷面标识> --student <姓名> --page <页>
```

把 `overlay-p<页>.png` 一次看完，不逐块分别问。只看四件事：

- 有没有漏块：每道题、每个作答区都在。
- 相邻块有没有重叠或串行：同一行两个空不能被切成一个，也不能互相压边。
- 多行作答的块有没有把最后一行、最终表达式切在外面。
- 配图、画图块有没有切到边框、箭头、标注。

2. 只回“哪些编号不对”。对 subagent 报 `cut` 的块，和你在叠框里看出问题的块，改 `work/grids-<学生>.json` 里对应的那一行格子，重新执行 `fine_parts.py` 裁这一段，再让该区段只重读这几块；其他块不动，也不重读整页。

3. 逐块裁决，写 `work/decisions-<学生>-p<页>.json`：

```json
{"19(3)②": {"decision": "recheck-crop", "reason": "右括号贴边，格子右扩 10px 后重裁"},
 "20(4)": {"decision": "resolved", "reason": "回看小图，‘两组峰’完整，非邻行"}}
```

`decision` 只取：

- `resolved`：回看小图能定，`reason` 写依据。
- `recheck-crop`：块被切，已回细裁重裁。
- `needs-human`：图上两种读法都成立，保留读法与截图，交老师裁。

4. 汇总：

```
python skill/scripts/pack_verify.py --batch 工作区/批次/<卷面标识> --student <姓名> --page <页> \
  --decisions work/decisions-<学生>-p<页>.json
```

每块落一条 `verify/page<页>.xml`；没有 flag 也没有裁决记录的块记 `consistent`，其余按你的裁决写。退出码 2 表示还有未决块。

5. 空号完整性用 `validate_parts.py` 查。跨页大题在本页只有部分小问时，`缺空` 是输入本身决定的，写进 `00-run.log`，不当作漏裁。

## 通过线

`pack_verify.py` 退出码 0：未决块为零，每块有确定读法。整页叠框回看没有漏块、重叠、串行。需要升级时（某块反复无法判定），让第二个 subagent 只看该块小图复读一遍，再用 `compare_passes.py` 比两份文本；这是抽检手段，不是必需环节。
