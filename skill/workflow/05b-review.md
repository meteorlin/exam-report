# 批次审阅（报告生成之前）

一次覆盖全批学生的审阅页：每个可改位置对应一个编辑框，修改完成后导出 `.reviewpatch`，由 agent 落盘并重出报告。写盘仅发生在 agent 侧。

**位置**：本环节位于 04 归因之后、05 报告生成之前。核对对象为识别文本的准确性；核对完成后方生成每名学生的学情报告。补丁落盘时 `apply_review_patch.py` 自动重判并执行 `rerender.py`，第一版报告在核对完成后产生。

## 单独运行

前置：`03-score/scores.json` 与每生 `score.xml`、`02-scan` 的读数与块图；`04-analysis/<姓名>/analysis.xml` 存在时显示错因，缺失时该列留空。

生成时机：

1. 默认：04 归因之后、05 报告之前生成，教师核对完成后由补丁落盘触发重判与重出报告；
2. 提前核对：03 判分之后即可生成（错因列留空），此时补丁落盘需加 `--no-render`，待 04 归因完成后再渲染报告。
3. 不做校对：**只能由用户提出**。用户明确说「本次不用校对，直接出报告」时，跑 `review_ui.py --skip "原因"`，并把用户原话一起记下（`--skip-consent "<用户原话>"`，写进 `skip.json` 的 `user_consent{text,at}`）。`verify_pack.py` 的审阅闸门接受「有补丁落盘」或「有用户同意跳过的记录」二者之一；跳过但拿不出用户原话的，闸门直接阻断——**agent 不能替用户签字**。

```bash
# 用户明确说不用校对时（把用户原话原样带上）
python skill/scripts/review_ui.py --batch 工作区/批次/<卷面标识> --skip "本批不做教师校对" --skip-consent "不用校对，直接出报告"
```

用户没说过、只是「确认开始分析」，不算同意跳过：那只是同意输入清单，校对该做还得做。

```bash
python skill/scripts/review_ui.py --batch 工作区/批次/<卷面标识>
python skill/scripts/apply_review_patch.py --batch 工作区/批次/<卷面标识> --patch x.reviewpatch --check
python skill/scripts/apply_review_patch.py --batch 工作区/批次/<卷面标识> --patch x.reviewpatch --write
```

产物：`_ui/review/batch-review.html`（截图走相对路径，页面一两百 KB，离不开批次目录）、`_ui/review-history.json`。

## 页面怎么用

每个空一行，只有“学生作答”是虚线框：点一下变成编辑框，按 Esc 或点到别处回到渲染态。作图空改的是那句画面描述。

参考答案、得分、错因都只读。老师只负责把转录改对；分数与归因由 agent 在收到补丁后重新判、重新写。

题号、考点只读。答题卡在每张题卡表格的最上面一行，横跨整行；点开放大（Esc 或点空白关闭）。勾“只看失分”可以只看得分不满的空。

页面是 IDE 式布局：左边图标栏切“目录 / 待提交”，中间功能区，右边作业区；默认打开目录，待提交图标右下角显示当前 diff 数。没有分类下拉，改哪里就是哪里。

## 落盘规则

| 字段 | 写入 | 副作用 |
| --- | --- | --- |
| `text` | `02-scan/<学生>/read-p*.json` 的 `item.text`，同时同步区段转录 `transcribe-section-*.xml` | 同步 `empty`；报告读的是区段转录，两处必须一起改 |
| `note` | 同上，`item.note`（作图空的一句话描述） | 无 |
| `got` | `03-score/<学生>/score.xml` 的 `got` | 只给 agent 用，页面不提供入口；执行 `score.py` 重算、收拢聚类，再重渲染 |

参考答案（`answer`）与错因（`cause`）不在审阅补丁的字段里，验证时会直接拒绝。

`scores.json`、`heatmap.csv`、`topics.csv` 由 `score.py` 现算，不手改。

## agent 的处理顺序

1. 收到 `.reviewpatch` 先 `--check`：报将应用、跳过、冲突各几处，冲突要列出磁盘当前值。
2. `--write`：备份 `02-scan`、`03-score`、`04-analysis`、`05-report`，逐字段写盘；有得分改动就执行 `score.py`、收拢聚类，然后 `rerender.py`。任一步失败整份回滚。
2b. **转录改过的空必须重判**：改完 `text` 后，按新作答对 `paper.xml` 的答案重新判分（改 `score.xml` 的 `got`），重写该空的 `cause`（必须自包含，不写「转录改为…」「原来写…」这类依赖修改过程的句子），再执行 `score.py` + `rerender.py`。脚本会在结束时列出待重判的空。
2c. 补丁落盘、重判完成后执行 `knowledge.py --build --batch <卷面标识>`，刷新本批 `04-analysis/知识点.md` 与学科的跨批次统计；冻结前本批知识点必须与最终分数一致。
3. 成功后追加 `_ui/review-history.json`，里面记着会话号、指纹前后值与每处改动。
4. 用新的 session 重新生成审阅页，路径不变。

## 会被拦住的情况

1. 指纹过期：页面生成后判分或归因变过，拒绝并提示重新生成页面。
2. session 重复：一个页面只能提交一次。
3. 旧值对不上：报冲突，逐条列出磁盘当前值，不静默覆盖。
4. 新的错空没有聚类覆盖：拒绝自动补，整份回滚，交回模型。

## 准出

```bash
python skill/scripts/release.py --batch 工作区/批次/<卷面标识> --check
python skill/scripts/release.py --batch 工作区/批次/<卷面标识> --write [--students 学生甲,学生乙]
```

改动落盘即生效，没有“未解决”状态，准出不再被阻断。`release.py --write` 汇总审阅历史写 `_ui/release/recheck-r<轮次>.json` 与 `.md`，记录每份报告的哈希；轮次变化时把旧版 `05-report` 归档到 `_ui/archive/`。准出后仍需 `freeze_check.py` 重新冻结。

## 当前限制

1. 整份重识别（页序错、换错人）没有页面入口，需要在对话里让 agent 重新执行 02 到 05。
2. 聚类不直接编辑，只按分数自动收拢；要换聚类名得回到 04-analysis。
