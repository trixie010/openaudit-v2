#!/usr/bin/env python3
"""Validate the disclosed-findings-corpus hint-triage ledger.

The ledger is the bridge between retrieval and the candidate set. It makes a
missed hint visible instead of silent: every in-scope function has at least one
query row, every returned hint has an outcome, and every "applied" hint points
at a candidate and a real target line.

Expected header (extra columns are ignored):

    unit_key,function,file,line,query,hint_rank,hint_title,hint_source,hint_url,outcome,citation,candidate_id,reason

Outcomes:
    applied      -> candidate_id + citation required
    refuted      -> citation + reason required
    unrelated    -> reason required; not allowed for top-ranked or high-risk
                    hints (use refuted with the blocking line, applied, or LEAD)
    no-hint      -> query required (the search happened, corpus had no match)
    pending      -> NEVER valid at referee time

Usage:
    python scripts/validate_hint_ledger.py \
        --ledger out/{slug}/reports/disclosed-findings-corpus.hints.csv \
        --functions out/{slug}/kb/functions.csv \
        --candidates out/{slug}/candidates.csv \
        --target-root /path/to/target

For a split fastlane hunter add `--scope-file out/{slug}/fastlane/scope-{N}.txt`
so coverage is checked only against that hunter's half of the target.

Exit code 0 = ledger is referee-ready; 1 = gaps/errors (prints every one).
"""
import argparse
import csv
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

HEADER = [
    "unit_key", "function", "file", "line", "query", "hint_rank",
    "hint_title", "hint_source", "hint_url", "outcome", "citation",
    "candidate_id", "reason",
]
OUTCOMES = {"applied", "refuted", "unrelated", "no-hint", "pending"}
CITATION_RE = re.compile(r"^[^:\n]+:\d+$")
HIGH_RISK_HINT = re.compile(
    r"(?i)(liquidity|fee|account|oracle|price|whitelist|access|initializ|launch|"
    r"overflow|underflow|reentr|share|collateral|withdraw|lock|approv|cap|"
    r"invariant|denial|dos|front.?run|bypass|steal|drain)"
)


def norm_name(s):
    """Accept Contract.fn, Contract::fn, or plain fn for coverage matching."""
    s = (s or "").strip()
    if "::" in s:
        s = s.rsplit("::", 1)[1]
    if "." in s:
        s = s.rsplit(".", 1)[1]
    return s


def load_ledger(path):
    with path.open(newline="", encoding="utf-8", errors="replace") as fh:
        reader = csv.DictReader(fh)
        missing = [c for c in HEADER if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"ledger missing column(s): {', '.join(missing)}")
        return list(reader)


def load_in_scope_functions(path):
    with path.open(newline="", encoding="utf-8", errors="replace") as fh:
        rows = list(csv.DictReader(fh))
    if not rows:
        return []
    has_scope = "in_scope" in (rows[0].keys() if rows else [])
    return [
        r for r in rows
        if (not has_scope or str(r.get("in_scope", "")).strip().lower() == "true")
    ]


def norm_path(path):
    path = os.path.normpath((path or "").strip()).lstrip("./")
    if path.startswith("src/"):
        path = path[4:]
    return path


def load_scope_files(path):
    return {
        norm_path(line)
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }


def load_candidate_ids(path):
    if not path or not path.exists():
        return None
    with path.open(newline="", encoding="utf-8", errors="replace") as fh:
        return {(r.get("id") or "").strip() for r in csv.DictReader(fh)}


def check_citation(citation, target_root, label, errors):
    if not CITATION_RE.match(citation):
        errors.append(f"{label}: citation must be path:line, got {citation!r}")
        return
    if not target_root:
        return
    file_s, line_s = citation.rsplit(":", 1)
    p = Path(file_s)
    if not p.is_absolute():
        candidates = [target_root / file_s, target_root / "src" / file_s]
        p = next((candidate for candidate in candidates if candidate.exists()), candidates[0])
    if not p.exists():
        errors.append(f"{label}: citation file does not exist: {file_s}")
        return
    try:
        n = sum(1 for _ in p.open(encoding="utf-8", errors="replace"))
        line = int(line_s)
        if line < 1 or line > n:
            errors.append(f"{label}: citation line {line} outside {file_s} ({n} lines)")
    except OSError as exc:
        errors.append(f"{label}: cannot read citation file {file_s}: {exc}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--ledger", required=True, type=Path)
    ap.add_argument("--functions", type=Path, help="kb/functions.csv for coverage")
    ap.add_argument("--scope-file", type=Path,
                    help="restrict coverage to files in this split scope (race mode)")
    ap.add_argument("--candidates", type=Path, help="candidates.csv (applied ids must exist)")
    ap.add_argument("--target-root", type=Path, help="verify citation file:line exists")
    ap.add_argument("--allow-pending", action="store_true", help="pre-flight only, not referee")
    args = ap.parse_args()

    try:
        rows = load_ledger(args.ledger)
    except (OSError, ValueError) as exc:
        print(f"[ledger] ERROR: {exc}", file=sys.stderr)
        return 1
    if not rows:
        print("[ledger] ERROR: ledger has no rows", file=sys.stderr)
        return 1

    errors = []
    counts = defaultdict(int)
    covered = set()
    bare_to_full = defaultdict(list)
    funcs = []
    scope_files = None
    if args.functions:
        if not args.functions.exists():
            print(f"[ledger] ERROR: functions.csv not found: {args.functions}", file=sys.stderr)
            return 1
        funcs = load_in_scope_functions(args.functions)
        if args.scope_file:
            if not args.scope_file.exists():
                print(f"[ledger] ERROR: scope file not found: {args.scope_file}", file=sys.stderr)
                return 1
            scope_files = load_scope_files(args.scope_file)
            funcs = [f for f in funcs if norm_path(f.get("file", "")) in scope_files]
            if not funcs:
                print("[ledger] ERROR: scope filter matched no in-scope functions", file=sys.stderr)
                return 1
            rows = [r for r in rows if norm_path(r.get("file", "")) in scope_files]
            if not rows:
                print("[ledger] ERROR: no ledger rows for this scope", file=sys.stderr)
                return 1
        for f in funcs:
            bare_to_full[norm_name(f.get("function", ""))].append(f.get("function", ""))

    candidate_ids = load_candidate_ids(args.candidates)
    for i, r in enumerate(rows, 2):
        label = f"line {i} ({r.get('function') or r.get('unit_key') or '?'})"
        outcome = (r.get("outcome") or "").strip().lower()
        query = (r.get("query") or "").strip()
        if outcome not in OUTCOMES:
            errors.append(f"{label}: invalid outcome {outcome!r}")
            continue
        counts[outcome] += 1
        if not query:
            errors.append(f"{label}: query is required (show what was searched)")
        if outcome == "pending" and not args.allow_pending:
            errors.append(f"{label}: pending is not allowed at referee time")
        if outcome == "applied":
            if not (r.get("candidate_id") or "").strip():
                errors.append(f"{label}: applied hint needs candidate_id")
            elif candidate_ids is not None and (r.get("candidate_id") or "").strip() not in candidate_ids:
                errors.append(f"{label}: candidate_id {(r.get('candidate_id') or '').strip()!r} not in candidates.csv")
            citation = (r.get("citation") or "").strip()
            if not citation:
                errors.append(f"{label}: applied hint needs citation")
            else:
                check_citation(citation, args.target_root, label, errors)
        elif outcome == "refuted":
            citation = (r.get("citation") or "").strip()
            if not citation:
                errors.append(f"{label}: refuted hint needs the blocking citation")
            else:
                check_citation(citation, args.target_root, label, errors)
            if not (r.get("reason") or "").strip():
                errors.append(f"{label}: refuted hint needs a reason")
        elif outcome == "unrelated":
            if not (r.get("reason") or "").strip():
                errors.append(f"{label}: unrelated hint needs a reason")
            citation = (r.get("citation") or "").strip()
            if citation:
                check_citation(citation, args.target_root, label, errors)
            title = (r.get("hint_title") or "").strip()
            rank = (r.get("hint_rank") or "").strip()
            if rank == "1" or HIGH_RISK_HINT.search(title):
                errors.append(
                    f"{label}: top-ranked/high-risk hint cannot be 'unrelated'; "
                    "use 'refuted' with the blocking line, 'applied', or keep it as a LEAD"
                )

        keys = {(r.get("function") or "").strip(), (r.get("unit_key") or "").strip()}
        keys.discard("")
        if funcs:
            exact = {f.get("function", "") for f in funcs}
            hit = keys & exact
            if not hit:
                bare = {norm_name(k) for k in keys}
                for b in bare:
                    matches = bare_to_full.get(b, [])
                    if len(matches) == 1:
                        hit.add(matches[0])
                    elif len(matches) > 1:
                        errors.append(f"{label}: ambiguous bare function {b!r}; use Contract.fn")
            if hit:
                covered.update(hit)
            else:
                errors.append(f"{label}: no matching in-scope function in functions.csv")

    if funcs:
        missing = [f.get("function", "?") for f in funcs if f.get("function", "") not in covered]
        for fn in missing:
            errors.append(f"coverage: no ledger row for in-scope function {fn}")

    print(
        f"[ledger] rows={len(rows)} outcomes="
        + " ".join(f"{k}={counts.get(k, 0)}" for k in sorted(OUTCOMES))
        + (f" covered={len(covered)}/{len(funcs)}" if funcs else "")
    )
    if errors:
        for e in errors:
            print(f"[ledger] ERROR: {e}", file=sys.stderr)
        return 1
    print("[ledger] OK: every hint has a terminal outcome")
    return 0


if __name__ == "__main__":
    sys.exit(main())
