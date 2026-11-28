"""XSD 校验器：按根节点 schema/version 找 xsd，校验 XML；失败不改文件。

用法：
  python validate_xml.py <xml> [<xml> ...] [--schema-dir schema]
  python validate_xml.py --all <run_dir>
退出码：0 全部通过；2 有失败（调用方按同一提示词重试一次，仍失败记 notes 并停）。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from lxml import etree  # noqa: E402

from common import PROJECT_ROOT, SCHEMA_DIR  # noqa: E402

VERSIONS = {
    "paper": 2,
    "coarse_partition": 1,
    "refine": 1,
    "transcribe": 1,
    "verify": 1,
    "score": 1,
    "analysis": 1,
    "report": 1,
}


def load_schema(schema: str, version: int, schema_dir: Path):
    path = schema_dir / f"{schema}.v{version}.xsd"
    if not path.exists():
        raise SystemExit(f"[校验失败] 缺少 schema 文件: {path}")
    return etree.XMLSchema(etree.parse(str(path)))


def validate_one(path: Path, schema_dir: Path, schema: str | None = None) -> list[str]:
    errors: list[str] = []
    try:
        doc = etree.parse(str(path))
    except etree.XMLSyntaxError as exc:
        return [f"{path}: XML 解析失败: {exc}"]
    root = doc.getroot()
    schema = schema or root.get("schema")
    version = root.get("version")
    if not schema or not version:
        return [f"{path}: 根节点缺少 schema/version 属性"]
    if not version.isdigit():
        return [f"{path}: version 必须是整数，实际 {version!r}"]
    version_i = int(version)
    expected = VERSIONS.get(schema)
    if expected is None:
        return [f"{path}: 未知 schema={schema!r}"]
    if version_i != expected:
        return [f"{path}: schema={schema} version={version} 与 schema 目录中的 v{expected} 不一致"]
    xsd = load_schema(schema, version_i, schema_dir)
    if not xsd.validate(doc):
        for err in xsd.error_log:
            errors.append(f"{path}:{err.line}: {err.message}")
    return errors


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="*")
    ap.add_argument("--file", dest="file_opt", default="",
                    help="与 --schema 搭配的写法：--schema paper --file 题库/2023/paper.xml")
    ap.add_argument("--schema", default="", help="显式指定 schema 名（默认按 XML 里的 schema 属性）")
    ap.add_argument("--all", "--batch", dest="batch_dir",
                    help="校验某个批次目录下的全部 XML")
    ap.add_argument("--schema-dir", default=str(SCHEMA_DIR))
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    schema_dir = Path(args.schema_dir)
    if args.batch_dir:
        targets = sorted(Path(args.batch_dir).rglob("*.xml"))
    else:
        targets = [Path(f) for f in args.files]
        if args.file_opt:
            targets.append(Path(args.file_opt))
    if not targets:
        print("没有待校验文件")
        return 0

    all_errors: list[str] = []
    for path in targets:
        errs = validate_one(path, schema_dir, schema=args.schema or None)
        all_errors.extend(errs)
        if not errs and not args.quiet:
            print(f"OK   {path}")
    if all_errors:
        print("\n".join(all_errors), file=sys.stderr)
        print(f"[校验失败] {len(all_errors)} 处问题，{len(targets)} 个文件", file=sys.stderr)
        return 2
    print(f"[校验通过] {len(targets)} 个文件")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
