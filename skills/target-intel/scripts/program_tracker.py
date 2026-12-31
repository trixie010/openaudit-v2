#!/usr/bin/env python3
"""Local tracker for self-hosted GitHub/email/portal bounty and VDP programs.

The tracker separates noisy discovery leads from verified programs. Records are
small JSON files under ``out/programs/<slug>.json`` (gitignored) so concurrent
updates to different programs do not overwrite each other. It never sends email,
submits reports, or scrapes directory dumps.

Typical flow:
  python3 program_tracker.py upsert --slug acme --name Acme \
    --host-type github --program-type cash-bounty \
    --policy-url https://github.com/acme/core/security/policy \
    --submission-route https://github.com/acme/core/security/advisories/new \
    --repo https://github.com/acme/core
  python3 program_tracker.py verify --slug acme --note "live policy checked"
  python3 program_tracker.py list --stale-days 30
  python3 program_tracker.py set-status --slug acme --status running

Feeds:
  - import-intel reads an existing out/{slug}/program-intel.json.
  - import-security-txt parses a local or fetched RFC 9116 file into a lead.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCHEMA_VERSION = 1
DEFAULT_STORE = Path("out") / "programs"

HOST_TYPES = ("github", "email", "portal", "self-hosted", "other")
PROGRAM_TYPES = ("cash-bounty", "vdp", "contest", "unknown")
STATUSES = (
    "lead", "verified", "active", "running", "submitted", "triaged",
    "rejected", "stale",
)
SUBMISSION_METHODS = ("github-advisory", "email", "web-form", "portal", "other")
CONFIDENCE = ("low", "medium", "high")
TRANSITIONS = {
    "lead": {"stale", "rejected"},
    "verified": {"active", "stale", "rejected"},
    "active": {"running", "submitted", "triaged", "stale", "rejected"},
    "running": {"active", "submitted", "stale", "rejected"},
    "submitted": {"triaged", "active", "stale", "rejected"},
    "triaged": {"active", "stale", "rejected"},
    "rejected": {"stale"},
    "stale": {"rejected"},
}


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_iso(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def slugify(value):
    slug = re.sub(r"[^a-z0-9]+", "-", (value or "").strip().lower()).strip("-")
    if not slug:
        raise ValueError("slug must contain letters or digits")
    return slug


def record_path(store, slug):
    return Path(store) / (slug + ".json")


def load_record(store, slug):
    path = record_path(store, slug)
    if not path.exists():
        raise FileNotFoundError(f"program record not found: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def save_record(store, record):
    path = record_path(store, record["slug"])
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(record, handle, indent=2, sort_keys=False)
            handle.write("\n")
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


def empty_record(slug):
    ts = now_iso()
    return {
        "schema_version": SCHEMA_VERSION,
        "slug": slug,
        "name": "",
        "organization": "",
        "host_type": "other",
        "program_type": "unknown",
        "status": "lead",
        "policy_url": "",
        "source_url": "",
        "submission": {
            "method": "other",
            "route": "",
            "requires_human": True,
            "notes": "",
        },
        "scopes": [],
        "scope_snapshots": [],
        "deadlines": {
            "opens": "",
            "closes": "",
            "response_hours": None,
        },
        "terms": {
            "kyc": None,
            "safe_harbor": "unknown",
            "disclosure": "",
        },
        "diff": {
            "repo": "",
            "upstream": "",
            "base_ref": "",
            "head_ref": "",
            "base_commit": "",
            "target_commit": "",
            "notes": "",
        },
        "payouts": {},
        "intel": {},
        "last_checked": "",
        "verified_at": "",
        "created_at": ts,
        "updated_at": ts,
        "confidence": "low",
        "notes": "",
        "history": [],
    }


def deep_merge(base, incoming):
    if isinstance(base, dict) and isinstance(incoming, dict):
        out = dict(base)
        for key, value in incoming.items():
            if key in out and isinstance(out[key], dict) and isinstance(value, dict):
                out[key] = deep_merge(out[key], value)
            else:
                out[key] = value
        return out
    return incoming


def add_history(record, event, note="", old_status=None, new_status=None):
    entry = {"ts": now_iso(), "event": event}
    if old_status is not None or new_status is not None:
        entry["from_status"] = old_status or ""
        entry["to_status"] = new_status or ""
    if note:
        entry["note"] = note
    record.setdefault("history", []).append(entry)


def infer_scope_kind(value):
    value = (value or "").strip()
    if re.fullmatch(r"0x[a-fA-F0-9]{40}", value):
        return "contract"
    if re.match(r"(?i)https?://github\.com/[\w.-]+/[\w.-]+", value) or value.endswith(".git"):
        return "repo"
    if re.match(r"(?i)https?://", value):
        return "url"
    if re.fullmatch(r"(?i)[a-z0-9.-]+\.[a-z]{2,}", value):
        return "domain"
    return "asset"


def normalize_scope(item):
    if isinstance(item, str):
        value = item.strip()
        return {
            "kind": infer_scope_kind(value), "value": value, "chain": "",
            "commit": "", "notes": "", "proxy_type": "",
            "implementation": "", "beacon": "", "label": "",
        }
    if not isinstance(item, dict) or not (item.get("value") or "").strip():
        return None
    value = item["value"].strip()
    return {
        "kind": (item.get("kind") or infer_scope_kind(value)).strip(),
        "value": value,
        "chain": (item.get("chain") or "").strip(),
        "commit": (item.get("commit") or "").strip(),
        "notes": (item.get("notes") or "").strip(),
        "proxy_type": (item.get("proxy_type") or "").strip(),
        "implementation": (item.get("implementation") or "").strip(),
        "beacon": (item.get("beacon") or "").strip(),
        "label": (item.get("label") or item.get("name") or "").strip(),
    }


def scope_key(item):
    key = (item["kind"], item["value"], item["chain"], item["commit"])
    return key


def merge_scopes(existing, incoming):
    out = []
    by_key = {}
    for raw in list(existing or []) + list(incoming or []):
        item = normalize_scope(raw)
        if not item:
            continue
        key = scope_key(item)
        if key in by_key:
            # Later imports may enrich proxy metadata without duplicating the scope.
            for field in ("proxy_type", "implementation", "beacon", "label", "notes"):
                if item.get(field):
                    by_key[key][field] = item[field]
            continue
        by_key[key] = item
        out.append(item)
    return out


def record_scope_snapshot(record, previous_scopes=None):
    """Persist the resulting scopes and report additions/removals separately."""
    current = merge_scopes([], record.get("scopes") or [])
    if previous_scopes is None:
        previous_scopes = []
    previous = merge_scopes([], previous_scopes)
    prev_map = {scope_key(item): item for item in previous}
    cur_map = {scope_key(item): item for item in current}
    added = [cur_map[k] for k in cur_map if k not in prev_map]
    removed = [prev_map[k] for k in prev_map if k not in cur_map]
    record["scopes"] = current
    snaps = record.setdefault("scope_snapshots", [])
    if not snaps or added or removed:
        snaps.append({
            "ts": now_iso(),
            "scopes": current,
            "added": added,
            "removed": removed,
        })
    for label, items in (("added", added), ("removed", removed)):
        if items:
            described = ", ".join(
                f"{item['kind']}:{item['value']}" for item in items
            )
            print(
                f"[tracker] {record.get('slug', '?')}: scopes {label}: {described}",
                file=sys.stderr,
            )
    return added, removed


def previous_scope_snapshot(record):
    snaps = record.get("scope_snapshots") or []
    if snaps and isinstance(snaps[-1], dict):
        return snaps[-1].get("scopes") or []
    return record.get("scopes") or []


def infer_submission_method(route):
    low = (route or "").lower()
    if low.startswith("mailto:") or re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", (route or "").strip()):
        return "email"
    if "github.com" in low and "security/advisories" in low:
        return "github-advisory"
    if "hackerone.com" in low or "bugcrowd.com" in low or "immunefi.com" in low or "cantina.xyz" in low:
        return "portal"
    if low.startswith("http"):
        return "web-form"
    return "other"


def validate_verifiable(record):
    missing = []
    if not (record.get("policy_url") or "").strip():
        missing.append("policy_url")
    submission = record.get("submission") or {}
    if not (submission.get("route") or "").strip():
        missing.append("submission.route")
    if not record.get("scopes"):
        missing.append("scopes")
    if record.get("program_type") == "unknown":
        missing.append("program_type (cash-bounty|vdp|contest)")
    if record.get("host_type") not in HOST_TYPES:
        missing.append("host_type")
    return missing


def mark_verified(record):
    missing = validate_verifiable(record)
    if missing:
        raise ValueError("cannot verify; missing: " + ", ".join(missing))
    ts = now_iso()
    old = record.get("status", "lead")
    record["status"] = "verified" if old in ("lead", "stale", "verified") else old
    record["verified_at"] = ts
    record["last_checked"] = ts
    if record.get("confidence") == "low":
        record["confidence"] = "medium"
    add_history(record, "verified", old_status=old, new_status=record["status"])
    return record


def record_age_days(record, reference=None):
    reference = reference or datetime.now(timezone.utc)
    stamp = parse_iso(record.get("last_checked") or record.get("verified_at") or record.get("created_at"))
    if stamp is None:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return max(0, (reference - stamp).total_seconds() / 86400.0)


def load_all(store):
    root = Path(store)
    if not root.exists():
        return []
    records = []
    for path in sorted(root.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"[tracker] skipping unreadable record {path}: {exc}", file=sys.stderr)
            continue
        if isinstance(data, dict) and data.get("slug"):
            records.append(data)
    return records


def record_from_args(args):
    incoming = {}
    if getattr(args, "record", None):
        incoming = json.loads(Path(args.record).read_text(encoding="utf-8"))
        if not isinstance(incoming, dict):
            raise ValueError("--record must contain a JSON object")
    field_map = {
        "name": "name",
        "organization": "organization",
        "host_type": "host_type",
        "program_type": "program_type",
        "status": "status",
        "policy_url": "policy_url",
        "source_url": "source_url",
        "confidence": "confidence",
        "notes": "notes",
    }
    for arg, dest in field_map.items():
        value = getattr(args, arg, None)
        if value is not None:
            incoming[dest] = value
    for arg in ("opens", "closes", "response_hours"):
        value = getattr(args, arg, None)
        if value is not None:
            incoming.setdefault("deadlines", {})[arg] = value
    if getattr(args, "kyc", None) is not None:
        incoming.setdefault("terms", {})["kyc"] = args.kyc
    if getattr(args, "safe_harbor", None) is not None:
        incoming.setdefault("terms", {})["safe_harbor"] = args.safe_harbor
    if getattr(args, "submission_route", None) is not None:
        sub = incoming.setdefault("submission", {})
        sub["route"] = args.submission_route
        if not sub.get("method") or sub.get("method") == "other":
            sub["method"] = infer_submission_method(args.submission_route)
    if getattr(args, "submission_method", None) is not None:
        incoming.setdefault("submission", {})["method"] = args.submission_method
    if getattr(args, "submission_notes", None) is not None:
        incoming.setdefault("submission", {})["notes"] = args.submission_notes
    if getattr(args, "diff_repo", None) is not None:
        incoming.setdefault("diff", {})["repo"] = args.diff_repo
    if getattr(args, "upstream", None) is not None:
        incoming.setdefault("diff", {})["upstream"] = args.upstream
    if getattr(args, "base_ref", None) is not None:
        incoming.setdefault("diff", {})["base_ref"] = args.base_ref
    if getattr(args, "head_ref", None) is not None:
        incoming.setdefault("diff", {})["head_ref"] = args.head_ref
    if getattr(args, "base_commit", None) is not None:
        incoming.setdefault("diff", {})["base_commit"] = args.base_commit
    if getattr(args, "target_commit", None) is not None:
        incoming.setdefault("diff", {})["target_commit"] = args.target_commit
    if getattr(args, "diff_notes", None) is not None:
        incoming.setdefault("diff", {})["notes"] = args.diff_notes
    scopes = []
    for value in getattr(args, "repo", None) or []:
        scopes.append({"kind": "repo", "value": value.strip()})
    for value in getattr(args, "scope", None) or []:
        scopes.append({"value": value.strip()})
    if scopes:
        incoming.setdefault("scopes", [])
        incoming["scopes"] = merge_scopes(incoming["scopes"], scopes)
    return incoming


def cmd_upsert(args):
    slug = slugify(args.slug)
    incoming = record_from_args(args)
    incoming["slug"] = slug
    path = record_path(args.store, slug)
    existed = path.exists()
    record = load_record(args.store, slug) if existed else empty_record(slug)
    previous_scopes = previous_scope_snapshot(record) if existed else []
    old_status = record.get("status", "lead")
    existing_scopes = record.get("scopes", [])
    record = deep_merge(record, incoming)
    if args.clear_scopes:
        record["scopes"] = merge_scopes([], incoming.get("scopes", []))
    else:
        record["scopes"] = merge_scopes(existing_scopes, incoming.get("scopes", []))
    record["slug"] = slug
    record_scope_snapshot(record, previous_scopes)
    if "host_type" in incoming and incoming["host_type"] not in HOST_TYPES:
        raise ValueError("invalid host_type: " + str(incoming["host_type"]))
    if "program_type" in incoming and incoming["program_type"] not in PROGRAM_TYPES:
        raise ValueError("invalid program_type: " + str(incoming["program_type"]))
    if "status" in incoming and incoming["status"] not in STATUSES:
        raise ValueError("invalid status: " + str(incoming["status"]))
    if record.get("status") == "verified" and old_status != "verified":
        missing = validate_verifiable(record)
        if missing:
            raise ValueError("verified status requires: " + ", ".join(missing))
        record["verified_at"] = record.get("verified_at") or now_iso()
        record["last_checked"] = record.get("last_checked") or now_iso()
    add_history(
        record, "upsert" if existed else "created",
        note=args.note or "",
        old_status=old_status if existed else None,
        new_status=record.get("status"),
    )
    record["updated_at"] = now_iso()
    save_record(args.store, record)
    print(json.dumps(record, indent=2))
    return 0


def cmd_verify(args):
    slug = slugify(args.slug)
    record = load_record(args.store, slug)
    try:
        mark_verified(record)
    except ValueError as exc:
        print(f"[tracker] {exc}", file=sys.stderr)
        return 1
    if args.note:
        record["history"][-1]["note"] = args.note
    record["updated_at"] = now_iso()
    save_record(args.store, record)
    print(json.dumps(record, indent=2))
    return 0


def cmd_set_status(args):
    slug = slugify(args.slug)
    record = load_record(args.store, slug)
    old = record.get("status", "lead")
    new = args.status
    if new == "verified":
        print("[tracker] use `verify` (not set-status) to mark a program verified", file=sys.stderr)
        return 1
    if new == old:
        print(json.dumps(record, indent=2))
        return 0
    if new not in TRANSITIONS.get(old, set()):
        allowed = ", ".join(sorted(TRANSITIONS.get(old, set()))) or "none"
        print(f"[tracker] invalid transition {old} -> {new}; allowed: {allowed}", file=sys.stderr)
        return 1
    record["status"] = new
    add_history(record, "status", note=args.note or "", old_status=old, new_status=new)
    record["updated_at"] = now_iso()
    save_record(args.store, record)
    print(json.dumps(record, indent=2))
    return 0


def cmd_show(args):
    record = load_record(args.store, slugify(args.slug))
    print(json.dumps(record, indent=2))
    return 0


def cmd_list(args):
    records = load_all(args.store)
    if args.status:
        records = [r for r in records if r.get("status") in set(args.status)]
    if args.host_type:
        records = [r for r in records if r.get("host_type") in set(args.host_type)]
    if args.program_type:
        records = [r for r in records if r.get("program_type") in set(args.program_type)]
    rows = []
    for rec in records:
        age = record_age_days(rec)
        stale = rec.get("status") == "stale" or (
            age is not None and age >= args.stale_days and rec.get("status") not in ("submitted", "triaged", "rejected")
        )
        if args.stale and not stale:
            continue
        if args.needs_verification and rec.get("status") not in ("lead", "stale"):
            continue
        rows.append((rec, age, stale))
    rows.sort(key=lambda item: item[0].get("slug", ""))
    if args.json:
        payload = []
        for rec, age, stale in rows:
            item = dict(rec)
            item["age_days"] = round(age, 1) if age is not None else None
            item["is_stale"] = stale
            payload.append(item)
        print(json.dumps(payload, indent=2))
        return 0
    if not rows:
        print("no programs")
        return 0
    print(f"{'SLUG':<28} {'HOST':<12} {'TYPE':<13} {'STATUS':<10} {'CHECKED':<12} {'SCOPES':<6} {'STALE'}")
    for rec, age, stale in rows:
        checked = (rec.get("last_checked") or rec.get("verified_at") or "")[:10] or "-"
        print(
            f"{rec.get('slug', ''):<28} {rec.get('host_type', ''):<12} "
            f"{rec.get('program_type', ''):<13} {rec.get('status', ''):<10} "
            f"{checked:<12} {len(rec.get('scopes') or []):<6} {'yes' if stale else 'no'}"
        )
    return 0


def cmd_import_intel(args):
    slug = slugify(args.slug)
    intel_path = Path(args.intel or (Path("out") / slug / "program-intel.json"))
    if not intel_path.exists():
        print(f"[tracker] intel file not found: {intel_path}", file=sys.stderr)
        return 1
    intel = json.loads(intel_path.read_text(encoding="utf-8"))
    path = record_path(args.store, slug)
    existed = path.exists()
    record = load_record(args.store, slug) if existed else empty_record(slug)
    previous_scopes = previous_scope_snapshot(record) if existed else []
    old_status = record.get("status", "lead")
    if args.name:
        record["name"] = args.name
    if args.organization:
        record["organization"] = args.organization
    if args.host_type:
        record["host_type"] = args.host_type
    if args.program_type:
        record["program_type"] = args.program_type
    if args.source_url:
        record["source_url"] = args.source_url
    if args.policy_url:
        record["policy_url"] = args.policy_url
    if args.submission_route:
        record["submission"]["route"] = args.submission_route
        record["submission"]["method"] = args.submission_method or infer_submission_method(args.submission_route)
    elif args.submission_method:
        record["submission"]["method"] = args.submission_method
    if args.note:
        record["notes"] = args.note
    scopes = []
    for repo in intel.get("repos") or []:
        scopes.append({"kind": "repo", "value": repo})
    for address in intel.get("addresses") or []:
        scopes.append({"kind": "contract", "value": address})
    if args.scope:
        scopes.extend({"value": value} for value in args.scope)
    if getattr(args, "replace_scopes", False):
        record["scopes"] = merge_scopes([], scopes)
    else:
        record["scopes"] = merge_scopes(record.get("scopes", []), scopes)
    record_scope_snapshot(record, previous_scopes)
    if intel.get("payouts"):
        record["payouts"] = intel["payouts"]
    summary = {
        "intel_path": str(intel_path),
        "score": intel.get("score"),
        "tier": intel.get("tier"),
        "max_payout": intel.get("max_payout"),
        "tvl": intel.get("tvl"),
        "kyc": intel.get("kyc"),
        "response_hours": intel.get("response_hours"),
        "chains": intel.get("chains") or [],
        "high_value_impacts": intel.get("high_value_impacts") or [],
        "out_of_scope": intel.get("out_of_scope") or [],
        "red_flags": intel.get("red_flags") or [],
    }
    record["intel"] = deep_merge(record.get("intel") or {}, summary)
    if intel.get("kyc") is not None:
        record["terms"]["kyc"] = bool(intel["kyc"])
    if intel.get("response_hours") is not None:
        record["deadlines"]["response_hours"] = intel["response_hours"]
    for repo in intel.get("repos") or []:
        record["source_url"] = record.get("source_url") or repo
    add_history(record, "import-intel", note=str(intel_path),
                old_status=old_status if existed else None, new_status=record["status"])
    record["updated_at"] = now_iso()
    save_record(args.store, record)
    print(json.dumps(record, indent=2))
    return 0


def parse_security_txt(text):
    fields = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip().lower()
        value = value.strip()
        if key and value:
            fields.setdefault(key, []).append(value)
    return fields


def fetch_text(url):
    req = urllib.request.Request(url, headers={"User-Agent": "openaudit-program-tracker/0.1"})
    with urllib.request.urlopen(req, timeout=15) as response:
        return response.read().decode("utf-8", errors="replace")


def cmd_import_security_txt(args):
    if bool(args.url) == bool(args.file):
        print("[tracker] provide exactly one of --url or --file", file=sys.stderr)
        return 1
    source_url = args.source_url or args.url or ""
    try:
        text = Path(args.file).read_text(encoding="utf-8", errors="replace") if args.file else fetch_text(args.url)
    except Exception as exc:  # noqa: BLE001 - network/parse error reported to operator
        print(f"[tracker] failed to read security.txt: {exc}", file=sys.stderr)
        return 1
    fields = parse_security_txt(text)
    contacts = fields.get("contact", [])
    policies = fields.get("policy", [])
    route = ""
    for contact in contacts:
        if contact.lower().startswith("mailto:") or "@" in contact:
            route = contact
            break
    if not route and contacts:
        route = contacts[0]
    policy_url = policies[0] if policies else ""
    host_type = "other"
    if route.lower().startswith("mailto:") or ("@" in route and "://" not in route):
        host_type = "email"
    elif "github.com" in route.lower():
        host_type = "github"
    elif policy_url or source_url:
        host_type = "self-hosted"
    slug = slugify(args.slug)
    path = record_path(args.store, slug)
    existed = path.exists()
    record = load_record(args.store, slug) if existed else empty_record(slug)
    previous_scopes = previous_scope_snapshot(record) if existed else []
    old_status = record.get("status", "lead")
    record["name"] = args.name or record.get("name") or slug
    record["organization"] = args.organization or record.get("organization") or ""
    record["host_type"] = args.host_type or host_type
    record["program_type"] = args.program_type or "unknown"
    if args.program_type and args.program_type != "unknown":
        record["program_type"] = args.program_type
    record["source_url"] = source_url or record.get("source_url", "")
    record["policy_url"] = policy_url or record.get("policy_url", "")
    if route:
        record["submission"]["route"] = route
        record["submission"]["method"] = infer_submission_method(route)
    record["submission"]["requires_human"] = True
    record["scopes"] = merge_scopes(record.get("scopes", []), args.scope or [])
    if args.repo:
        record["scopes"] = merge_scopes(record["scopes"], [
            {"kind": "repo", "value": value} for value in args.repo
        ])
    record_scope_snapshot(record, previous_scopes)
    expires = (fields.get("expires") or [""])[0]
    discovery = {
        "security_txt": {key: values for key, values in fields.items()},
        "expires": expires,
    }
    warnings = []
    exp_dt = parse_iso(expires)
    if exp_dt and exp_dt < datetime.now(timezone.utc):
        warnings.append("security.txt is expired")
    if not route:
        warnings.append("no Contact field found")
    if not policy_url:
        warnings.append("no Policy field found")
    if not args.program_type or args.program_type == "unknown":
        warnings.append("program type unknown: verify whether it pays cash or is VDP-only")
    discovery["warnings"] = warnings
    record["discovery"] = discovery
    if args.note:
        record["notes"] = args.note
    add_history(record, "import-security-txt", note=source_url,
                old_status=old_status if existed else None, new_status=record["status"])
    record["updated_at"] = now_iso()
    save_record(args.store, record)
    print(json.dumps(record, indent=2))
    for warning in warnings:
        print(f"[tracker] warning: {warning}", file=sys.stderr)
    return 0


def add_common(parser, with_store=True):
    if with_store:
        parser.add_argument("--store", default=argparse.SUPPRESS,
                            help="tracker directory (default: out/programs)")
    return parser


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--store", default=str(DEFAULT_STORE),
                        help="tracker directory (default: out/programs)")
    sub = parser.add_subparsers(dest="command", required=True)

    upsert = add_common(sub.add_parser("upsert", help="create or update a program record"))
    upsert.add_argument("--slug", required=True)
    upsert.add_argument("--record", help="JSON object to merge into the record")
    upsert.add_argument("--name")
    upsert.add_argument("--organization")
    upsert.add_argument("--host-type", choices=HOST_TYPES)
    upsert.add_argument("--program-type", choices=PROGRAM_TYPES)
    upsert.add_argument("--status", choices=STATUSES)
    upsert.add_argument("--policy-url")
    upsert.add_argument("--source-url")
    upsert.add_argument("--confidence", choices=CONFIDENCE)
    upsert.add_argument("--notes")
    upsert.add_argument("--submission-route")
    upsert.add_argument("--submission-method", choices=SUBMISSION_METHODS)
    upsert.add_argument("--submission-notes")
    upsert.add_argument("--repo", action="append", help="repeatable; adds a repo scope")
    upsert.add_argument("--scope", action="append", help="repeatable; adds a scope (kind inferred)")
    upsert.add_argument("--clear-scopes", action="store_true",
                        help="replace existing scopes with scopes supplied in this call")
    upsert.add_argument("--opens", help="program/contest opens timestamp")
    upsert.add_argument("--closes", help="program/contest closes timestamp")
    upsert.add_argument("--response-hours", type=int)
    kyc = upsert.add_mutually_exclusive_group()
    kyc.add_argument("--kyc", dest="kyc", action="store_true", default=None)
    kyc.add_argument("--no-kyc", dest="kyc", action="store_false")
    upsert.add_argument("--safe-harbor")
    upsert.add_argument("--diff-repo", help="local git repo path watched by watch_diffs.py")
    upsert.add_argument("--upstream", help="upstream repo URL/path for reference")
    upsert.add_argument("--base-ref", help="moving base/upstream ref, e.g. upstream/main")
    upsert.add_argument("--head-ref", help="target ref, e.g. HEAD or origin/main")
    upsert.add_argument("--base-commit")
    upsert.add_argument("--target-commit")
    upsert.add_argument("--diff-notes")
    upsert.add_argument("--note", help="history note for this update")
    upsert.set_defaults(func=cmd_upsert)

    verify = add_common(sub.add_parser("verify", help="validate required fields and refresh last_checked"))
    verify.add_argument("--slug", required=True)
    verify.add_argument("--note", default="")
    verify.set_defaults(func=cmd_verify)

    status = add_common(sub.add_parser("set-status", help="advance a program through the lifecycle"))
    status.add_argument("--slug", required=True)
    status.add_argument("--status", required=True, choices=STATUSES)
    status.add_argument("--note", default="")
    status.set_defaults(func=cmd_set_status)

    show = add_common(sub.add_parser("show", help="print one program record"))
    show.add_argument("--slug", required=True)
    show.set_defaults(func=cmd_show)

    listing = add_common(sub.add_parser("list", help="list programs and staleness"))
    listing.add_argument("--status", action="append", choices=STATUSES)
    listing.add_argument("--host-type", action="append", choices=HOST_TYPES)
    listing.add_argument("--program-type", action="append", choices=PROGRAM_TYPES)
    listing.add_argument("--stale", action="store_true", help="only stale or unverified-past-threshold programs")
    listing.add_argument("--needs-verification", action="store_true", help="only lead/stale records")
    listing.add_argument("--stale-days", type=int, default=30)
    listing.add_argument("--json", action="store_true")
    listing.set_defaults(func=cmd_list)

    import_intel = add_common(sub.add_parser("import-intel", help="merge program-intel.json into a tracker record"))
    import_intel.add_argument("--slug", required=True)
    import_intel.add_argument("--intel", help="path to program-intel.json (default: out/<slug>/program-intel.json)")
    import_intel.add_argument("--name")
    import_intel.add_argument("--organization")
    import_intel.add_argument("--host-type", choices=HOST_TYPES)
    import_intel.add_argument("--program-type", choices=PROGRAM_TYPES)
    import_intel.add_argument("--policy-url")
    import_intel.add_argument("--source-url")
    import_intel.add_argument("--submission-route")
    import_intel.add_argument("--submission-method", choices=SUBMISSION_METHODS)
    import_intel.add_argument("--scope", action="append")
    import_intel.add_argument("--replace-scopes", action="store_true",
                              help="replace existing scopes with the scopes from this intel import")
    import_intel.add_argument("--note")
    import_intel.set_defaults(func=cmd_import_intel)

    sec = add_common(sub.add_parser("import-security-txt", help="parse RFC 9116 security.txt into a lead record"))
    sec.add_argument("--slug", required=True)
    sec.add_argument("--url")
    sec.add_argument("--file")
    sec.add_argument("--name")
    sec.add_argument("--organization")
    sec.add_argument("--host-type", choices=HOST_TYPES)
    sec.add_argument("--program-type", choices=PROGRAM_TYPES, default="unknown")
    sec.add_argument("--source-url")
    sec.add_argument("--repo", action="append")
    sec.add_argument("--scope", action="append")
    sec.add_argument("--note")
    sec.set_defaults(func=cmd_import_security_txt)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        print(f"[tracker] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
