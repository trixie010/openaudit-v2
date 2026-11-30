#!/usr/bin/env python3
"""Add post-discovery corpus context to an existing candidates.csv.

This is deliberately NOT a discovery step. It runs after all Step 5 pipelines
have written their raw candidates, queries the corpus once per candidate, and
adds/updates a `corpus_context` column. It never changes severity, status,
exploitability, or the candidate set.

Usage:
    python scripts/enrich_corpus_context.py \
        --candidates out/{slug}/candidates.csv \
        --target-name MyProtocol \
        --target-slug 2024-06-myprotocol \
        --protocol-type vault \
        --top 3

Rows produced by `disclosed-findings-corpus` are marked `self-sourced` rather
than treated as independent corroboration. A corpus row on the target itself
is excluded via --exclude-protocol (and --target-slug via --exclude-url), so a
re-audit does not leak into the context.

If the DB is only the tiny sample set, the step exits 0 without modifying the
file unless --min-findings is lowered.
"""
import argparse
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from retrieval.index import FindingsIndex  # noqa: E402

COLUMN = "corpus_context"


def read_candidates(path):
    with path.open(newline="", encoding="utf-8", errors="replace") as fh:
        reader = csv.DictReader(fh)
        fields = list(reader.fieldnames or [])
        rows = list(reader)
    if not fields:
        raise ValueError("candidates.csv has no header")
    return fields, rows


def main():
    ap = argparse.ArgumentParser(description="Add corpus context to candidates.csv (post-discovery only)")
    ap.add_argument("--candidates", required=True, type=Path)
    ap.add_argument("--out", type=Path, help="output path (default: in-place)")
    ap.add_argument("--target-name", required=True, help="target/protocol name to exclude from corpus hits")
    ap.add_argument("--target-slug", default="", help="contest/repo slug to exclude via source_url")
    ap.add_argument("--protocol-type", default=None, help="hint filter, e.g. amm|vault|lending|bridge")
    ap.add_argument("--top", type=int, default=3)
    ap.add_argument("--db", type=Path, default=None, help="findings.db path (default: skill data/findings.db)")
    ap.add_argument("--min-findings", type=int, default=1000,
                    help="skip entirely when the DB has fewer rows (default: 1000)")
    args = ap.parse_args()

    if not args.candidates.exists():
        print(f"[enrich] candidates not found: {args.candidates}", file=sys.stderr)
        return 1
    try:
        fields, rows = read_candidates(args.candidates)
    except (OSError, ValueError) as exc:
        print(f"[enrich] cannot read candidates: {exc}", file=sys.stderr)
        return 1

    exclusions = [args.target_name] if args.target_name.strip() else []
    urls = [args.target_slug] if args.target_slug.strip() else []
    try:
        idx = FindingsIndex(args.db, exclude_protocol=exclusions, exclude_url=urls)
    except Exception as exc:
        print(f"[enrich] corpus unavailable, skipping: {exc}", file=sys.stderr)
        return 0
    if idx._count < args.min_findings:
        print(f"[enrich] corpus has only {idx._count} rows (< {args.min_findings}); skipping enrichment")
        return 0

    if COLUMN not in fields:
        fields.append(COLUMN)

    self_sourced = with_hits = empty = 0
    for r in rows:
        if "disclosed-findings-corpus" in (r.get("source_pipeline") or "").lower():
            r[COLUMN] = "self-sourced"
            self_sourced += 1
            continue
        query = " ".join(filter(None, [
            (r.get("vulnerability_type") or "").strip(),
            (r.get("summary") or r.get("title") or "").strip(),
        ]))
        hits = idx.hint_search(query, protocol_type=args.protocol_type, top_k=args.top) if query else []
        if hits:
            r[COLUMN] = "; ".join(f"{h.title} ({h.source}, {h.severity})" for h in hits)
            with_hits += 1
        else:
            r[COLUMN] = ""
            empty += 1

    out = args.out or args.candidates
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(out.suffix + ".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    tmp.replace(out)
    print(f"[enrich] rows={len(rows)} self_sourced={self_sourced} with_hits={with_hits} empty={empty} -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
