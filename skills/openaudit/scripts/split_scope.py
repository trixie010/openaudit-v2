#!/usr/bin/env python3
"""Split an in-scope file list into disjoint hunter scopes.

Use before launching two corpus hunters so they never review the same file. If a
target root is supplied, files are balanced by byte size; otherwise they are
round-robined.

Examples:
  python3 skills/openaudit/scripts/split_scope.py --slug mytarget --target-root eval-runs/x/target
  python3 skills/openaudit/scripts/split_scope.py --slug mytarget --parts 2
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def load_scope(path):
    files = []
    seen = set()
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line not in seen:
            seen.add(line)
            files.append(line)
    return files


def main():
    parser = argparse.ArgumentParser(description="Split in-scope files into disjoint hunter scopes.")
    parser.add_argument("--slug", required=True)
    parser.add_argument("--scope-file", default=None)
    parser.add_argument("--target-root", default=None)
    parser.add_argument("--parts", type=int, default=2)
    parser.add_argument("--out-dir", default=None)
    args = parser.parse_args()

    base = Path("out") / args.slug
    scope_path = Path(args.scope_file) if args.scope_file else base / "in-scope-files.txt"
    out_dir = Path(args.out_dir) if args.out_dir else base / "fastlane"
    if not scope_path.exists():
        print(f"scope file not found: {scope_path}", file=sys.stderr)
        return 1
    if args.parts < 2:
        print("--parts must be >= 2", file=sys.stderr)
        return 1

    files = load_scope(scope_path)
    if not files:
        print(f"empty scope: {scope_path}", file=sys.stderr)
        return 1

    buckets = [[] for _ in range(args.parts)]
    sizes = [0 for _ in range(args.parts)]
    root = Path(args.target_root) if args.target_root else None

    if root:
        weighted = []
        for item in files:
            path = root / item
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
            weighted.append((size, item))
        for size, item in sorted(weighted, reverse=True):
            index = min(range(args.parts), key=lambda i: sizes[i])
            buckets[index].append(item)
            sizes[index] += size
    else:
        for index, item in enumerate(files):
            buckets[index % args.parts].append(item)

    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = {"scope_file": str(scope_path), "parts": []}
    for index, bucket in enumerate(buckets, 1):
        path = out_dir / f"scope-{index}.txt"
        path.write_text("\n".join(bucket) + ("\n" if bucket else ""), encoding="utf-8")
        manifest["parts"].append({
            "part": index,
            "path": str(path),
            "files": len(bucket),
            "bytes": sizes[index - 1],
        })
        print(f"{path}: {len(bucket)} files, {sizes[index - 1]} bytes")
    (out_dir / "scope-manifest.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
