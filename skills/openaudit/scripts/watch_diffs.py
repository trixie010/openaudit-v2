#!/usr/bin/env python3
"""Watch tracked programs for new security-relevant source diffs.

Reads verified/active tracker records that have a local ``diff.repo`` and
``diff.base_ref`` (or fallback ``diff.base_commit``) plus ``diff.head_ref``,
compares them with ``diff_hunt.py``, and notifies on Telegram only when the
changed source surface/fingerprint is new.

State is stored at ``out/diff-watch/state.json`` so alerts are deduplicated.
No clone is created: point ``diff.repo`` at an existing local checkout. Use
``--fetch`` to update its remote refs before comparing.

Example cron entry (every 6 hours):
  python3 skills/openaudit/scripts/watch_diffs.py --fetch

Telegram configuration (env vars, never committed):
  export TELEGRAM_BOT_TOKEN=...
  export TELEGRAM_CHAT_ID=...
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from diff_hunt import GitError, build_preflight, render_markdown

DEFAULT_STATUSES = ("verified", "active", "running")


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def log(*args):
    print(*args, file=sys.stderr)


def atomic_write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load_state(path):
    if not path.exists():
        return {"schema_version": 1, "programs": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        log(f"[diff-watch] ignoring unreadable state {path}: {exc}")
        return {"schema_version": 1, "programs": {}}
    if not isinstance(data, dict) or not isinstance(data.get("programs"), dict):
        return {"schema_version": 1, "programs": {}}
    return data


def save_state(path, state):
    atomic_write(path, json.dumps(state, indent=2) + "\n")


def load_programs(store, statuses, slugs):
    programs = []
    root = Path(store)
    if not root.exists():
        return programs
    wanted_slugs = set(slugs or [])
    for path in sorted(root.glob("*.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            log(f"[diff-watch] skipping unreadable record {path}: {exc}")
            continue
        if not isinstance(record, dict) or not record.get("slug"):
            continue
        if wanted_slugs and record["slug"] not in wanted_slugs:
            continue
        if record.get("status") not in statuses:
            continue
        programs.append(record)
    return programs


def resolve_commit(repo, ref):
    proc = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", f"{ref}^{{commit}}"],
        capture_output=True, text=True,
    )
    if proc.returncode != 0:
        raise GitError(f"cannot resolve {ref!r} in {repo}: {proc.stderr.strip()}")
    return proc.stdout.strip()


def fetch_repo(repo):
    proc = subprocess.run(
        ["git", "-C", str(repo), "fetch", "--all", "--prune", "--quiet"],
        capture_output=True, text=True, timeout=120,
    )
    if proc.returncode != 0:
        raise GitError(f"git fetch failed in {repo}: {proc.stderr.strip()}")


def surface_fingerprint(data):
    payload = []
    for entry in data.get("files") or []:
        funcs = [
            (f.get("name"), f.get("signature"), f.get("change"))
            for f in entry.get("changed_functions") or []
        ]
        payload.append({
            "path": entry.get("path"),
            "status": entry.get("status"),
            "risk_tags": entry.get("risk_tags") or {},
            "functions": funcs,
            "changed_lines": entry.get("changed_lines") or {},
        })
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def build_alert_message(slug, data, preflight_path):
    files = data.get("files") or []
    funcs = sum(len(item.get("changed_functions") or []) for item in files)
    tags = sorted({tag for item in files for tag in (item.get("risk_tags") or {})})
    div = data.get("divergence") or {}
    head_only = div.get("head_only", 0)
    base_only = div.get("base_only", 0)
    if base_only and not head_only:
        direction = f"upstream ahead by {base_only} commit(s) - check for missing fixes"
    elif head_only and not base_only:
        direction = f"target ahead by {head_only} commit(s) - new target surface"
    else:
        direction = f"diverged: target +{head_only}, upstream +{base_only} commit(s)"
    top_files = ", ".join(item["path"] for item in files[:4])
    if len(files) > 4:
        top_files += f", +{len(files) - 4} more"
    lines = [
        f"[openaudit] {slug} - new target diff",
        f"{direction}",
        f"base {data['base']['label']} {data['base']['ref']} @ {data['base']['sha'][:10]} | "
        f"target {data['head']['label']} {data['head']['ref']} @ {data['head']['sha'][:10]}",
        f"changed: {len(files)} file(s), {funcs} function(s)",
        f"files: {top_files}",
        f"tags: {', '.join(tags) or 'none'}",
        f"preflight: {preflight_path}",
    ]
    return "\n".join(lines)


def send_telegram(api_base, token, chat_id, message):
    url = api_base.rstrip("/") + f"/bot{token}/sendMessage"
    body = urllib.parse.urlencode({
        "chat_id": chat_id,
        "text": message,
        "disable_web_page_preview": "true",
    }).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as response:
        raw = response.read().decode("utf-8", errors="replace")
        if response.status != 200:
            raise RuntimeError(f"Telegram HTTP {response.status}: {raw[:200]}")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Telegram returned non-JSON: {raw[:200]}") from exc
        if not payload.get("ok"):
            raise RuntimeError(f"Telegram API error: {raw[:300]}")


def check_program(record, args, state, token, chat_id, results):
    slug = record["slug"]
    diff = record.get("diff") or {}
    repo = diff.get("repo")
    if not repo:
        results["skipped"].append({"slug": slug, "reason": "no diff.repo configured"})
        return
    repo_path = Path(repo).expanduser()
    if not repo_path.exists():
        results["errors"].append({"slug": slug, "error": f"diff.repo not found: {repo_path}"})
        return
    base_ref = diff.get("base_ref") or diff.get("base_commit")
    head_ref = diff.get("head_ref") or "HEAD"
    if not base_ref:
        results["errors"].append({
            "slug": slug,
            "error": "no diff.base_ref or diff.base_commit configured",
        })
        return
    if args.fetch:
        try:
            fetch_repo(repo_path)
        except (GitError, subprocess.TimeoutExpired) as exc:
            log(f"[diff-watch] {slug}: fetch failed, using existing refs: {exc}")
    try:
        base_sha = resolve_commit(repo_path, base_ref)
        head_sha = resolve_commit(repo_path, head_ref)
    except GitError as exc:
        results["errors"].append({"slug": slug, "error": str(exc)})
        state["programs"].setdefault(slug, {})["last_error"] = str(exc)
        state["programs"][slug]["last_checked"] = now_iso()
        return
    scope_path = Path(args.out_root) / slug / "in-scope-files.txt"
    ns = SimpleNamespace(
        slug=slug,
        repo=str(repo_path),
        base=base_sha,
        head=head_sha,
        base_label=diff.get("upstream") or "upstream",
        head_label="target",
        in_scope_file=str(scope_path) if scope_path.exists() else None,
        extensions=".sol",
        blast_radius=False,
        max_refs=0,
    )
    try:
        data = build_preflight(ns)
    except (GitError, OSError) as exc:
        results["errors"].append({"slug": slug, "error": str(exc)})
        state["programs"].setdefault(slug, {})["last_error"] = str(exc)
        state["programs"][slug]["last_checked"] = now_iso()
        return
    data["base_label"] = diff.get("upstream") or "upstream"
    fingerprint = surface_fingerprint(data)
    entry = state["programs"].setdefault(slug, {})
    previous = dict(entry)
    entry.update({
        "base_ref": base_ref,
        "head_ref": head_ref,
        "base_commit": base_sha,
        "head_commit": head_sha,
        "fingerprint": fingerprint,
        "changed_files": len(data.get("files") or []),
        "changed_functions": sum(
            len(item.get("changed_functions") or []) for item in data.get("files") or []
        ),
        "last_checked": now_iso(),
        "last_error": "",
    })
    results["checked"] += 1
    if not data.get("files"):
        results["unchanged"].append({"slug": slug, "reason": "no changed source files"})
        return
    if previous.get("notified_fingerprint") == fingerprint and not args.force_notify:
        results["unchanged"].append({"slug": slug, "reason": "same source surface"})
        return

    preflight_md = Path(args.out_root) / slug / "diff-preflight.md"
    preflight_json = preflight_md.with_suffix(".json")
    preflight_md.parent.mkdir(parents=True, exist_ok=True)
    preflight_md.write_text(render_markdown(data), encoding="utf-8")
    preflight_json.write_text(json.dumps(data, indent=2), encoding="utf-8")
    message = build_alert_message(slug, data, preflight_md)
    results["messages"][slug] = message
    if args.dry_run:
        if not args.json:
            print(message)
        results["notified"].append({"slug": slug, "delivery": "dry-run"})
        return
    if token and chat_id:
        try:
            send_telegram(args.telegram_api_base, token, chat_id, message)
        except (urllib.error.URLError, RuntimeError, OSError) as exc:
            entry["last_error"] = f"telegram send failed: {exc}"
            results["errors"].append({"slug": slug, "error": entry["last_error"]})
            if not args.json:
                print(message)
            return
        entry["notified_fingerprint"] = fingerprint
        entry["notified_at"] = now_iso()
        entry["delivery"] = "telegram"
        results["notified"].append({"slug": slug, "delivery": "telegram"})
    else:
        entry["notified_fingerprint"] = fingerprint
        entry["notified_at"] = now_iso()
        entry["delivery"] = "stdout"
        results["notified"].append({"slug": slug, "delivery": "stdout"})
        if not args.json:
            print(message)
        log("[diff-watch] TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID not set; printed instead of sending")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--store", default="out/programs", help="tracker directory")
    parser.add_argument("--state", default="out/diff-watch/state.json")
    parser.add_argument("--out-root", default="out", help="workspace root for preflight/scope files")
    parser.add_argument("--status", action="append", choices=(
        "lead", "verified", "active", "running", "submitted", "triaged", "rejected", "stale",
    ), help="tracker status to watch; repeatable (default: verified, active, running)")
    parser.add_argument("--slug", action="append", help="watch only this slug; repeatable")
    parser.add_argument("--fetch", action="store_true", help="git fetch --all --prune before comparing")
    parser.add_argument("--dry-run", action="store_true", help="print alert but do not mark it delivered")
    parser.add_argument("--force-notify", action="store_true", help="notify even if fingerprint was already sent")
    parser.add_argument("--json", action="store_true", help="emit machine-readable summary")
    parser.add_argument("--telegram-api-base", default="https://api.telegram.org")
    args = parser.parse_args(argv)
    statuses = tuple(args.status) if args.status else DEFAULT_STATUSES
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    state_path = Path(args.state)
    state = load_state(state_path)
    results = {
        "checked": 0,
        "notified": [],
        "unchanged": [],
        "skipped": [],
        "errors": [],
        "messages": {},
    }
    programs = load_programs(args.store, statuses, args.slug)
    for record in programs:
        check_program(record, args, state, token, chat_id, results)
    save_state(state_path, state)
    if args.json:
        print(json.dumps(results, indent=2))
    else:
        log(
            "[diff-watch] checked=%d notified=%d unchanged=%d skipped=%d errors=%d"
            % (
                results["checked"], len(results["notified"]),
                len(results["unchanged"]), len(results["skipped"]), len(results["errors"]),
            )
        )
        for err in results["errors"]:
            log(f"[diff-watch] ERROR {err['slug']}: {err['error']}")
    return 1 if results["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
