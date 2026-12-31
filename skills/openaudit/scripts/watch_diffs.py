#!/usr/bin/env python3
"""Watch tracked programs for new security-relevant source diffs.

Local mode reads verified/active tracker records that have a local ``diff.repo``
and ``diff.base_ref`` (or fallback ``diff.base_commit``) plus ``diff.head_ref``,
compares them with ``diff_hunt.py``, and notifies on Telegram only when the
changed source surface/fingerprint is new.

Cloud mode (``--watchlist watchlist.json``) reads a committed watchlist, clones
each external repository into a temporary directory outside the workspace, and
watches new commits on each configured branch. No target clone is stored in
OpenAudit.

State is stored at ``out/diff-watch/state.json`` so alerts are deduplicated.

Telegram configuration (env vars, never committed):
  export TELEGRAM_BOT_TOKEN=...
  export TELEGRAM_CHAT_ID=...
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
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
        return {"schema_version": 1, "programs": {}, "pending": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        log(f"[diff-watch] ignoring unreadable state {path}: {exc}")
        return {"schema_version": 1, "programs": {}, "pending": []}
    if not isinstance(data, dict) or not isinstance(data.get("programs"), dict):
        return {"schema_version": 1, "programs": {}, "pending": []}
    if not isinstance(data.get("pending"), list):
        data["pending"] = []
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


def load_watchlist(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    programs = data.get("programs") if isinstance(data, dict) else data
    if not isinstance(programs, list):
        raise ValueError("watchlist must contain a programs list")
    return programs


def expand_watchlist(programs, statuses, slugs):
    wanted = set(slugs or [])
    watches = []
    seen_ids = set()
    for program in programs:
        if not isinstance(program, dict):
            continue
        program_slug = (program.get("slug") or "").strip()
        if not program_slug:
            continue
        if program.get("status", "active") not in statuses:
            continue
        for repo in program.get("diff_repos") or []:
            if not isinstance(repo, dict):
                continue
            repo_url = (repo.get("repo") or repo.get("url") or "").strip()
            if not repo_url:
                continue
            branch = (repo.get("branch") or "main").strip()
            default_id = program_slug + "-" + repo_url.rstrip("/").rsplit("/", 1)[-1]
            watch_id = (repo.get("id") or default_id).strip().removesuffix(".git")
            if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", watch_id):
                raise ValueError(f"invalid watch id {watch_id!r}")
            if watch_id in seen_ids:
                raise ValueError(f"duplicate watch id {watch_id!r}")
            seen_ids.add(watch_id)
            if wanted and watch_id not in wanted and program_slug not in wanted:
                continue
            paths = [str(p).strip() for p in (repo.get("paths") or []) if str(p).strip()]
            watches.append({
                "id": watch_id,
                "program": program_slug,
                "name": (program.get("name") or program_slug).strip(),
                "repo": repo_url,
                "branch": branch,
                "extensions": (repo.get("extensions") or ".sol").strip(),
                "paths": paths,
            })
    return watches


def clone_watch_repo(repo_url, branch, dest, timeout=240):
    env = dict(os.environ)
    env.setdefault("GIT_TERMINAL_PROMPT", "0")
    cmd = [
        "git", "clone", "--quiet", "--filter=blob:none", "--no-checkout",
        "--single-branch", "--branch", branch, "--depth=200",
        repo_url, str(dest),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise GitError(f"git clone timed out for {repo_url}@{branch}") from exc
    if proc.returncode != 0:
        detail = proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else "unknown error"
        raise GitError(f"git clone failed for {repo_url}@{branch}: {detail[:300]}")


def fetch_commit(repo, commit, timeout=120):
    env = dict(os.environ)
    env.setdefault("GIT_TERMINAL_PROMPT", "0")
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), "fetch", "--quiet", "--depth=1", "origin", commit],
            capture_output=True, text=True, env=env, timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise GitError(f"git fetch timed out for {commit[:10]}") from exc
    if proc.returncode != 0:
        detail = proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else "unknown error"
        raise GitError(f"git fetch failed for {commit[:10]}: {detail[:300]}")


def resolve_remote_head(repo, branch):
    for ref in (f"refs/remotes/origin/{branch}", "HEAD"):
        try:
            return resolve_commit(repo, ref)
        except GitError:
            continue
    raise GitError(f"cannot resolve remote branch {branch!r} in {repo}")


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


def send_telegram_with_retry(send_fn, api_base, token, chat_id, message,
                             max_attempts=4, retry_delay=0.5, sleep=time.sleep):
    """Send one Telegram alert, retrying immediately on the first failure.

    The first retry has zero delay; later retries use bounded exponential
    backoff. If every attempt fails, the last error is raised so the caller can
    keep the alert in the pending queue for the next scheduled run.
    """
    attempts = max(1, int(max_attempts))
    last_exc = None
    for attempt in range(1, attempts + 1):
        try:
            send_fn(api_base, token, chat_id, message)
            return attempt
        except (urllib.error.URLError, RuntimeError, OSError, TimeoutError) as exc:
            last_exc = exc
            if attempt >= attempts:
                break
            delay = 0.0 if attempt == 1 else max(0.0, float(retry_delay)) * (2 ** (attempt - 2))
            if delay > 0:
                sleep(delay)
    assert last_exc is not None
    raise last_exc


def pending_alerts(state):
    pending = state.get("pending")
    if not isinstance(pending, list):
        pending = []
        state["pending"] = pending
    return pending


def enqueue_pending(state, alert):
    pending = pending_alerts(state)
    for item in pending:
        if isinstance(item, dict) and item.get("id") == alert.get("id"):
            return False
    pending.append(alert)
    return True


def persist_state(args, state):
    if getattr(args, "dry_run", False):
        return
    state_path = getattr(args, "state", None)
    if not state_path:
        return
    save_state(Path(state_path), state)


def _delivery_error_message(exc):
    return f"telegram send failed: {exc}"


def deliver_pending(state, args, token, chat_id, send_fn, on_delivered,
                    results, only_ids=None, on_failed=None):
    """Attempt pending Telegram alerts in order and keep failures queued.

    Callbacks update the watcher-specific state and build result entries.
    Returns the list of newly delivered alert dicts.
    """
    if getattr(args, "dry_run", False):
        return []
    pending = pending_alerts(state)
    remaining = []
    delivered = []
    for alert in pending:
        if not isinstance(alert, dict):
            continue
        if only_ids is not None and alert.get("id") not in only_ids:
            remaining.append(alert)
            continue
        message = alert.get("message") or ""
        transport = alert.get("transport") or "telegram"
        slug = alert.get("slug") or alert.get("key") or "?"
        try:
            if transport == "telegram":
                if not (token and chat_id):
                    raise RuntimeError("telegram credentials missing; pending alert not delivered")
                attempts = send_telegram_with_retry(
                    send_fn,
                    args.telegram_api_base,
                    token,
                    chat_id,
                    message,
                    max_attempts=getattr(args, "telegram_max_attempts", 4),
                    retry_delay=getattr(args, "telegram_retry_delay", 0.5),
                )
                delivery = "telegram"
            else:
                attempts = 1
                delivery = "stdout"
                if not getattr(args, "json", False):
                    print(message)
        except (urllib.error.URLError, RuntimeError, OSError, TimeoutError) as exc:
            error = _delivery_error_message(exc)
            alert["attempts"] = int(alert.get("attempts") or 0) + max(
                1, int(getattr(args, "telegram_max_attempts", 1))
            )
            alert["last_error"] = error
            alert["last_attempt_at"] = now_iso()
            remaining.append(alert)
            if on_failed is not None:
                on_failed(alert, error)
            results["errors"].append({"slug": slug, "error": error})
            continue
        alert["attempts"] = int(alert.get("attempts") or 0) + attempts
        alert["last_error"] = ""
        alert["delivered_at"] = now_iso()
        if on_delivered is not None:
            item = on_delivered(alert, delivery)
            if item is not None:
                key = alert.get("result_key")
                if key == "alerts":
                    results["alerts"].append(item)
                else:
                    results["notified"].append(item)
        delivered.append(alert)
    state["pending"] = remaining
    return delivered


def build_cloud_alert_message(watch, data, preflight_path):
    files = data.get("files") or []
    funcs = sum(len(item.get("changed_functions") or []) for item in files)
    tags = sorted({tag for item in files for tag in (item.get("risk_tags") or {})})
    div = data.get("divergence") or {}
    top_files = ", ".join(item["path"] for item in files[:4])
    if len(files) > 4:
        top_files += f", +{len(files) - 4} more"
    lines = [
        f"[openaudit] {watch['name']} ({watch['id']}) - new source changes",
        f"{watch['repo']} @ {watch['branch']}",
        f"{data['base']['sha'][:10]} -> {data['head']['sha'][:10]} "
        f"({div.get('head_only', 0)} new commit(s))",
    ]
    commits = div.get("head_only_commits") or []
    if commits:
        lines.append("commits:")
        lines += [f"  - {commit}" for commit in commits[:5]]
        if len(commits) > 5:
            lines.append(f"  - ... +{len(commits) - 5} more")
    lines += [
        f"changed: {len(files)} file(s), {funcs} function(s)",
        f"files: {top_files}",
        f"tags: {', '.join(tags) or 'none'}",
        f"preflight: {preflight_path}",
    ]
    server = os.environ.get("GITHUB_SERVER_URL", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    run_id = os.environ.get("GITHUB_RUN_ID", "").strip()
    if server and repo and run_id:
        lines.append(f"run: {server.rstrip('/')}/{repo}/actions/runs/{run_id}")
    return "\n".join(lines)


def diff_delivery_callbacks(state, results):
    def on_delivered(alert, delivery):
        slug = alert.get("slug")
        results["messages"][slug] = alert.get("message", "")
        entry = state["programs"].setdefault(slug, {})
        # A late delivery of an older queued alert must not overwrite the
        # notified fingerprint after the baseline has already moved on.
        if not alert.get("head_commit") or entry.get("head_commit") == alert.get("head_commit"):
            entry["notified_fingerprint"] = alert.get("fingerprint")
            entry["notified_at"] = now_iso()
            entry["delivery"] = delivery
            entry["last_error"] = ""
        return {"slug": slug, "delivery": delivery}

    def on_failed(alert, error):
        entry = state["programs"].get(alert.get("slug"))
        if entry is not None and (
            not alert.get("head_commit") or entry.get("head_commit") == alert.get("head_commit")
        ):
            entry["delivery"] = "pending"
            entry["last_error"] = error

    return on_delivered, on_failed


def remote_branch_head(repo_url, branch, timeout=60):
    env = dict(os.environ)
    env.setdefault("GIT_TERMINAL_PROMPT", "0")
    cmd = ["git", "ls-remote", "--heads", repo_url, f"refs/heads/{branch}"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise GitError(f"git ls-remote timed out for {repo_url}@{branch}") from exc
    if proc.returncode != 0:
        detail = proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else "unknown error"
        raise GitError(f"git ls-remote failed for {repo_url}@{branch}: {detail[:300]}")
    wanted_ref = f"refs/heads/{branch}"
    for line in proc.stdout.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] == wanted_ref:
            return parts[0].strip()
    raise GitError(f"cannot resolve remote branch {branch!r} for {repo_url}")


def check_watch(watch, args, state, token, chat_id, results, clone_root):
    slug = watch["id"]
    entry = state["programs"].setdefault(slug, {})
    same_target = entry.get("repo") == watch["repo"] and entry.get("branch") == watch["branch"]
    previous_sha = entry.get("seen_commit") if same_target else None
    dest = Path(clone_root) / slug

    # A cheap remote-head check avoids cloning every repository on every poll.
    try:
        remote_head = remote_branch_head(watch["repo"], watch["branch"])
    except (GitError, OSError) as exc:
        message = str(exc)
        entry.update({
            "repo": watch["repo"],
            "branch": watch["branch"],
            "last_checked": now_iso(),
            "last_error": message,
        })
        results["errors"].append({"slug": slug, "error": message})
        return

    if not previous_sha:
        entry.clear()
        entry.update({
            "repo": watch["repo"],
            "branch": watch["branch"],
            "base_ref": watch["branch"],
            "head_ref": f"origin/{watch['branch']}",
            "seen_commit": remote_head,
            "head_commit": remote_head,
            "last_checked": now_iso(),
            "last_error": "",
        })
        results["checked"] += 1
        results["initialized"].append({"slug": slug, "head": remote_head, "reason": "baseline"})
        return

    if previous_sha == remote_head:
        entry.update({
            "repo": watch["repo"],
            "branch": watch["branch"],
            "base_ref": watch["branch"],
            "head_ref": f"origin/{watch['branch']}",
            "seen_commit": remote_head,
            "head_commit": remote_head,
            "last_checked": now_iso(),
            "last_error": "",
        })
        results["checked"] += 1
        results["unchanged"].append({"slug": slug, "reason": "no new commits"})
        return

    try:
        clone_watch_repo(watch["repo"], watch["branch"], dest)
        head_sha = resolve_remote_head(dest, watch["branch"])
    except (GitError, OSError) as exc:
        message = str(exc)
        entry.update({
            "repo": watch["repo"],
            "branch": watch["branch"],
            "last_checked": now_iso(),
            "last_error": message,
        })
        results["errors"].append({"slug": slug, "error": message})
        return

    rebaselined = False
    if previous_sha:
        try:
            resolve_commit(dest, previous_sha)
        except GitError:
            try:
                fetch_commit(dest, previous_sha)
                resolve_commit(dest, previous_sha)
            except GitError:
                log(f"[diff-watch] {slug}: previous commit {previous_sha[:10]} is unreachable; rebaselining")
                previous_sha = None
                rebaselined = True

    if not previous_sha:
        reason = "previous commit unreachable; rebaselined" if rebaselined else "baseline"
        entry.clear()
        entry.update({
            "repo": watch["repo"],
            "branch": watch["branch"],
            "base_ref": watch["branch"],
            "head_ref": f"origin/{watch['branch']}",
            "seen_commit": head_sha,
            "head_commit": head_sha,
            "last_checked": now_iso(),
            "last_error": "",
        })
        results["checked"] += 1
        results["initialized"].append({"slug": slug, "head": head_sha, "reason": reason})
        return

    if previous_sha == head_sha:
        entry.update({
            "repo": watch["repo"],
            "branch": watch["branch"],
            "base_ref": watch["branch"],
            "head_ref": f"origin/{watch['branch']}",
            "seen_commit": head_sha,
            "head_commit": head_sha,
            "last_checked": now_iso(),
            "last_error": "",
        })
        results["checked"] += 1
        results["unchanged"].append({"slug": slug, "reason": "no new commits"})
        return

    scope_file = None
    if watch["paths"]:
        scope_file = Path(clone_root) / f"{slug}.scope"
        scope_file.write_text("\n".join(watch["paths"]) + "\n", encoding="utf-8")
    ns = SimpleNamespace(
        slug=slug,
        repo=str(dest),
        base=previous_sha,
        head=head_sha,
        base_label="previous",
        head_label=f"origin/{watch['branch']}",
        in_scope_file=str(scope_file) if scope_file else None,
        extensions=watch["extensions"],
        blast_radius=False,
        max_refs=0,
    )
    try:
        data = build_preflight(ns)
    except (GitError, OSError) as exc:
        message = str(exc)
        entry.update({"last_checked": now_iso(), "last_error": message})
        results["errors"].append({"slug": slug, "error": message})
        return
    data["base_label"] = "previous"
    data["head_label"] = f"origin/{watch['branch']}"
    fingerprint = surface_fingerprint(data)
    files = data.get("files") or []
    next_entry = {
        "repo": watch["repo"],
        "branch": watch["branch"],
        "base_ref": watch["branch"],
        "head_ref": f"origin/{watch['branch']}",
        "base_commit": previous_sha,
        "head_commit": head_sha,
        "seen_commit": head_sha,
        "fingerprint": fingerprint,
        "changed_files": len(files),
        "changed_functions": sum(
            len(item.get("changed_functions") or []) for item in files
        ),
        "last_checked": now_iso(),
        "last_error": "",
    }
    for key in ("notified_fingerprint", "notified_at", "delivery"):
        if key in entry:
            next_entry[key] = entry[key]
    results["checked"] += 1
    if not files:
        entry.clear()
        entry.update(next_entry)
        results["unchanged"].append({"slug": slug, "reason": "no changed source files"})
        return
    if entry.get("notified_fingerprint") == fingerprint and not args.force_notify:
        entry.clear()
        entry.update(next_entry)
        results["unchanged"].append({"slug": slug, "reason": "same source surface"})
        return

    preflight_md = Path(args.out_root) / slug / "diff-preflight.md"
    preflight_json = preflight_md.with_suffix(".json")
    preflight_md.parent.mkdir(parents=True, exist_ok=True)
    preflight_md.write_text(render_markdown(data), encoding="utf-8")
    preflight_json.write_text(json.dumps(data, indent=2), encoding="utf-8")
    message = build_cloud_alert_message(watch, data, preflight_md)
    results["messages"][slug] = message
    if args.dry_run:
        results["notified"].append({"slug": slug, "delivery": "dry-run"})
        if not args.json:
            print(message)
        return
    if token and chat_id:
        next_entry["delivery"] = "pending"
        entry.clear()
        entry.update(next_entry)
        alert = {
            "id": f"diff:{slug}:{head_sha}:{fingerprint[:16]}",
            "kind": "diff",
            "slug": slug,
            "transport": "telegram",
            "result_key": "notified",
            "message": message,
            "fingerprint": fingerprint,
            "head_commit": head_sha,
            "created_at": now_iso(),
            "attempts": 0,
            "last_error": "",
        }
        enqueue_pending(state, alert)
        persist_state(args, state)
        on_delivered, on_failed = diff_delivery_callbacks(state, results)
        deliver_pending(
            state, args, token, chat_id, send_telegram, on_delivered, results,
            only_ids={alert["id"]}, on_failed=on_failed,
        )
        if not args.json and any(
            err.get("slug") == slug for err in results["errors"]
        ):
            print(message)
        return
    next_entry["notified_fingerprint"] = fingerprint
    next_entry["notified_at"] = now_iso()
    next_entry["delivery"] = "stdout"
    entry.clear()
    entry.update(next_entry)
    results["notified"].append({"slug": slug, "delivery": "stdout"})
    if not args.json:
        print(message)
    log("[diff-watch] TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID not set; printed instead of sending")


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
    alert_id = f"diff-local:{slug}:{head_sha}:{fingerprint[:16]}"
    if any(
        isinstance(item, dict) and item.get("id") == alert_id
        for item in pending_alerts(state)
    ):
        results["unchanged"].append({"slug": slug, "reason": "alert pending delivery"})
        return
    if token and chat_id:
        entry["delivery"] = "pending"
        entry["last_error"] = ""
        alert = {
            "id": alert_id,
            "kind": "diff-local",
            "slug": slug,
            "transport": "telegram",
            "result_key": "notified",
            "message": message,
            "fingerprint": fingerprint,
            "head_commit": head_sha,
            "created_at": now_iso(),
            "attempts": 0,
            "last_error": "",
        }
        enqueue_pending(state, alert)
        persist_state(args, state)
        on_delivered, on_failed = diff_delivery_callbacks(state, results)
        deliver_pending(
            state, args, token, chat_id, send_telegram, on_delivered, results,
            only_ids={alert["id"]}, on_failed=on_failed,
        )
        if not args.json and any(
            err.get("slug") == slug for err in results["errors"]
        ):
            print(message)
        return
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
    parser.add_argument(
        "--watchlist",
        help="committed JSON watchlist; clones each diff repo into a temp dir and "
             "watches new commits on its branch instead of reading local tracker records",
    )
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
    parser.add_argument("--telegram-max-attempts", type=int, default=4,
                        help="attempts per Telegram alert in one run (default: 4)")
    parser.add_argument("--telegram-retry-delay", type=float, default=0.5,
                        help="base delay in seconds for retries after the immediate first retry")
    args = parser.parse_args(argv)
    statuses = tuple(args.status) if args.status else DEFAULT_STATUSES
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    state_path = Path(args.state)
    state = load_state(state_path)
    results = {
        "checked": 0,
        "initialized": [],
        "notified": [],
        "unchanged": [],
        "skipped": [],
        "errors": [],
        "messages": {},
    }
    if not args.dry_run:
        on_delivered, on_failed = diff_delivery_callbacks(state, results)
        deliver_pending(
            state, args, token, chat_id, send_telegram,
            on_delivered, results, on_failed=on_failed,
        )
        save_state(state_path, state)
    if args.watchlist:
        try:
            programs = load_watchlist(args.watchlist)
            watches = expand_watchlist(programs, statuses, args.slug)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            log(f"[diff-watch] cannot load watchlist {args.watchlist}: {exc}")
            return 2
        with tempfile.TemporaryDirectory(prefix="openaudit-diff-watch-") as clone_root:
            for watch in watches:
                check_watch(watch, args, state, token, chat_id, results, clone_root)
    else:
        programs = load_programs(args.store, statuses, args.slug)
        for record in programs:
            check_program(record, args, state, token, chat_id, results)
    if not args.dry_run:
        save_state(state_path, state)
    if args.json:
        print(json.dumps(results, indent=2))
    else:
        log(
            "[diff-watch] checked=%d initialized=%d notified=%d unchanged=%d skipped=%d errors=%d"
            % (
                results["checked"], len(results["initialized"]), len(results["notified"]),
                len(results["unchanged"]), len(results["skipped"]), len(results["errors"]),
            )
        )
        for err in results["errors"]:
            log(f"[diff-watch] ERROR {err['slug']}: {err['error']}")
    return 1 if results["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
