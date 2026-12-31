#!/usr/bin/env python3
"""Stream audit candidates into a claimed PoC queue and submission ledger.

Run this repeatedly while a hunter subagent appends to candidates.csv. New active
candidates are claimed by root-cause signature, given a task file, and ordered by
payout urgency. The ledger is the source of truth: once a root cause is claimed,
later candidates with the same signature are marked duplicate instead of being
verified again.

Examples:
  python3 skills/openaudit/scripts/fastlane.py --slug mytarget
  python3 skills/openaudit/scripts/fastlane.py --slug mytarget --phase corpus --platform cantina
  python3 skills/openaudit/scripts/fastlane.py --slug mytarget --phase full --platform immunefi --top 10
  python3 skills/openaudit/scripts/fastlane.py --slug mytarget --candidates out/mytarget/candidates.corpus-a.csv --candidates out/mytarget/candidates.corpus-b.csv
  python3 skills/openaudit/scripts/fastlane.py --slug mytarget --mark C-001=submitted --reference https://bugs.example/123
"""
from __future__ import annotations

import argparse
import contextlib
import csv
import io
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None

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
    "id", "root_key", "severity", "summary", "file", "line", "vulnerability_type",
    "candidate_status", "poc_status", "review_verdict", "gate_verdict", "gate_reasons",
    "submission_advice", "ledger_status", "task_path", "report_path", "claimed_at",
    "submitted_at", "updated_at", "reference", "notes", "corpus_context",
]
SUBMITTABLE_LEDGER_STATUSES = ("poc-ready", "reported")
POC_MARKERS = ("executable", "differential", "written", "passing", "verified", "poc", "tested")
CANDIDATE_FIELDS = [
    "id", "source_pipeline", "severity_claim", "vulnerability_type", "file", "line",
    "summary", "harm", "malicious_actor", "trigger_flow", "malicious_input_example",
    "exploitable", "status", "tracking", "dup_signature", "program_minimum",
    "evidence_boundary", "submission_advice", "dup_risk", "poc_status",
    "referee_verdict", "corpus_context",
]
LEDGER_STATUSES = ("claimed", "verifying", "poc-ready", "reported", "submitted", "duplicate", "blocked")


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


def novelty_priority(row):
    """Empty corpus_context + confirmed verdict/status is a novelty signal only.

    It only reorders PoC work; it never promotes a finding past the review gate.
    """
    corpus = (row.get("corpus_context") or "").strip()
    confirmed = (
        (row.get("review_verdict") or row.get("referee_verdict") or "").strip().upper() == "CONFIRMED"
        or (row.get("candidate_status") or row.get("status") or "").strip().lower().startswith("confirmed")
    )
    return 0 if (not corpus and confirmed) else 1


def root_key(row):
    signature = (row.get("dup_signature") or "").strip()
    if signature:
        return signature if signature.startswith("sig:") else "sig:" + signature
    return "loc:%s:%s:%s" % (
        (row.get("file") or "").strip(),
        (row.get("line") or "").strip(),
        (row.get("vulnerability_type") or "").strip(),
    )


def load_candidates(path):
    with path.open(encoding="utf-8", errors="replace") as handle:
        return list(csv.DictReader(handle))


def atomic_write(path, content, newline=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline=newline) as handle:
            handle.write(content)
        os.replace(tmp, path)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def acquire_lock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a+", encoding="utf-8")
    if fcntl is not None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
    return handle


def write_candidates(path, rows):
    fields = list(CANDIDATE_FIELDS)
    for row in rows:
        for key in row:
            if key and key not in fields:
                fields.append(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=fields)
    writer.writeheader()
    for row in rows:
        writer.writerow({key: row.get(key, "") for key in fields})
    atomic_write(path, buf.getvalue(), newline="")


def merge_candidates(path, rows):
    existing = load_candidates(path) if path.exists() else []
    by_id = {}
    by_root = {}
    for row in existing + rows:
        candidate_id = (row.get("id") or "").strip()
        key = root_key(row)
        target = by_id.get(candidate_id) if candidate_id else None
        if target is None:
            target = by_root.get(key)
        if target is None:
            target = dict(row)
            if candidate_id:
                by_id[candidate_id] = target
            by_root[key] = target
        else:
            target.update({
                k: v for k, v in row.items()
                if k != "id" and (v or "").strip()
            })
            if candidate_id and candidate_id not in by_id:
                by_id[candidate_id] = target
            by_root.setdefault(key, target)
    merged = list(by_root.values())
    write_candidates(path, merged)
    return len(merged)


def load_ledger(path):
    if not path.exists():
        return []
    with path.open(encoding="utf-8", errors="replace") as handle:
        return list(csv.DictReader(handle))


def write_ledger(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=LEDGER_FIELDS)
    writer.writeheader()
    for row in rows:
        writer.writerow({key: row.get(key, "") for key in LEDGER_FIELDS})
    atomic_write(path, buf.getvalue(), newline="")


def load_review_gate(path):
    if not path.exists():
        return {}
    gate = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            log(f"[fastlane] ignoring malformed review-gate row in {path}")
            continue
        candidate_id = (row.get("id") or "").strip()
        if not candidate_id:
            continue
        reasons = row.get("reasons") or []
        if isinstance(reasons, str):
            reasons = [reasons]
        gate[candidate_id] = {
            "verdict": (row.get("verdict") or "").strip().lower(),
            "reasons": "; ".join(str(reason) for reason in reasons)[:600],
        }
    return gate


def load_program_context(path, explicit):
    if not path.exists():
        if explicit:
            log(f"[fastlane] program record not found: {path}")
        return {}
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        log(f"[fastlane] ignoring unreadable program record {path}: {exc}")
        return {}
    deadlines = record.get("deadlines") or {}
    submission = record.get("submission") or {}
    return {
        "name": record.get("name") or record.get("slug") or "",
        "organization": record.get("organization") or "",
        "host_type": record.get("host_type") or "",
        "program_type": record.get("program_type") or "",
        "policy_url": record.get("policy_url") or "",
        "submission_route": submission.get("route") or "",
        "submission_method": submission.get("method") or "",
        "deadline": deadlines.get("closes") or deadlines.get("opens") or "",
        "status": record.get("status") or "",
    }


def next_action(row):
    gate = (row.get("gate_verdict") or "").strip()
    poc_backed = is_poc_backed(row.get("candidate_status"), row.get("poc_status"))
    if not poc_backed:
        return "write/attach PoC"
    if gate == "ready":
        return "submit manually, then mark submitted"
    if gate:
        return f"resolve review gate: {gate}"
    return "run review gate + report"


def write_submitted_handoff(base, ledger, generated_at):
    submitted = [r for r in ledger if r.get("ledger_status") == "submitted"]
    if not submitted:
        return None
    path = base / "handoff" / "submitted-findings.md"
    lines = [
        "# Submitted findings",
        "",
        f"Auto-generated by fastlane from `submission_ledger.csv` at {generated_at}.",
        "Do not submit the same root cause again. If a new candidate reaches the same",
        "root key, mark it `duplicate-of:<id>` and pivot; same file but a different",
        "root cause may continue.",
        "",
    ]
    for row in submitted:
        lines += [
            f"## {row.get('id', '?')} - {row.get('severity') or 'Unknown'} - "
            f"{row.get('vulnerability_type') or 'finding'}",
            "",
            f"- Location: `{row.get('file', '')}:{row.get('line', '')}`",
            f"- Root key: `{row.get('root_key', '')}`",
            f"- Submitted at: {row.get('submitted_at') or 'unknown'}",
            f"- Reference: {row.get('reference') or 'not recorded'}",
            f"- Summary: {row.get('summary') or row.get('notes') or '_not recorded_'}",
            "",
        ]
    atomic_write(path, "\n".join(lines).rstrip() + "\n")
    return path


def task_markdown(row, platform, phase, context=None):
    context = context or {}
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
    ]
    if context.get("name") or context.get("organization"):
        lines.append(
            f"- Tracked program: {context.get('name') or context.get('organization')} "
            f"({context.get('host_type') or 'host unknown'}, {context.get('program_type') or 'type unknown'})"
        )
    if context.get("policy_url"):
        lines.append(f"- Policy: {context['policy_url']}")
    if context.get("submission_route"):
        lines.append(f"- Submission route: {context['submission_route']}")
    if context.get("deadline"):
        lines.append(f"- Deadline: {context['deadline']}")
    lines += [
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
        "- Run the review gate and resolve every non-PoC blocker; only `ready` may be submitted.",
        "- Map the impact to this program's payable impact class and confirm platform rules (editability, KYC/safe harbor, allowed automation).",
        "- Generate a ready-to-paste report; submit manually; mark the ledger `submitted` with a reference.",
        "",
    ]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Claim live candidates for immediate PoC work.")
    parser.add_argument("--slug", required=True)
    parser.add_argument("--platform", default=None,
                        help="platform label (e.g. immunefi, cantina, code4rena); default: from tracker or unknown")
    parser.add_argument("--phase", choices=("corpus", "full"), default="corpus")
    parser.add_argument("--candidates", action="append", default=None,
                        help="repeatable; default: candidates.corpus-*.csv for corpus phase, "
                             "else candidates.csv")
    parser.add_argument("--merge", action="store_true",
                        help="merge loaded candidates into out/{slug}/candidates.csv (dedup by id/root)")
    parser.add_argument("--mark", action="append", default=[], metavar="ID=STATUS",
                        help="set an existing ledger row status; repeatable")
    parser.add_argument("--reference", default="", help="submission reference for --mark ID=submitted")
    parser.add_argument("--notes", default="", help="notes for --mark")
    parser.add_argument("--force", action="store_true",
                        help="override the PoC/review-gate guard when marking submitted (logs a warning)")
    parser.add_argument("--review", default=None,
                        help="review gate JSONL path (default: out/<slug>/review/review.jsonl)")
    parser.add_argument("--program-record", default=None,
                        help="program tracker record path (default: out/programs/<slug>.json)")
    parser.add_argument("--deadline", default=None, help="override race/program deadline for task files")
    parser.add_argument("--submission-route", default=None, help="override submission route for task files")
    parser.add_argument("--policy-url", default=None, help="override policy URL for task files")
    parser.add_argument("--ledger", default=None)
    parser.add_argument("--out", default=None)
    parser.add_argument("--top", type=int, default=8)
    parser.add_argument("--sort-by-novelty", action="store_true",
                        help="put confirmed findings with empty corpus_context first "
                             "(novelty signal only, not proof)")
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
    if missing and not args.mark:
        log("candidates not found: " + ", ".join(str(path) for path in missing))
        return 1
    candidate_paths = [path for path in candidate_paths if path.exists()]

    ledger_path = Path(args.ledger) if args.ledger else base / "submission_ledger.csv"
    out_dir = Path(args.out) if args.out else base / "fastlane"
    lock_handle = acquire_lock(ledger_path.with_name(ledger_path.name + ".lock"))
    _ = lock_handle  # held for process lifetime; released by the OS on exit

    review_path = Path(args.review) if args.review else base / "review" / "review.jsonl"
    gate_map = load_review_gate(review_path)
    if args.review and not review_path.exists():
        log(f"[fastlane] review gate file not found: {review_path}")
    program_path = Path(args.program_record) if args.program_record else Path("out") / "programs" / f"{args.slug}.json"
    context = load_program_context(program_path, explicit=bool(args.program_record))
    if args.deadline is not None:
        context["deadline"] = args.deadline
    if args.submission_route is not None:
        context["submission_route"] = args.submission_route
    if args.policy_url is not None:
        context["policy_url"] = args.policy_url
    platform = args.platform or (
        "unknown" if not context.get("host_type") else context["host_type"]
    )

    rows = []
    for path in candidate_paths:
        rows.extend(load_candidates(path))
    if args.phase == "corpus":
        rows = [row for row in rows if "disclosed-findings-corpus" in (row.get("source_pipeline") or "")]
    unique = {}
    id_conflicts = []
    missing_id_rows = 0
    for row in rows:
        candidate_id = (row.get("id") or "").strip()
        if not candidate_id:
            missing_id_rows += 1
            continue
        key = root_key(row)
        if candidate_id in unique:
            previous = unique[candidate_id]
            if root_key(previous) != key:
                id_conflicts.append({
                    "id": candidate_id,
                    "existing_root_key": root_key(previous),
                    "conflicting_root_key": key,
                })
                log(
                    f"[fastlane] id conflict skipped: {candidate_id} has both "
                    f"{root_key(previous)!r} and {key!r}"
                )
                continue
            merged = dict(previous)
            merged.update({k: v for k, v in row.items() if (v or "").strip()})
            unique[candidate_id] = merged
        else:
            unique[candidate_id] = row
    rows = list(unique.values())
    if missing_id_rows:
        log(f"[fastlane] skipped {missing_id_rows} row(s) without an id")
    if args.merge:
        merged_path = base / "candidates.csv"
        merged_count = merge_candidates(merged_path, rows)
        log(f"[fastlane] merged {len(rows)} rows into {merged_path} ({merged_count} unique)")

    ledger = load_ledger(ledger_path)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if args.mark:
        by_mark_id = {row.get("id", ""): row for row in ledger if row.get("id")}
        for mark in args.mark:
            candidate_id, _, status = mark.partition("=")
            candidate_id = candidate_id.strip()
            status = status.strip().lower()
            if status not in LEDGER_STATUSES:
                log(f"invalid ledger status {status!r}; choose from {', '.join(LEDGER_STATUSES)}")
                return 1
            existing = by_mark_id.get(candidate_id)
            if existing is None:
                log(f"ledger id not found: {candidate_id}")
                return 1
            gate = gate_map.get(candidate_id)
            if gate:
                existing["gate_verdict"] = gate["verdict"]
                existing["gate_reasons"] = gate["reasons"]
            if status == "submitted" and not args.force:
                blockers = []
                if not is_poc_backed(existing.get("candidate_status"), existing.get("poc_status")):
                    blockers.append("no PoC-backed evidence")
                if gate is None:
                    blockers.append(
                        f"no review-gate verdict in {review_path} (run review_gate.py first)"
                    )
                elif gate["verdict"] != "ready":
                    blockers.append(f"review gate verdict is {gate['verdict']!r}, not 'ready'")
                if blockers:
                    log(
                        f"[fastlane] refusing to mark {candidate_id} submitted: "
                        + "; ".join(blockers)
                        + " (use --force only for an explicit manual override)"
                    )
                    return 1
            if status == "submitted":
                existing["submitted_at"] = now
                if args.reference:
                    existing["reference"] = args.reference
                if args.force and (
                    not is_poc_backed(existing.get("candidate_status"), existing.get("poc_status"))
                    or not gate
                    or gate.get("verdict") != "ready"
                ):
                    log(f"[fastlane] WARNING: --force used for {candidate_id} submitted")
            existing["ledger_status"] = status
            existing["updated_at"] = now
            if args.notes:
                existing["notes"] = args.notes
            log(f"[fastlane] marked {candidate_id} -> {status}")
        write_ledger(ledger_path, ledger)
        write_submitted_handoff(base, ledger, now)
        if not candidate_paths:
            return 0

    by_id = {row.get("id", ""): row for row in ledger if row.get("id")}
    by_key = {row.get("root_key", ""): row for row in ledger if row.get("root_key")}

    claimed = []
    duplicates = []
    gate_filtered = []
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
        gate = gate_map.get(candidate_id)
        if existing is None:
            if gate and gate["verdict"] in ("duplicate", "known-issue"):
                gate_filtered.append((candidate_id, gate["verdict"]))
                log(f"[fastlane] review gate skipped {candidate_id}: {gate['verdict']}")
                continue
            existing = {field: "" for field in LEDGER_FIELDS}
            existing["id"] = candidate_id
            existing["root_key"] = key
            existing["claimed_at"] = now
            ledger.append(existing)
            by_id[candidate_id] = existing
            by_key[key] = existing
        existing.update({
            "severity": norm_sev(row.get("severity_claim")),
            "summary": (row.get("summary") or "").strip(),
            "file": (row.get("file") or "").strip(),
            "line": (row.get("line") or "").strip(),
            "vulnerability_type": (row.get("vulnerability_type") or "").strip(),
            "candidate_status": (row.get("status") or "").strip(),
            "poc_status": (row.get("poc_status") or "").strip(),
            "review_verdict": (row.get("referee_verdict") or "").strip(),
            "submission_advice": (row.get("submission_advice") or "").strip(),
            "corpus_context": (row.get("corpus_context") or "").strip(),
        })
        if gate:
            existing["gate_verdict"] = gate["verdict"]
            existing["gate_reasons"] = gate["reasons"]
        existing["updated_at"] = now
        if gate and gate["verdict"] in ("duplicate", "known-issue"):
            gate_filtered.append((candidate_id, gate["verdict"]))
            log(f"[fastlane] review gate skipped {candidate_id}: {gate['verdict']}")
            continue
        poc_backed = is_poc_backed(row.get("status"), row.get("poc_status"))
        current = existing.get("ledger_status", "")
        if current not in ("reported", "submitted", "duplicate", "blocked"):
            existing["ledger_status"] = "poc-ready" if poc_backed else "claimed"
        if not existing.get("claimed_at"):
            existing["claimed_at"] = now
        task_path = out_dir / f"{candidate_id}.task.md"
        if not poc_backed:
            atomic_write(
                task_path,
                task_markdown(row, platform, args.phase, context),
            )
            existing["task_path"] = str(task_path)
        if poc_backed and not existing.get("notes"):
            existing["notes"] = "PoC-backed; run review gate and prepare report"
        if current in ("", "claimed", "verifying") and existing.get("ledger_status") in ("claimed", "poc-ready"):
            claimed.append(existing)

    write_ledger(ledger_path, ledger)
    handoff_path = write_submitted_handoff(base, ledger, now)

    active_ledger = [
        row for row in ledger
        if row.get("ledger_status") not in ("submitted", "duplicate", "blocked")
        and row.get("gate_verdict") not in ("duplicate", "known-issue")
    ]
    if args.sort_by_novelty:
        # Novelty signal only (empty corpus_context + confirmed): reorders the
        # PoC queue, never bypasses gate_verdict or submission checks.
        active_ledger.sort(key=lambda row: (
            novelty_priority(row),
            SEV_ORDER.get(norm_sev(row.get("severity")), 9),
            0 if row.get("ledger_status") == "poc-ready" else 1,
            STATUS_ORDER.get(row.get("ledger_status", ""), 9),
            row.get("id", ""),
        ))
    else:
        active_ledger.sort(key=lambda row: (
            SEV_ORDER.get(norm_sev(row.get("severity")), 9),
            0 if row.get("ledger_status") == "poc-ready" else 1,
            STATUS_ORDER.get(row.get("ledger_status", ""), 9),
            row.get("id", ""),
        ))

    out_dir.mkdir(parents=True, exist_ok=True)
    dashboard = [
        f"# Fastlane - {args.slug}",
        "",
        f"Platform: {platform}  |  Generated: {now}",
        "",
        "Work top-down. Ledger statuses: claimed -> verifying -> poc-ready -> reported -> submitted.",
        "Never submit the same root key twice. A row is submit-ready only when PoC-backed AND review gate is `ready`.",
        "",
        "| Order | ID | Sev | Status | Gate | Location | Next |",
        "|---:|---|---|---|---|---|---|",
    ]
    for index, row in enumerate(active_ledger, 1):
        dashboard.append(
            "| %d | %s | %s | %s | %s | `%s:%s` | %s |" % (
                index, row.get("id", ""), row.get("severity", ""),
                row.get("ledger_status", ""), row.get("gate_verdict") or "-",
                row.get("file", ""), row.get("line", ""), next_action(row),
            )
        )
    dashboard.append("")
    atomic_write(out_dir / "README.md", "\n".join(dashboard) + "\n")

    queue = active_ledger[: max(args.top, 1)]
    if args.json:
        print(json.dumps({
            "slug": args.slug,
            "phase": args.phase,
            "platform": platform,
            "candidates": [str(path) for path in candidate_paths],
            "ledger": str(ledger_path),
            "queue": queue,
            "duplicates": duplicates,
            "gate_filtered": gate_filtered,
            "id_conflicts": id_conflicts,
            "missing_id_rows": missing_id_rows,
            "submitted_handoff": str(handoff_path) if handoff_path else None,
        }, indent=2))
    else:
        log(
            "[fastlane] phase=%s claimed=%d queue=%d duplicates=%d gate_filtered=%d -> %s"
            % (
                args.phase, len(claimed), len(active_ledger), len(duplicates),
                len(gate_filtered), ledger_path,
            )
        )
        for index, row in enumerate(queue, 1):
            print(
                "%d. %s %s [%s%s] %s:%s"
                % (
                    index, row.get("id", ""), row.get("severity", ""),
                    row.get("ledger_status", ""),
                    ("/gate=" + row["gate_verdict"]) if row.get("gate_verdict") else "",
                    row.get("file", ""), row.get("line", ""),
                )
            )
        for candidate_id, existing_id in duplicates:
            log(f"[fastlane] duplicate skipped: {candidate_id} -> {existing_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
