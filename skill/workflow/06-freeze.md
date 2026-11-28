# 冻结与机器自检

## 单独运行

前置：批次目录里已经有要交付的产物（至少 paper、scores、report.xml、report.html）；不需要重新执行识别或判分。
命令：`freeze_check.py --batch 工作区/批次/<卷面标识> --window 60 --interval 5`，再 `verify_pack.py --batch 工作区/批次/<卷面标识>`。
产出：`06-review/freeze.json`、`packet.json`、`packet.md`。
下游：07 强校验；冻结后任何产物改动都会让结论作废。

## 目标

在交付前把产物定稿，证明观察窗口内文件没有被改动，并用机器检查把能自动判的判据执行完毕。

## 做什么

1. 确认所有阶段已结束，`00-run.log` 不再写。
2. 冻结：

```
python skill/scripts/freeze_check.py --batch 工作区/批次/<卷面标识> --window 60 --interval 5
```

窗口 60 秒、每 5 秒采样一次修改时间与 SHA256；任何一次变化重新计时。`00-run.log`、`00-watchdog.md` 与 `06-review/` 不计入冻结清单：前者是运行日志，后两者是审计记录，允许定稿后重写，不得反过来把冻结打破。

3. 机器自检：

```
python skill/scripts/verify_pack.py --batch 工作区/批次/<卷面标识>
```

产出 `06-review/packet.json` 与 `packet.md`。

## 自检覆盖

1. 产物存在：paper、scores、report.xml、report.html、freeze.json。
2. 本轮全部 XML 通过 xsd，单轮 schema 版本不混用。
3. 分数与采分点合计、空答零分、未知空为零。
4. 报告不引用外部文件、图片 base64 内嵌、含三部分、首页写明样本与口径。
5. 每个错题都有截图，错题归因非空；题干图与表格已按 L0 到 L3 裁，`figures.json` 覆盖所有被引用图，哈希、bbox、L3 状态与调整次数可审计。
6. 每个学生有块、区段转录、整页 `overlay` 与 `verify`；`verify` 里没有未决块。
7. 运行产物不含受限路径，`AGENT.md` 未被改动。
8. 脚本阶段耗时、峰值内存。
9. 冻结通过，且逐文件重算哈希与 `freeze.json` 清单一致。

## 闸门

1. `verify_pack.py` 退出码 0，阻断项为零。
2. 冻结清单的每个文件哈希与当前文件一致；只信 verdict 不看哈希会漏掉冻结后的改动。
3. 自检包里的文件清单与交付物一致。

## 失败处理

1. 冻结反复失败：确认没有进程在写批次目录，watchdog 日志不得写进批次目录。
2. 哈希复核失败：说明冻结后又改了产物，重新冻结，之前的校验结论作废。
3. 自检失败：按报错的具体文件与空号改，不手改 `scores.json` 或 `packet.json`。
