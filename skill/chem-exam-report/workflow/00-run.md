# 建立运行目录与登记输入

## 单独运行

前置：用户给出试卷、答案、答题卡的实际路径；不要求固定的项目根目录结构。

没有指定路径时，默认数据目录是 skill 安装根目录下的 `data/`。典型安装是 `./skill/chem-exam-report`，所以默认是 `./skill/data/`，不是外层项目根（可用 `CHEM_DATA_DIR` 覆盖）。`ingest.py` 会在这个默认目录里找唯一候选：`data/高考真题/` 的 DOCX/PDF，或 `data/高考题/<年份>/` 的图片；答题卡找 `data/答题情况/<年份>/`。只有一个候选才自动用，多个候选仍要求显式传路径。
命令：

```
python skill/chem-exam-report/scripts/ingest.py --run runs/<时间戳>-<卷面标识> \
  --paper-source <试卷图片/PDF/DOCX> \
  --answers-source <答案PDF> \
  --scan-source <答题卡目录>
```

产出：运行目录、`00-env.json`、`01-paper/inputs.json`、`01-paper/pages/` 或答案页图。
下游：01 到 05 都在这个目录里工作；换输入就新建一个运行目录，不复用旧的。

## 目标

新建带时间戳的运行目录，登记用户给的试卷、答案与学生答题卡，记录输入类型、页数、原始像素与哈希。

## 做什么

1. 确认用户给出的试卷源、答案源、答题卡目录可读；没给路径时，按默认数据目录发现唯一候选。
2. 同一份试卷只选一种源，按优先级：DOCX/DOC > 可解析 PDF > 扫描 PDF/图片。其他格式不混入、不重复登记。
3. DOCX 直接读文字、表格、内嵌图片；PDF 先读文字层，页图只服务图表；只有文字层缺失的扫描件或图片才走 OCR。
4. 新建运行目录并登记：

```
python skill/chem-exam-report/scripts/ingest.py --run runs/<ts> \
  --paper-source <源> --answers-source <答案> --scan-source <答题卡目录>
```

5. 需要单独解析文字/内嵌图时：

```
python skill/chem-exam-report/scripts/extract_paper.py --source <试卷源> --out runs/<ts>/01-paper
```

6. 打开 `01-paper/inputs.json`，核对页数、学生数、每张图的宽高与哈希；答案 PDF 页数记在 `conversions`。

## 产出

1. `00-run.log`：阶段起止、输入统计、脚本日志。
2. `00-env.json`：Python/Pillow 版本、可用工具、输入清单。
3. `01-paper/inputs.json`：试卷、答案、每个学生的输入与原始像素。
4. `01-paper/answers/`：答案页图。

## 闸门

1. 页数、学生数与用户给的输入一致；答案页数记在 `conversions`。
2. 所有临时文件、转换页、网格、叠框图只允许在 `runs/<ts>/work/` 下；项目根不得出现 `_tmp`、`tmp`、`work` 等跨轮目录。
3. 输入只读用户指定路径；不读、不列、不写 `Agent不允许读取`。
4. 原始像素留档，后续 bbox 一律用这个坐标系。
5. 答题卡目录里除图片外的文件不进入 `inputs.json`。
