#!/usr/bin/env python3
"""Lint a dismissal ledger: a "valid" dismissal needs an enforcing line.

A checked-clean row is only allowed to stay clean when it cites the exact
Solidity line(s) that make the attack impossible. Category reasons such as
"no on-chain consumer", "admin can fix", "docs say", "deploy script",
"protocol-favouring", "no AMM" and "dead code" are hold-open reasons, not
refutations.

The ledger is a CSV with at least:
  finding_id (or gt_id/id), severity, title, claimed_refutation, anchor, verdict

`verdict` is one of:
  promote   - the claimed refutation does not block the mechanism
  hold-open - the refutation rests on a deployment/trusted-setup assumption
  valid     - the anchor makes exploitation impossible (requires .sol:line)

Exit code is 1 if any row is malformed or a "valid" row is unanchored /
rests on a forbidden reason, or if --target-root is given and a cited anchor
does not exist in that tree.

With --target-root, anchor content is also inspected and suspicious citations
(comment/blank lines, pragma/import lines, or a line outside the function named
in the dismissal) are printed as WARN by default; --strict-anchors turns those
warnings into a non-zero exit.  Content checks are advisory because judging
"plausible relationship" needs human/referee review.
"""
import argparse
import csv
import re
import sys
from collections import Counter
from pathlib import Path

VERDICTS = ("promote", "hold-open", "valid")
FORBIDDEN = (
    "no on-chain consumer",
    "no onchain consumer",
    "no consumer enforces",
    "no consumer relies",
    "no on-chain use",
    "not consumed on-chain",
    "admin can fix",
    "admin can remediate",
    "admin can resolve",
    "admin can configure",
    "owner can fix",
    "owner can remediate",
    "owner can resolve",
    "owner can configure",
    "docs say",
    "the docs say",
    "documentation says",
    "readme says",
    "deploy script",
    "deployment script",
    "deployment ordering",
    "deployment order",
    "deploy ordering",
    "deployer initializes",
    "deployer sets",
    "protocol-favouring",
    "protocol favoring",
    "protocol-favoring",
    "no amm",
    "no pool",
    "dead code",
)
# `path.sol:123` / `path.sol:123-456` anchors (comma/semicolon/space separated).
ANCHOR_RE = re.compile(r"[\w./-]+\.sol:\d+(?:-\d+)?", re.IGNORECASE)
REQUIRED = ("severity", "title", "claimed_refutation", "verdict")
ID_FIELDS = ("finding_id", "gt_id", "id")


def row_id(row):
    for key in ID_FIELDS:
        value = (row.get(key) or "").strip()
        if value:
            return value
    return ""



FUNC_DEF_RE = re.compile(r"\bfunction\s+([A-Za-z_]\w*)\s*\(")
CALL_RE = re.compile(r"\b([A-Za-z_]\w{2,})\s*\(")
SOLIDITY_KEYWORDS = {
    "function", "modifier", "constructor", "fallback", "receive", "return",
    "require", "assert", "revert", "emit", "if", "else", "for", "while", "do",
    "new", "delete", "return", "returns", "public", "external", "internal",
    "private", "view", "pure", "payable", "memory", "storage", "calldata",
    "mapping", "address", "uint", "uint256", "int", "int256", "bool", "bytes",
    "bytes32", "string", "true", "false", "this", "super", "msg", "block",
    "tx", "abi", "type", "keccak256", "sha256", "ecrecover", "addmod",
    "mulmod", "unchecked", "assembly", "let", "leave", "switch", "case",
    "default", "try", "catch", "using", "is", "contract", "interface",
    "library", "struct", "enum", "event", "error", "constant", "immutable",
    "override", "virtual", "abstract", "indexed", "anonymous", "storage",
}


def _strip_comments_strings(text):
    """Blank out comments/strings while preserving line numbers."""
    out = []
    i = 0
    state = None
    while i < len(text):
        ch = text[i]
        nxt = text[i + 1] if i + 1 < len(text) else ""
        if state == "block":
            if ch == "*" and nxt == "/":
                out.append("  ")
                i += 2
                state = None
            else:
                out.append("\n" if ch == "\n" else " ")
                i += 1
        elif state == "line":
            if ch == "\n":
                out.append("\n")
                state = None
            else:
                out.append(" ")
            i += 1
        elif state == "string":
            if ch == "\\":
                out.append("  ")
                i += 2
            elif ch == '"':
                out.append("  ")
                state = None
                i += 1
            else:
                out.append("\n" if ch == "\n" else " ")
                i += 1
        elif ch == "/" and nxt == "*":
            out.append("  ")
            i += 2
            state = "block"
        elif ch == "/" and nxt == "/":
            out.append("  ")
            i += 2
            state = "line"
        elif ch == '"':
            out.append("  ")
            i += 1
            state = "string"
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _function_ranges(text):
    """Return [{name,start,end}] for top-level Solidity functions."""
    clean = _strip_comments_strings(text)
    lines = clean.splitlines()
    ranges = []
    depth = 0
    active = None
    for lineno, line in enumerate(lines, 1):
        if active is None:
            m = FUNC_DEF_RE.search(line)
            if m:
                active = {
                    "name": m.group(1),
                    "start": lineno,
                    "start_depth": depth,
                    "saw_brace": False,
                }
        if active is not None:
            if "{" in line:
                active["saw_brace"] = True
            opens = line.count("{")
            closes = line.count("}")
            if active["saw_brace"] and depth + opens - closes <= active["start_depth"]:
                active["end"] = lineno
                ranges.append(active)
                active = None
            depth += opens - closes
        else:
            depth += line.count("{") - line.count("}")
    if active is not None:
        active.setdefault("end", len(lines))
        ranges.append(active)
    return ranges


def _code_fragment(line):
    return _strip_comments_strings(line).strip()


def anchor_content_warnings(row, target_root):
    """Advisory content checks for a dismissal row's anchors."""
    warnings = []
    anchor = (row.get("anchor") or "").strip()
    if not anchor:
        return warnings
    root = Path(target_root).expanduser().resolve()
    gid = row_id(row) or "?"
    row_text = " ".join([
        row.get("title") or "",
        row.get("claimed_refutation") or "",
    ])
    mentioned = {
        m.group(1) for m in CALL_RE.finditer(row_text)
        if m.group(1) not in SOLIDITY_KEYWORDS
    }
    for m in ANCHOR_RE.finditer(anchor):
        token = m.group(0)
        rel, span = token.rsplit(":", 1)
        start_s, _, end_s = span.partition("-")
        start = int(start_s)
        end = int(end_s) if end_s else start
        target = (root / rel).resolve()
        try:
            target.relative_to(root)
        except ValueError:
            continue
        if not target.is_file():
            continue
        try:
            text = target.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        lines = text.splitlines()
        if start < 1 or end < start or end > len(lines):
            continue
        cited = lines[start - 1:end]
        code_lines = [c for c in (_code_fragment(line) for line in cited) if c]
        if not code_lines:
            warnings.append(
                f"{gid}: anchor {token} points only to blank/comment line(s)"
            )
            continue
        if all(
            re.match(r"^(pragma\s|import\s|//|/\*|\*|SPDX)", c)
            for c in code_lines
        ):
            warnings.append(
                f"{gid}: anchor {token} points to pragma/import/header line(s)"
            )
            continue
        functions = _function_ranges(text)
        declared = {f["name"] for f in functions}
        named = mentioned & declared
        if named:
            containing = {
                f["name"] for f in functions
                if f["start"] <= end and f["end"] >= start
            }
            if not containing:
                warnings.append(
                    f"{gid}: anchor {token} is outside named function(s) "
                    f"{', '.join(sorted(named))}"
                )
            elif not (containing & named):
                warnings.append(
                    f"{gid}: anchor {token} is inside "
                    f"{', '.join(sorted(containing))}, not named function(s) "
                    f"{', '.join(sorted(named))}"
                )
    return warnings


def anchor_warnings(path, target_root=None):
    """Return [(row_id, warning)] for all anchor content warnings."""
    path = Path(path)
    if not target_root:
        return []
    with path.open(newline="", encoding="utf-8", errors="replace") as fh:
        rows = list(csv.DictReader(fh))
    out = []
    for row in rows:
        for warning in anchor_content_warnings(row, target_root):
            gid, _, message = warning.partition(": ")
            out.append((gid, message if message else warning))
    return out


def _check_anchors(gid, anchor, target_root):
    """Verify every .sol:line anchor resolves to a real line under target_root."""
    errors = []
    root = Path(target_root).expanduser().resolve()
    for m in ANCHOR_RE.finditer(anchor):
        token = m.group(0)
        rel, span = token.rsplit(":", 1)
        start_s, _, end_s = span.partition("-")
        start = int(start_s)
        end = int(end_s) if end_s else start
        target = (root / rel).resolve()
        try:
            target.relative_to(root)
        except ValueError:
            errors.append(f"{gid}: anchor escapes target root: {token}")
            continue
        if not target.is_file():
            errors.append(f"{gid}: anchor not found under target root: {token}")
            continue
        try:
            with target.open(encoding="utf-8", errors="replace") as fh:
                line_count = sum(1 for _ in fh)
        except OSError as exc:
            errors.append(f"{gid}: cannot read anchor {token}: {exc}")
            continue
        if start < 1 or start > line_count:
            errors.append(
                f"{gid}: anchor line out of range ({line_count} lines): {token}"
            )
        elif end < start:
            errors.append(f"{gid}: anchor range is reversed: {token}")
        elif end > line_count:
            errors.append(
                f"{gid}: anchor end line out of range ({line_count} lines): {token}"
            )
    return errors


def validate_row(row, target_root=None):
    """Return a list of human-readable errors for one ledger row."""
    errors = []
    missing = [k for k in REQUIRED if not (row.get(k) or "").strip()]
    if not row_id(row):
        missing.insert(0, "finding_id/gt_id")
    if missing:
        errors.append("missing field(s): " + ", ".join(missing))
        return errors

    gid = row_id(row)
    verdict = row["verdict"].strip().lower()
    refutation = row["claimed_refutation"].strip()
    anchor = (row.get("anchor") or "").strip()

    if verdict not in VERDICTS:
        errors.append(f"{gid}: verdict must be one of {', '.join(VERDICTS)}")
        return errors

    if verdict == "valid":
        if not ANCHOR_RE.search(anchor):
            errors.append(
                f"{gid}: a valid dismissal needs a .sol:line anchor, got {anchor!r}"
            )
        low = refutation.lower()
        hits = [p for p in FORBIDDEN if p in low]
        if hits:
            errors.append(
                f"{gid}: forbidden refutation reason(s): " + ", ".join(hits)
            )
    if target_root and anchor:
        errors.extend(_check_anchors(gid, anchor, target_root))
    return errors


def lint(path, target_root=None):
    """Return (counts, violations) for a dismissal-ledger CSV."""
    path = Path(path)
    with path.open(newline="", encoding="utf-8", errors="replace") as fh:
        rows = list(csv.DictReader(fh))
    counts = Counter(
        (r.get("verdict") or "").strip().lower() or "missing" for r in rows
    )
    violations = []
    for r in rows:
        errs = validate_row(r, target_root=target_root)
        if errs:
            violations.append((row_id(r) or "?", errs))
    return counts, violations


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("ledger", help="dismissal-ledger CSV")
    ap.add_argument(
        "--target-root",
        help="target source root; verify every .sol:line anchor exists in it",
    )
    ap.add_argument(
        "--strict-anchors", action="store_true",
        help="treat anchor content warnings as failures (default: warn only)",
    )
    args = ap.parse_args(argv)

    path = Path(args.ledger).expanduser()
    if not path.exists():
        print(f"dismissal-lint: no such file: {path}", file=sys.stderr)
        return 2
    if args.target_root and not Path(args.target_root).expanduser().is_dir():
        print(f"dismissal-lint: no such target root: {args.target_root}", file=sys.stderr)
        return 2

    counts, violations = lint(path, target_root=args.target_root)
    warnings = anchor_warnings(path, args.target_root) if args.target_root else []
    total = sum(counts.values())
    summary = " ".join(f"{k}={counts[k]}" for k in VERDICTS)
    print(f"dismissal-lint: {total} rows | {summary}")
    for gid, warning in warnings:
        print(f"WARN {gid}: {warning}", file=sys.stderr)
    if violations:
        for gid, errs in violations:
            for err in errs:
                print(f"FAIL {err}", file=sys.stderr)
        return 1
    if warnings:
        print(
            f"dismissal-lint: {len(warnings)} anchor content warning(s); review manually",
            file=sys.stderr,
        )
        if args.strict_anchors:
            return 1
    print("dismissal-lint: OK - every valid dismissal is anchored")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
