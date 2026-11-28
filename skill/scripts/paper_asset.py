"""卷面资产：把一份试卷的结构化产物从批次里独立出来，跨班复用、可审计。

一份卷子的 `paper.xml`、图表、来源登记与其页图，只做一次，放在
`<工作区>/试卷/<卷面标识>/`；同一份卷子的第二个班只跑答题卡识别与后面的阶段，
不再重做试卷结构化。

```bash
# 试卷结构化做完并校验通过后，发布成资产（从批次里取）
python skill/scripts/paper_asset.py --publish --batch 工作区/批次/<卷面标识>

# 只看资产状态：每个卷面的哈希、来源、被哪些批次复用
python skill/scripts/paper_asset.py --list

# 校验某个批次的 paper.xml 是否仍与资产一致
python skill/scripts/paper_asset.py --check --batch 工作区/批次/<卷面标识>__<班级>
```

资产目录固定内容：`paper.xml`、`figures/`、`figures.json`、`source.json`、
`paper-inputs.json`（卷面页图与答案页的登记）、`asset.json`（哈希与来源）。批次里
的 `01-paper/` 是这份资产的副本；复用哪个版本，记在该批次的 `00-manifest.json`。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import now_iso, read_json, sha256_file, write_json  # noqa: E402

import workspace as ws  # noqa: E402

ASSET_META = "asset.json"
KEEP = ("paper.xml", "figures", "figures.json", "source.json")
# 页图与答案页体积大、只读，用硬链接共享字节；跨盘或不支持时退回复制
BULK = ("page-images", "pages", "answers")


def asset_meta(paper: Path) -> dict:
    p = paper / ASSET_META
    return read_json(p) if p.is_file() else {}


def _link_or_copy(src: Path, dst: Path) -> None:
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def _link_tree(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    for p in src.rglob("*"):
        rel = p.relative_to(src)
        target = dst / rel
        if p.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            _link_or_copy(p, target)


def publish(run_dir: Path, paper_id: str) -> dict:
    """把批次的 01-paper 发成卷面资产；已有资产时覆盖并留旧哈希。"""
    src = run_dir / "01-paper"
    paper_xml = src / "paper.xml"
    if not paper_xml.is_file():
        raise SystemExit(f"批次里没有 01-paper/paper.xml：{src}")
    if not (src / "figures.json").is_file():
        raise SystemExit(
            "批次里没有 01-paper/figures.json：无论有没有引用图都要落盘"
            "（一张图都没有就写 {\"figures\": []}），否则分不清「本题无图表」和「没核图表」，"
            "下一个班复用的资产也会缺这份审计清单。")
    dst = ws.paper_dir(paper_id)
    dst.mkdir(parents=True, exist_ok=True)
    old = asset_meta(dst)
    for name in KEEP:
        s = src / name
        d = dst / name
        if s.is_dir():
            if d.exists():
                shutil.rmtree(d)
            shutil.copytree(s, d)
        elif s.is_file():
            shutil.copy2(s, d)
    for name in BULK:
        s = src / name
        if s.is_dir():
            _link_tree(s, dst / name)
    inputs = src / "inputs.json"
    if inputs.is_file():
        data = read_json(inputs)
        write_json(dst / "paper-inputs.json", data.get("paper") or {})
    meta = {
        "version": 1,
        "paper_id": ws.slug(paper_id, dst.name),
        "paper_sha256": sha256_file(paper_xml),
        "source": read_json(dst / "source.json").get("source", "")
        if (dst / "source.json").is_file() else "",
        "published_from": run_dir.name,
        "published_at": now_iso(),
        "previous_sha256": old.get("paper_sha256", ""),
    }
    write_json(dst / ASSET_META, meta)
    # 批次清单记下「用的是哪一份资产、哪个哈希」，审计时不必再猜
    man = run_dir / "00-manifest.json"
    if man.is_file():
        data = read_json(man)
        data.setdefault("paper", {}).update(
            {"asset": str(dst), "sha256": meta["paper_sha256"], "reused": False})
        write_json(man, data)
    return meta


def check_batch(run_dir: Path) -> dict:
    """批次用的是不是工作区里最新那份资产。"""
    paper_id = ws.paper_id_of_batch(run_dir.name)
    paper = ws.paper_dir(paper_id)
    local = run_dir / "01-paper" / "paper.xml"
    out = {"batch": run_dir.name, "paper_id": paper_id, "asset": str(paper),
           "asset_exists": (paper / "paper.xml").is_file(),
           "local_exists": local.is_file(), "same": None, "reused": False}
    manifest = run_dir / "00-manifest.json"
    if manifest.is_file():
        out["reused"] = bool((read_json(manifest).get("paper") or {}).get("reused"))
    if out["asset_exists"] and out["local_exists"]:
        a = sha256_file(paper / "paper.xml")
        b = sha256_file(local)
        out["same"] = a == b
        out["asset_sha256"] = a
        out["local_sha256"] = b
    return out


def copy_into_batch(run_dir: Path, paper_id: str) -> dict | None:
    """把资产复制进批次的 01-paper（复用）。资产不存在时返回 None。"""
    src = ws.paper_dir(paper_id)
    if not (src / "paper.xml").is_file():
        return None
    dst = run_dir / "01-paper"
    dst.mkdir(parents=True, exist_ok=True)
    for name in KEEP:
        s = src / name
        d = dst / name
        if s.is_dir():
            if d.exists():
                shutil.rmtree(d)
            shutil.copytree(s, d)
        elif s.is_file():
            shutil.copy2(s, d)
    for name in BULK:
        s = src / name
        if s.is_dir():
            _link_tree(s, dst / name)
    # 老资产可能没有 figures.json：paper.xml 一张图都没引用时补一份空的（等价于「已核过、无图表」），
    # 免得老卷子复用后卡在新闸门上。引用了图却没清单的不补——那种状态本来就坏，要让闸门报出来。
    fj = dst / "figures.json"
    if not fj.is_file():
        has_fig = True
        try:
            from lxml import etree  # 局部导入：只有这条兜底路径用得到
            root = etree.parse(str(dst / "paper.xml")).getroot()
            has_fig = any(
                (x or "").strip()
                for q in root.findall("items/question")
                for grp in [q.get("figure") or ""]
                + [b.get("figure") or "" for b in q.findall("blank")]
                for x in grp.split(";"))
        except Exception:  # noqa: BLE001
            has_fig = True
        if not has_fig:
            write_json(fj, {"figures": []})
    meta = asset_meta(src)
    pin = src / "paper-inputs.json"
    return {"paper_id": paper_id, "asset": str(src),
            "sha256": meta.get("paper_sha256") or sha256_file(src / "paper.xml"),
            "paper_inputs": read_json(pin) if pin.is_file() else {}}


def list_assets() -> list[dict]:
    out = []
    for p in ws.list_papers():
        meta = asset_meta(p)
        users = []
        for b in ws.list_batches():
            m = b / "00-manifest.json"
            if m.is_file():
                pm = (read_json(m).get("paper") or {})
                if pm.get("id") == p.name:
                    users.append({"batch": b.name, "reused": bool(pm.get("reused"))})
        out.append({"paper_id": p.name, "paper_sha256": meta.get("paper_sha256", ""),
                    "published_from": meta.get("published_from", ""),
                    "published_at": meta.get("published_at", ""), "batches": users})
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="卷面资产：发布、列出、核对")
    ap.add_argument("--publish", action="store_true", help="把某批次的 01-paper 发成资产")
    ap.add_argument("--check", action="store_true", help="核对批次与资产是否一致")
    ap.add_argument("--list", action="store_true", help="列出卷面资产与复用它的批次")
    ap.add_argument("--batch", "--run", dest="batch", default="", help="批次目录或批次名")
    ap.add_argument("--id", default="", help="卷面标识，默认取批次名里 __ 之前的部分")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    if args.list or not (args.publish or args.check):
        data = list_assets()
        print(json.dumps(data, ensure_ascii=False, indent=2) if args.json else
              "\n".join(f"{d['paper_id']}｜{d['paper_sha256'][:12]}｜发布自 {d['published_from'] or '—'}"
                        f"｜复用批次 {len(d['batches'])}" for d in data) or "还没有卷面资产")
        return 0

    if not args.batch:
        raise SystemExit("--publish / --check 需要 --batch")
    run_dir = Path(args.batch)
    if not run_dir.is_absolute():
        run_dir = (Path.cwd() / run_dir) if (Path.cwd() / run_dir).exists() else (ws.batches_dir() / run_dir)
    if not run_dir.is_dir():
        raise SystemExit(f"批次目录不存在：{run_dir}")
    paper_id = ws.slug(args.id, "") or ws.paper_id_of_batch(run_dir.name)

    if args.publish:
        meta = publish(run_dir, paper_id)
        print(f"[发布] {paper_id} ← {run_dir.name}｜论文哈希 {meta['paper_sha256'][:12]}"
              f"｜{ws.paper_dir(paper_id)}")
        return 0

    info = check_batch(run_dir)
    ok = info["same"] is True
    print(json.dumps(info, ensure_ascii=False, indent=2) if args.json else
          f"{info['batch']}｜资产 {info['asset']}｜一致：{info['same']}｜复用：{info['reused']}")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
