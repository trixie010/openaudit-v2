#!/usr/bin/env python3
"""Stream audit candidates into a claimed PoC queue and submission ledger.

Run this repeatedly while a hunter subagent appends to candidates.csv. New active
candidates are claimed by root-cause signature, given a task file, and ordered by
payout urgency. The ledger is the source of truth: once a root cause is claimed,
later candidates with the same signature are marked duplicate instead of being
verified again.

Examples:
  python3 skills/openaudit/scripts/fastlane.py --slug mytarget
  python3 skills/openaudit/scripts/fastlane.py --slug mytarget --phase corpus
  python3 skills/openaudit/scripts/fastlane.py --slug mytarget --phase full --platform immunefi --top 10
  python3 skills/openaudit/scripts/fastlane.py --slug mytarget --candidates out/mytarget/candidates.corpus-a.csv --candidates out/mytarget/candidates.corpus-b.csv
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

SEV_ORDER = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3, "Info": 4, "Unknown": 5}
STATUS_ORDER = {
    "poc-ready": 0,
    "claimed": 1,
    "verifying": 2,
    "reported": 3,
    "submitted": 4,
    "duplicate": 5,
    "blocked": 6,
}
LEDGER_FIELDS = [
    "id", "root_key", "severity", "file", "line", "vulnerability_type",
    "candidate_status", "poc_status", "review_verdict", "submission_advice",
    "ledger_status", "task_path", "report_path", "submitted_at", "reference", "notes",
]
POC_MARKERS = ("executable", "differential", "written", "passing", "verified", "poc", "tested")


def log(*args):
    print(*args, file=sys.stderr)


def norm_sev(raw):
    value = (raw or "").strip().lower()
    match = re.match(r"^\s*(critical|high|medium|med|low|info)\b", value)
    if match:
        token = match.group(1)
        return "Medium" if token == "med" else token.capitalize()
    for word in ("critical", "high", "medium", "low", "info"):
        if word in value:
            return word.capitalize()
    return "Unknown"


def is_poc_backed(status, poc_status):
    state = (status or "").strip().lower()
    poc = (poc_status or "").strip().lower()
    if poc.startswith("not") or poc in ("", "none", "no", "n/a", "pending", "suspected"):
        return False
    return any(marker in poc for marker in POC_MARKERS) or any(
        marker in state for marker in POC_MARKERS
    )


def is_active(row):
    tracking = (row.get("tracking") or "").strip().lower()
    verdict = (row.get("referee_verdict") or "").strip().upper()
    advice = (row.get("submission_advice") or "").strip().lower()
    status = (row.get("status") or "").strip().lower()
    return tracking != "ignored" and verdict != "BLOCKED" and advice != "drop" and status != "blocked"


def root_key(row):
    signature = (row.get("dup_signature") or "").strip()
    if signature:
        return "sig:" + signature
    return "loc:%s:%s:%s" % (
        (row.get("file") or "").strip(),
        (row.get("line") or "").strip(),
        (row.get("vulnerability_type") or "").strip(),
    )


def load_candidates(path):
    with path.open(encoding="utf-8", errors="replace") as handle:
        return list(csv.DictReader(handle))


def load_ledger(path):
    if not path.exists():
        return []
    with path.open(encoding="utf-8", errors="replace") as handle:
        return list(csv.DictReader(handle))


def write_ledger(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=LEDGER_FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in LEDGER_FIELDS})


def task_markdown(row, platform, phase):
    status = (row.get("status") or "").strip()
    poc = (row.get("poc_status") or "").strip()
    key = root_key(row)
    lines = [
        f"# Fastlane {row.get('id', '?')} - {row.get('vulnerability_type') or 'candidate'}",
        "",
        f"- Platform: {platform}",
        f"- Phase: {phase}",
        f"- Severity claim: {norm_sev(row.get('severity_claim'))}",
        f"- Candidate status: {status}",
        f"- PoC status: {poc or 'none'}",
        f"- Root key: `{key}`",
        f"- Location: `{(row.get('file') or '').strip()}:{(row.get('line') or '').strip()}`",
        f"- Review verdict: {(row.get('referee_verdict') or 'LEAD').strip()}",
        f"- Submission advice: {(row.get('submission_advice') or 'review').strip()}",
        f"- Program minimum: {(row.get('program_minimum') or 'unknown').strip()}",
        "",
        "## Finding",
        "",
        (row.get("summary") or "").strip() or "_missing summary_",
        "",
        "## Trigger",
        "",
        (row.get("trigger_flow") or "").strip() or "_missing trigger path_",
        "",
        "## Malicious input",
        "",
        (row.get("malicious_input_example") or "").strip() or "_missing input example_",
        "",
        "## Evidence boundary",
        "",
        (row.get("evidence_boundary") or "").strip() or "_missing evidence boundary_",
        "",
        "## Required before submission",
        "",
        "- Reproduce the impact on the target (pinned fork for deployed assets; isolated differential for logic).",
        "- Attach the exact command, passing baseline, and a patched run that fails.",
        "- Run the review gate and resolve every non-PoC blocker.",
        "- Map the impact to this program's payable impact class.",
        "- Generate a ready-to-paste report; submit manually; mark the ledger `submitted`.",
        "",
    ]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Claim live candidates for immediate PoC work.")
    parser.add_argument("--slug", required=True)
    parser.add_argument("--platform", default="immunefi")
    parser.add_argument("--phase", choices=("corpus", "full"), default="corpus")
    parser.add_argument("--candidates", action="append", default=None,
                        help="repeatable; default: candidates.corpus-*.csv for corpus phase, "
                             "else candidates.csv")
    parser.add_argument("--ledger", default=None)
    parser.add_argument("--out", default=None)
    parser.add_argument("--top", type=int, default=8)
    parser.add_argument("--json", action="store_true", help="emit machine-readable queue")
    args = parser.parse_args()

    base = Path("out") / args.slug
    if args.candidates:
        candidate_paths = [Path(path) for path in args.candidates]
    elif args.phase == "corpus":
        candidate_paths = sorted(base.glob("candidates.corpus-*.csv")) or [base / "candidates.csv"]
    else:
        candidate_paths = [base / "candidates.csv"]
    missing = [path for path in candidate_paths if not path.exists()]
    if missing:
        log("candidates not found: " + ", ".join(str(path) for path in missing))
        return 1

    ledger_path = Path(args.ledger) if args.ledger else base / "submission_ledger.csv"
    out_dir = Path(args.out) if args.out else base / "fastlane"

    rows = []
    for path in candidate_paths:
        rows.extend(load_candidates(path))
    if args.phase == "corpus":
        rows = [row for row in rows if "disclosed-findings-corpus" in (row.get("source_pipeline") or "")]
    unique = {}
    for row in rows:
        unique[(row.get("id") or "").strip() or root_key(row)] = row
    rows = list(unique.values())
    ledger = load_ledger(ledger_path)
    by_id = {row.get("id", ""): row for row in ledger if row.get("id")}
    by_key = {row.get("root_key", ""): row for row in ledger if row.get("root_key")}
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")

    claimed = []
    duplicates = []
    for row in rows:
        if not is_active(row):
            continue
        key = root_key(row)
        candidate_id = (row.get("id") or "").strip()
        if not candidate_id:
            continue
        existing = by_id.get(candidate_id)
        if existing is None and key in by_key:
            duplicates.append((candidate_id, by_key[key].get("id", "?")))
            continue
        if existing is None:
            existing = {field: "" for field in LEDGER_FIELDS}
            existing["id"] = candidate_id
            existing["root_key"] = key
            ledger.append(existing)
            by_id[candidate_id] = existing
            by_key[key] = existing
        existing.update({
            "severity": norm_sev(row.get("severity_claim")),
            "file": (row.get("file") or "").strip(),
            "line": (row.get("line") or "").strip(),
            "vulnerability_type": (row.get("vulnerability_type") or "").strip(),
            "candidate_status": (row.get("status") or "").strip(),
            "poc_status": (row.get("poc_status") or "").strip(),
            "review_verdict": (row.get("referee_verdict") or "").strip(),
            "submission_advice": (row.get("submission_advice") or "").strip(),
        })
        poc_backed = is_poc_backed(row.get("status"), row.get("poc_status"))
        current = existing.get("ledger_status", "")
        if current not in ("reported", "submitted", "duplicate", "blocked"):
            existing["ledger_status"] = "poc-ready" if poc_backed else "claimed"
        task_path = out_dir / f"{candidate_id}.task.md"
        if not poc_backed:
            task_path.parent.mkdir(parents=True, exist_ok=True)
            task_path.write_text(task_markdown(row, args.platform, args.phase), encoding="utf-8")
            existing["task_path"] = str(task_path)
        if poc_backed and not existing.get("notes"):
            existing["notes"] = "PoC-backed; run review gate and prepare report"
        claimed.append(existing)

    write_ledger(ledger_path, ledger)

    active_ledger = [
        row for row in ledger
        if row.get("ledger_status") not in ("submitted", "duplicate", "blocked")
    ]
    active_ledger.sort(key=lambda row: (
        0 if row.get("ledger_status") == "poc-ready" else 1,
        SEV_ORDER.get(norm_sev(row.get("severity")), 9),
        STATUS_ORDER.get(row.get("ledger_status", ""), 9),
        row.get("id", ""),
    ))

    out_dir.mkdir(parents=True, exist_ok=True)
    dashboard = [
        f"# Fastlane - {args.slug}",
        "",
        f"Platform: {args.platform}  |  Generated: {now}",
        "",
        "Work top-down. Ledger statuses: claimed -> verifying -> poc-ready -> reported -> submitted.",
        "Never submit the same root key twice.",
        "",
        "| Order | ID | Sev | Status | Location | Next |",
        "|---:|---|---|---|---|---|",
    ]
    for index, row in enumerate(active_ledger, 1):
        nxt = "write/attach PoC" if row.get("ledger_status") != "poc-ready" else "run gate + report"
        dashboard.append(
            "| %d | %s | %s | %s | `%s:%s` | %s |" % (
                index, row.get("id", ""), row.get("severity", ""),
                row.get("ledger_status", ""), row.get("file", ""), row.get("line", ""), nxt,
            )
        )
    dashboard.append("")
    (out_dir / "README.md").write_text("\n".join(dashboard) + "\n", encoding="utf-8")

    queue = active_ledger[: max(args.top, 1)]
    if args.json:
        print(json.dumps({
            "slug": args.slug,
            "phase": args.phase,
            "candidates": [str(path) for path in candidate_paths],
            "ledger": str(ledger_path),
            "queue": queue,
            "duplicates": duplicates,
        }, indent=2))
    else:
        log(
            "[fastlane] phase=%s claimed=%d queue=%d duplicates=%d -> %s"
            % (args.phase, len(claimed), len(active_ledger), len(duplicates), ledger_path)
        )
        for index, row in enumerate(queue, 1):
            print(
                "%d. %s %s [%s] %s:%s"
                % (
                    index, row.get("id", ""), row.get("severity", ""),
                    row.get("ledger_status", ""), row.get("file", ""), row.get("line", ""),
                )
            )
        for candidate_id, existing_id in duplicates:
            log(f"[fastlane] duplicate skipped: {candidate_id} -> {existing_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
