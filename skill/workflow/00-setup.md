# 首次加载：部署版面引擎

## 单独运行

前置：Python 3.11–3.14（实测 3.12.2），能联网或手头有本地 MinerU 环境。
命令：`layout_setup.py`，检查用 `--check`。
产出：项目根下 `.exam-layout/mineru/` 的 venv、Layout 权重、OCR 权重与 `config.json`，skill 目录保持轻量。
下游：01 试卷结构化与 02 答题卡识别都用这个引擎做初步定位与裁剪；不需要再装 torch 或 GPU 驱动。

## 部署目录

默认固定目录是项目根下的 `.exam-layout/mineru/`，不放在 skill 里，也不随运行目录变化：

```text
<项目根>/.exam-layout/mineru/
  venv/                                   # 只装版面检测需要的依赖
  models/MinerU-4_models_onnx/Layout/PP-DocLayoutV2/inference.onnx
  config.json                             # 部署记录：版本、路径、时间、包源、安装模式
```

需要换位置时设 `EXAM_LAYOUT_HOME`；只换模型时设 `EXAM_LAYOUT_MODEL`。
`.exam-layout/` 是本机资产，不进版本库；换项目或换机器后重新部署一次即可。
多个项目想共用一份引擎时，把 `EXAM_LAYOUT_HOME` 指到一个公共可写目录。

## 首次部署

```bash
python skill/scripts/layout_setup.py      # 版面引擎
python skill/scripts/ocr_setup.py --install   # OCR，02 必需
```

默认行为（v2）按顺序做四件事：

1. 探测包源。对候选镜像各取一小段实测带宽，最快的排前面；某个源失败自动换下一个。
   内置候选为华为云、阿里云、清华、PyPI 官方，可用 `--index` 指定、可重复。
2. 只装版面检测真正用到的依赖：`mineru` 本体加 numpy/Pillow/lxml/onnxruntime/docvortex
   这一串，用 `--no-deps` 跳过依赖求解，再补 pydantic、filelock 等几个小包。
   完整 `mineru` 的依赖树含 gradio、llama-cpp、需现场构建的 jieba 源码包，
   会触发 pip 版本回溯，而版面检测一个都用不到。
3. 关闭 pip 的版本自检（`PIP_DISABLE_PIP_VERSION_CHECK=1`）。pip 默认在每条命令结束时
   访问 pypi.org 查新版本，该域名不通时每次调用会空等数分钟，表现为「装完了但进程不退」。
4. 下 Layout 权重（约 204MB），在 modelscope 与 hf-mirror 之间按实测带宽选源，支持断点续传。

脚本没有“装完整 mineru”的开关：版面检测只做区域定位，不执行 OCR、表格结构与公式 LaTeX，
完整依赖树除了拖慢部署没有用处。真要用这些能力时按文末排错第 2 条手工安装。

已有本地 MinerU 工作目录时离线部署（复制 venv 与权重，不联网）：

```bash
python skill/scripts/layout_setup.py --seed work1
```

`--seed` 会找种子目录下的 `.venv-mineru/` 与
`mineru_home/models/MinerU-4_models_onnx/Layout/PP-DocLayoutV2/`。
venv 只能在同机、同基础 Python 上复制；换机时只带权重，venv 重新建。
手头有 `mineru-4.2.0-py3-none-any.whl` 时加 `--wheel <whl>`，可省一次索引查询。

## 必须：OCR

OCR 是 02 的必需步骤，不装无法执行答题卡识别；它给题号/小问号锚点、子空候选与候选文本，模型只读文本。MinerU 4.2 自带 PP-OCRv6 ONNX 的 det/rec，纯 CPU，实测 16 线程单页 1.3 到 1.7 秒，权重合计约 23MB。

只补 OCR 运行时要用的五个小包，不装完整 `mineru`：

```bash
PIP_DISABLE_PIP_VERSION_CHECK=1 .exam-layout/mineru/venv/Scripts/python.exe -m pip install \
  --no-deps -i https://repo.huaweicloud.com/repository/pypi/simple \
  shapely pyclipper onnx protobuf ml_dtypes
```

两份 ONNX 与两个 yml 放到 `models/MinerU-4_models_onnx/OCR/paddleocr/`：

```text
ch_PP-OCRv6_tiny_det_infer.onnx     约 1.8MB
ch_PP-OCRv6_small_rec_infer.onnx   约 21.2MB
ch_PP-OCRv6_tiny_det_inference.yml
ch_PP-OCRv6_small_rec_inference.yml
```

ModelScope API 直链格式（本机可用；PowerShell 的 `Invoke-WebRequest` 会 TLS 失败，用 Python `urllib`）：

```text
https://www.modelscope.cn/api/v1/models/OpenDataLab/MinerU-4_models_onnx/repo?Revision=master&FilePath=OCR/paddleocr/<文件名>
```

hf-mirror 备选：

```text
https://hf-mirror.com/opendatalab/MinerU-4_models_onnx/resolve/main/OCR/paddleocr/<文件名>
```

运行前把 `MINERU_HOME` 指到可写目录，否则 rec 摘要缓存写到 `~/.mineru`，沙箱下会 `PermissionError`：

```bash
export MINERU_HOME=<项目根>/.exam-layout/mineru/.mineru
```

OCR 不可用时 02 直接失败，先按本节安装，不得退回纯清单；不得为了 OCR 去 `pip install mineru[full]`，完整依赖树会拉 gradio、llama-cpp 与 jieba 源码包，网络不佳时将持续空转较长时间。

## 只检查、不部署

```bash
python skill/scripts/layout_setup.py --check
```

就绪退出码 0，未就绪退出码 3，输出里 `ready` 与 `reasons` 说明缺什么。
`--quick` 只查文件不导入 mineru，用于频繁自检。

## 做什么

1. 建 venv 并安装版面检测依赖；不装 `mineru[torch]`。
2. 默认只拉 `Layout/**` 的 PP-DocLayoutV2 权重，不拉 OCR、表格、公式三套；需要 OCR 时按「可选：OCR 辅助」单独补，不走默认部署。
3. 强制 CPU：`MINERU_MODEL_ONNX_DEVICE=cpu`，清空 `CUDA_VISIBLE_DEVICES`。
4. 自检一次模型构造，把 Python、onnxruntime 版本、session provider 写进 `config.json`。

venv 里的包缺了先补装，不整目录重建；只有解释器本身坏了才重建，避免一次误判把可用环境删掉。

## 闸门

1. `layout_setup.py --check` 退出码 0，`runtime.providers` 里只有 `CPUExecutionProvider` 参与推理。
2. `ocr_setup.py --check` 退出码 0；OCR 是 02 的必需步骤。
3. 模型文件完整（Layout 约 204MB，OCR 约 23MB；`status` 会拦明显偏小的半包）。
4. 部署目录可写，`config.json` 已生成（v2 起记录 `install_mode` 与实际选用的 `index`）。

## 排错

1. pip 长时间无进度、或装完不退出：先确认 `PIP_DISABLE_PIP_VERSION_CHECK=1` 生效，
   再考虑设 `EXAM_PIP_INDEX` 换镜像。脚本已默认设这个变量。
2. `ocr_setup.py --check` 退出码 3：按「必须：OCR」补五个小包与两份 ONNX；不得装完整 `mineru`，完整依赖树含 gradio、llama-cpp 与需要现场构建的 jieba，网络不佳时将持续空转较长时间。
3. 模型下载被拦：`--seed` 指向已有的 `mineru_home`，或手动把
   `Layout/PP-DocLayoutV2/{inference.onnx,inference.yml}` 放到部署目录
   （`hf-mirror.com/<repo>/resolve/main/Layout/...` 与 modelscope 直链都可用）。
4. Windows 上 onnxruntime 带 DirectML provider：正常，推理时显式用 CPU EP，
   日志里 `session providers` 以 `CPUExecutionProvider` 为准。
5. 复制来的 venv 报 `No module named 'mineru'`：venv 与基础 Python 路径不匹配，
   改用联网部署重新建。
