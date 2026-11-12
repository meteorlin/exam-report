"""把脚本切到已部署的版面引擎 venv 解释器，避免主环境缺 numpy/lxml/Pillow。

用法（必须在导入第三方库之前调用）：

```python
from bootstrap import ensure
ensure()
from lxml import etree
```

已部署时引擎目录的 venv 里一定有 numpy、Pillow、lxml；本模块只做一次
“缺依赖就带原参数重跑自己”，用 `EXAM_BOOTSTRAPPED` 防止递归。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from layout_paths import SKILL_DIR, venv_python  # noqa: E402

NEEDED = ("numpy", "PIL", "lxml")


def missing() -> list[str]:
    out = []
    for name in NEEDED:
        try:
            __import__(name)
        except Exception:  # noqa: BLE001
            out.append(name)
    return out


def ensure() -> None:
    if os.environ.get("EXAM_BOOTSTRAPPED"):
        return
    gaps = missing()
    if not gaps:
        return
    py = venv_python()
    if not py.is_file():
        raise SystemExit(
            f"当前 Python 缺 {'/'.join(gaps)}，版面引擎也未部署；"
            f"先运行 {SKILL_DIR / 'scripts' / 'layout_setup.py'}")
    env = os.environ.copy()
    env["EXAM_BOOTSTRAPPED"] = "1"
    argv = [str(py), str(Path(sys.argv[0]).resolve()), *sys.argv[1:]]
    raise SystemExit(subprocess.run(argv, env=env).returncode)
