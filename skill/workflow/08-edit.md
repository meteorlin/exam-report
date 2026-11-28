# 题库编辑（受控会话）

给老师一个单文件页面，并把老师导出的 `.bankpatch` 安全落到题库。写盘只发生在 agent 侧，且必定过 `validate_xml.py` 与 `bank_check.py`。

## 单独运行

前置：题库目录下有 `<年份>/paper.xml` 与 `<年份>/figures.json`。

出只读浏览页：

```bash
python skill/scripts/bank_ui.py --bank runs/<ts>/bank
python skill/scripts/bank_ui.py --bank runs/<ts>/bank --filter "topic=T03,year=2025"
```

出编辑页：

```bash
python skill/scripts/bank_ui.py --bank runs/<ts>/bank --mode edit
python skill/scripts/bank_ui.py --bank runs/<ts>/bank --mode edit --filter "year=2025"
```

产物固定为 `runs/<ts>/_ui/bank-view.html` 与 `bank-editor.html`；题库不在 `runs/` 下时落在 `<题库>/.bank-ui/`。两个页面都自包含、断网可看，页头有生成时间、指纹、题数与空数。

落补丁：

```bash
python skill/scripts/apply_bank_patch.py --bank <题库> --patch <文件> --check
python skill/scripts/apply_bank_patch.py --bank <题库> --patch <文件> --write
```

`--check` 仅输出结论、不写盘；`--write` 先备份受影响文件，再写盘、执行两个闸门，任一不过就整份回滚并列出原因。

## 编辑页怎么用

1. 字段默认显示渲染结果，外面一圈虚线；点一下变编辑框，框顶提示“按 Esc 返回预览”，Esc 或点别处回到渲染态。
2. 页面按报告阅读顺序排：题干 → 图 → 选项 → 小问 → 空。编辑态是左右两栏，左栏题干、图、选项，右栏每个小问连同它下面的空、答案、考点、解析。
3. 布局是 IDE 式：左边图标栏切“目录 / 待提交”，中间功能区，右边作业区；默认打开目录，待提交图标右下角显示当前 diff 数。
4. 题干、四个选项、每个小问、每个空的答案与解析都能改；功能区“待提交”实时累计条数。
4. 考点显示“编号 + 名称”（名称来自 `考点枚举表.csv`），老师不用记编号。
5. 空上挂了答案图时直接显示图片，图注可改。答案图大多不在 `figures.json` 里，apply 会自动补一条登记。
6. 图注下方有“换图”：选一张本地图片，页面算 SHA-256 当文件名，写进补丁的 `media`。旧图哈希对不上会被 apply 拒绝，不会覆盖错图。
7. 每条可单条撤销；关掉页面再打开，草稿还在（localStorage，按 session 区分）。换图的草稿不保留，避免只留引用没留图。
8. 点“导出 .bankpatch”，页面锁定、草稿清空，并提示把文件交给 agent。
9. agent 落盘后用**新的 session** 重出编辑页，路径不变，老师重新打开就是最新内容。

媒体多、文件大时，agent 可以先用 `pack_bank_patch.py --patch x.json --out x.bankpatch` 压成 zip；`apply_bank_patch.py` 按文件头自动识别，两种载体等价。

锁定只是体验层：同一个 session 的第二份补丁会被 apply 拒绝，所以老师手动清 localStorage 也进不了盘。

## 收到没有说明文字的 .bankpatch

1. 读 `kind`，等于 `bank-patch` 就按本文走，不得反问“这是什么文件”。
2. 先 `--check`，把将应用、跳过、冲突三类条数报给老师。
3. 有冲突逐条列出：哪年哪题哪个字段、磁盘当前值、补丁想改成什么。等待教师决定，不得自动选择任一方。
4. 没有冲突再 `--write`。
5. 成功后重新出编辑页，路径不变，请老师重新打开。

## 状态与输出格式

`_ui/state.json` 记当前相位与 session，换会话时先读它再决定下一步：

| 相位 | 含义 | 下一步 |
| --- | --- | --- |
| `browse` | 已生成浏览页 | 需要修改时生成编辑页 |
| `edit` | 编辑页已生成，等待教师修改 | 等待 `.bankpatch`，或重新生成页面 |
| `applied` | 补丁已落盘 | 重新生成编辑页，或结束 |

该流程的回复固定为四段：现状一句、数字摘要一行（待提交 / 已应用 / 冲突）、菜单、附件或路径。菜单中始终保留「结束」与「重新生成页面」两个出口；教师提出菜单之外的指令时，先处理该指令，再返回同一相位，不得因此退出。

## 退出码

0 通过；2 结构不合法、指纹过期、session 重复、有冲突、闸门不过。

## 会拦住你的情况

1. 指纹过期：页面生成之后题库被改过。让 agent 重新生成页面，不得绕过检查。
2. session 重复：一个页面只能提交一次，再改要新页面。
3. 字段越界：`bank-patch` 只允许 `stem`、`option`、`sub`、`answer`、`rule`、`caption`、`figure`。改判分、改转录走报告审阅，不走这里。
4. 题库落在 `runs/<ts>/bank` 时，编辑会让该批次的 `freeze.json` 清单失效，`verify_pack.py` 会报“改动 bank/…”。这不是 bug，交付前需要重新冻结。

## 当前限制

1. 换图只支持替换已有图的字节，不能新增一张图或改图与题目的绑定关系。
2. 换图依赖 `crypto.subtle`；浏览器不支持时页面会提示，需要换 Chrome 或 Edge。
