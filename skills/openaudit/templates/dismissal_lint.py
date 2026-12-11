#!/usr/bin/env python3
"""Lint a dismissal ledger: a "valid" dismissal needs an enforcing line.

A checked-clean row is only allowed to stay clean when it cites the exact
Solidity line(s) that make the attack impossible. Category reasons such as
"no on-chain consumer", "admin can fix", "docs say", "deploy script",
"protocol-favouring", "no AMM" and "dead code" are hold-open reasons, not
refutations.

The ledger is a CSV with at least:
  gt_id, severity, title, claimed_refutation, anchor, verdict

`verdict` is one of:
  promote   - the claimed refutation does not block the mechanism
  hold-open - the refutation rests on a deployment/trusted-setup assumption
  valid     - the anchor makes exploitation impossible (requires .sol:line)

Exit code is 1 if any row is malformed or a "valid" row is unanchored /
rests on a forbidden reason.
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
    "admin can fix",
    "admin can remediate",
    "docs say",
    "the docs say",
    "documentation says",
    "deploy script",
    "deployment script",
    "protocol-favouring",
    "protocol favoring",
    "no amm",
    "dead code",
)
# One or more `path.sol:123` / `path.sol:123-456` anchors, comma-separated.
ANCHOR_RE = re.compile(
    r"[\w./-]+\.sol:\d+(?:-\d+)?(?:\s*,\s*[\w./-]+\.sol:\d+(?:-\d+)?)*",
    re.IGNORECASE,
)
REQUIRED = ("gt_id", "severity", "title", "claimed_refutation", "verdict")


def validate_row(row):
    """Return a list of human-readable errors for one ledger row."""
    errors = []
    missing = [k for k in REQUIRED if not (row.get(k) or "").strip()]
    if missing:
        errors.append("missing field(s): " + ", ".join(missing))
        return errors

    gid = row["gt_id"].strip()
    verdict = row["verdict"].strip().lower()
    refutation = row["claimed_refutation"].strip()
    anchor = row["anchor"].strip()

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
    return errors


def lint(path):
    """Return (counts, violations) for a dismissal-ledger CSV."""
    path = Path(path)
    with path.open(newline="", encoding="utf-8", errors="replace") as fh:
        rows = list(csv.DictReader(fh))
    counts = Counter(
        (r.get("verdict") or "").strip().lower() or "missing" for r in rows
    )
    violations = []
    for r in rows:
        errs = validate_row(r)
        if errs:
            violations.append((r.get("gt_id", "?"), errs))
    return counts, violations


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("ledger", help="dismissal-ledger CSV")
    args = ap.parse_args(argv)

    path = Path(args.ledger).expanduser()
    if not path.exists():
        print(f"dismissal-lint: no such file: {path}", file=sys.stderr)
        return 2

    counts, violations = lint(path)
    total = sum(counts.values())
    summary = " ".join(f"{k}={counts[k]}" for k in VERDICTS)
    print(f"dismissal-lint: {total} rows | {summary}")
    if violations:
        for gid, errs in violations:
            for err in errs:
                print(f"FAIL {err}", file=sys.stderr)
        return 1
    print("dismissal-lint: OK - every valid dismissal is anchored")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
