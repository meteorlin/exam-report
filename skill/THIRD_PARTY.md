> 本文件随 skill 目录一起分发，内容与仓库根目录同名文件一致；如有差异以仓库根目录版本为准。

# 第三方组件

本文件列出 exam-report 运行时会用到的第三方软件、版本与许可。版本以本机
`.chem-layout/mineru/venv` 在 2026-11-28 的实际安装为准；重新部署后版本可能变化，
以包内 `dist-info/METADATA` 为准。

## 运行时 Python 依赖

| 组件 | 版本 | 许可 | 用途 | 是否随本仓库分发 |
| --- | --- | --- | --- | --- |
| mineru | 4.2.0 | Apache-2.0 + MinerU 附加条款 | 版面检测模型加载 | 否，部署时安装 |
| onnxruntime | 1.31.1 | MIT | 模型推理（CPU） | 否 |
| onnx | 1.23.2 | Apache-2.0 | OCR 模型 | 否 |
| numpy | 2.5.4 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 | 数值计算 | 否 |
| lxml | 6.1.3 | BSD-3-Clause | XML 读写与 XSD 校验 | 否 |
| Pillow | 13.0.0 | MIT-CMU | 图像裁切、拼图、报告内嵌 | 否 |
| protobuf | 7.36.2 | BSD-3-Clause | onnx 运行时依赖 | 否 |
| shapely | 2.2.0 | BSD-3-Clause | OCR 后处理 | 否 |
| pyclipper | 1.4.0 | MIT | OCR 后处理 | 否 |
| python-docx | 1.2.0 | MIT | DOCX 文本与内嵌图抽取 | 否 |
| pydantic / pydantic_core | 2.14.3 / 2.50.4 | MIT | mineru 依赖 | 否 |
| PyYAML | 6.0.3 | MIT | mineru 配置 | 否 |
| docvortex | 0.6.21 | MIT AND Apache-2.0 AND BSD-3-Clause | mineru 依赖 | 否 |
| ml_dtypes | 0.6.0 | Apache-2.0 | onnx 依赖 | 否 |
| loguru | 0.7.3 | MIT（以包内许可为准） | 日志 | 否 |
| tqdm | 4.70.1 | MPL-2.0 AND MIT | 进度条 | 否 |
| typing_extensions | 4.16.0 | PSF-2.0 | 类型标注 | 否 |
| packaging | 26.3 | Apache-2.0 OR BSD-2-Clause | 版本比较 | 否 |
| filelock | 4.2.10 | MIT | 模型缓存 | 否 |
| annotated-types / typing-inspection | 0.8.0 / 0.4.5 | MIT | pydantic 依赖 | 否 |
| colorama | 0.4.6 | BSD-3-Clause（以包内许可为准） | 终端颜色 | 否 |
| win32_setctime | 1.2.1 | MIT | Windows 时间戳 | 否 |

部署脚本只装上述最小集合，不装完整 `mineru`，因此不会引入 gradio、llama-cpp 等更大的依赖树。

## 模型权重

| 权重 | 来源 | 用途 |
| --- | --- | --- |
| PP-DocLayoutV2 `inference.onnx`（约 204MB） | OpenDataLab/MinerU-4_models_onnx（ModelScope / hf-mirror），上游 PaddlePaddle | 卷面与答题卡的版面区域检测 |
| PP-OCRv6 det / rec ONNX（合计约 23MB） | 同上，上游 PaddleOCR | 题号、小问号、空标签与候选文本 |

权重**不随本仓库分发**，由 `skill/scripts/layout_setup.py` 与 `ocr_setup.py` 在首次部署时下载到
`.chem-layout/mineru/models/`。许可与再分发条件以发布页声明为准；商用或对外服务前请自行确认。

MinerU 的附加条款另有一条对在线服务的标识义务：基于 MinerU 向第三方提供在线服务时，须在产品界面
或公开文档显著位置标明使用了 MinerU。本仓库以独立进程/虚拟环境方式调用 MinerU，不打包其源码。

## 外部命令

| 命令 | 所属 | 许可 | 用途 | 说明 |
| --- | --- | --- | --- | --- |
| `pdftoppm`、`pdftotext`、`pdfseparate`、`pdfunite` | Poppler | GPL-2.0 | PDF 转页图、抽文字层、拆页 | 独立进程调用，不链接、不分发 |
| `gswin64c` / `gs` | Ghostscript | AGPL-3.0 | PDF 转图的备用方案 | 独立进程调用，不链接、不分发 |

若把本 skill 打包进闭源产品或在线服务，Poppler / Ghostscript 的 GPL/AGPL 义务与 MinerU 的标识义务
需要单独评估；仅本地运行、不分发这些程序时，本仓库的 Apache-2.0 不受影响。

## 前端与文档

报告与审阅页都是本仓库生成的单文件 HTML，不含第三方前端库；样式与脚本均为本仓库原创。
报告使用系统字体，不内嵌或分发字体文件。
