#!/usr/bin/env python3
"""Poll proxy implementation slots for contract scopes and alert on upgrades.

Reads:
  - tracker records under --store (default out/programs); every scope item with
    kind=contract and a proxy_type is polled
  - optional --watchlist JSON whose programs may carry a `contracts` list of
    {value, chain, proxy_type, implementation, label} entries (for cloud runs)

State lives at --state (default out/upgrade-watch/state.json).  The first
observation initializes state (or alerts if a recorded implementation differs).
Later runs alert through the same Telegram transport used by watch_diffs.py
when the implementation address changes; failed sends retry immediately and
remain in a persistent pending queue for later polls.  RPC URLs are read from
the chain registry's rpc_env variable (or public_rpc) and never printed or
stored.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import address_intake as ai  # noqa: E402
from watch_diffs import (  # noqa: E402
    atomic_write,
    deliver_pending,
    enqueue_pending,
    persist_state,
    send_telegram,
)

DEFAULT_STORE = Path("out") / "programs"
DEFAULT_CHAINS = ai.DEFAULT_CHAINS_FILE


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def log(*args):
    print(*args, file=sys.stderr)


def load_chains(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = None
    if not isinstance(data, dict):
        return ai.load_chains(Path(path))
    out = {}
    for key, cfg in data.items():
        if str(key).startswith("_") or not isinstance(cfg, dict):
            continue
        item = dict(cfg)
        item.setdefault("name", f"chain-{key}")
        item.setdefault(
            "rpc_env",
            "JSON_RPC_" + re.sub(r"[^A-Za-z0-9]+", "_", str(item["name"])).upper(),
        )
        item.setdefault("public_rpc", None)
        out[str(key)] = item
    return out


def resolve_chain(value, chains):
    raw = str(value or "").strip()
    if not raw:
        return None
    if raw in chains:
        return raw
    for cid, cfg in chains.items():
        if raw.lower() == str(cfg.get("name", "")).lower():
            return cid
    return None


def normalize_addr(value):
    value = (value or "").strip()
    if not re.fullmatch(r"0x[0-9a-fA-F]{40}", value):
        return ""
    return value.lower()


def load_state(path):
    if not path.exists():
        return {"schema_version": 1, "watches": {}, "pending": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        log(f"[upgrade-watch] ignoring unreadable state {path}: {exc}")
        return {"schema_version": 1, "watches": {}, "pending": []}
    if not isinstance(data, dict) or not isinstance(data.get("watches"), dict):
        return {"schema_version": 1, "watches": {}, "pending": []}
    if not isinstance(data.get("pending"), list):
        data["pending"] = []
    return data


def save_state(path, state):
    atomic_write(path, json.dumps(state, indent=2) + "\n")


def watch_key(slug, chain, address):
    return f"{slug}|{chain or '?'}|{address.lower()}"


def watches_from_record(record):
    slug = (record.get("slug") or "").strip()
    if not slug:
        return []
    out = []
    for item in record.get("scopes") or []:
        if not isinstance(item, dict):
            continue
        if (item.get("kind") or "").strip().lower() != "contract":
            continue
        proxy_type = (item.get("proxy_type") or "").strip().lower()
        if not proxy_type:
            continue
        address = normalize_addr(item.get("value"))
        out.append({
            "slug": slug,
            "name": (record.get("name") or slug).strip(),
            "chain": str(item.get("chain") or "").strip(),
            "address": address,
            "raw_address": (item.get("value") or "").strip(),
            "proxy_type": proxy_type,
            "implementation": (item.get("implementation") or "").strip().lower(),
            "beacon": (item.get("beacon") or "").strip().lower(),
            "label": (item.get("label") or item.get("notes") or "").strip(),
            "source": "tracker",
        })
    return out


def watches_from_watchlist(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    programs = data.get("programs") if isinstance(data, dict) else data
    if not isinstance(programs, list):
        raise ValueError("watchlist must contain a programs list")
    out = []
    for program in programs:
        if not isinstance(program, dict):
            continue
        slug = (program.get("slug") or "").strip()
        if not slug or program.get("status", "active") not in ("active", "verified", "running"):
            continue
        for item in program.get("contracts") or []:
            if not isinstance(item, dict):
                continue
            kind = (item.get("kind") or "contract").strip().lower()
            proxy_type = (item.get("proxy_type") or "").strip().lower()
            if kind != "contract" or not proxy_type:
                continue
            address = normalize_addr(item.get("value") or item.get("address"))
            out.append({
                "slug": slug,
                "name": (program.get("name") or slug).strip(),
                "chain": str(item.get("chain") or "").strip(),
                "address": address,
                "raw_address": (item.get("value") or item.get("address") or "").strip(),
                "proxy_type": proxy_type,
                "implementation": (item.get("implementation") or "").strip().lower(),
                "beacon": (item.get("beacon") or "").strip().lower(),
                "label": (item.get("label") or "").strip(),
                "source": "watchlist",
            })
    return out


def load_watches(store, watchlist, slugs, statuses):
    wanted = set(slugs or [])
    status_filter = set(statuses or [])
    watches = []
    root = Path(store)
    if root.exists():
        for path in sorted(root.glob("*.json")):
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                log(f"[upgrade-watch] skipping unreadable record {path}: {exc}")
                continue
            if not isinstance(record, dict) or not record.get("slug"):
                continue
            if wanted and record["slug"] not in wanted:
                continue
            if status_filter and record.get("status") not in status_filter:
                continue
            watches.extend(watches_from_record(record))
    if watchlist:
        for item in watches_from_watchlist(watchlist):
            if wanted and item["slug"] not in wanted:
                continue
            watches.append(item)
    merged = []
    seen = set()
    for watch in watches:
        key = watch_key(watch["slug"], watch["chain"], watch["address"])
        if key in seen:
            continue
        seen.add(key)
        watch["key"] = key
        merged.append(watch)
    return merged


class JsonRpc:
    def __init__(self, url, timeout=30.0):
        self._url = url
        self.timeout = timeout

    def call(self, method, params):
        body = json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "method": method,
            "params": params,
        }).encode("utf-8")
        req = urllib.request.Request(
            self._url,
            data=body,
            headers={"Content-Type": "application/json", "User-Agent": "openaudit-upgrade-watch/1.0"},
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"rpc HTTP {exc.code}") from exc
        except Exception as exc:
            raise RuntimeError(f"rpc request failed: {type(exc).__name__}") from exc
        if isinstance(payload, dict) and payload.get("error"):
            msg = str(payload["error"].get("message", "rpc error"))[:200]
            raise RuntimeError(f"rpc error: {msg}")
        if not isinstance(payload, dict) or "result" not in payload:
            raise RuntimeError("rpc response missing result")
        return payload["result"]

    def storage(self, address, slot):
        return self.call("eth_getStorageAt", [address, slot, "latest"])

    def code(self, address):
        return self.call("eth_getCode", [address, "latest"]) or "0x"

    def eth_call(self, to, data):
        return self.call("eth_call", [{"to": to, "data": data}, "latest"])


def read_implementation(rpc, address, proxy_type):
    """Return (implementation, beacon) for a supported proxy type."""
    kind = (proxy_type or "").lower()
    if kind == "eip1967":
        impl = ai.word_to_addr(rpc.storage(address, ai.EIP1967_IMPL))
        return (impl.lower() if impl else None), None
    if kind == "eip1967-beacon":
        beacon = ai.word_to_addr(rpc.storage(address, ai.EIP1967_BEACON))
        if not beacon:
            return None, None
        beacon = beacon.lower()
        result = rpc.eth_call(beacon, "0x5c60da1b")  # implementation()
        impl = ai.word_to_addr(result if isinstance(result, str) else None)
        return (impl.lower() if impl else None), beacon
    if kind == "eip1822":
        impl = ai.word_to_addr(rpc.storage(address, ai.EIP1822_PROXIABLE))
        return (impl.lower() if impl else None), None
    if kind == "eip1167":
        code = rpc.code(address).lower()
        prefix = ai.EIP1167_PREFIX.lower()
        if code.startswith(prefix) and len(code) >= len(prefix) + 40:
            return "0x" + code[len(prefix):len(prefix) + 40], None
        return None, None
    raise ValueError(f"unsupported proxy_type {proxy_type!r}")


def build_message(watch, old_impl, new_impl, old_beacon, new_beacon):
    label = f" ({watch['label']})" if watch.get("label") else ""
    lines = [
        f"[openaudit] {watch['name']} ({watch['slug']}) - proxy implementation changed",
        f"contract: {watch['address']}{label}",
        f"chain: {watch['chain']}  proxy_type: {watch['proxy_type']}",
        f"implementation: {old_impl or 'unset'} -> {new_impl}",
    ]
    if old_beacon or new_beacon:
        if old_beacon != new_beacon:
            lines.append(f"beacon: {old_beacon or 'unset'} -> {new_beacon or 'unset'}")
    server = os.environ.get("GITHUB_SERVER_URL", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    run_id = os.environ.get("GITHUB_RUN_ID", "").strip()
    if server and repo and run_id:
        lines.append(f"run: {server.rstrip('/')}/{repo}/actions/runs/{run_id}")
    return "\n".join(lines)


def upgrade_delivery_callbacks(state, results):
    def on_delivered(alert, delivery):
        key = alert.get("key")
        results["messages"][key] = alert.get("message", "")
        entry = state["watches"].get(key)
        if entry is not None and entry.get("implementation") == alert.get("implementation"):
            entry["delivery"] = delivery
            entry["notified_at"] = now_iso()
            entry["last_error"] = ""
            entry["previous_implementation"] = alert.get("previous_implementation", "")
            if alert.get("created_at"):
                entry["changed_at"] = alert["created_at"]
        return {
            "key": key,
            "slug": alert.get("slug"),
            "address": alert.get("address"),
            "chain": alert.get("chain"),
            "proxy_type": alert.get("proxy_type"),
            "previous_implementation": alert.get("previous_implementation"),
            "implementation": alert.get("implementation"),
            "previous_beacon": alert.get("previous_beacon"),
            "beacon": alert.get("beacon"),
            "delivery": delivery,
        }

    def on_failed(alert, error):
        entry = state["watches"].get(alert.get("key"))
        if entry is not None and entry.get("implementation") == alert.get("implementation"):
            entry["delivery"] = "pending"
            entry["last_error"] = error

    return on_delivered, on_failed


def check_watch(watch, args, state, token, chat_id, results, chains):
    key = watch["key"]
    entry = state["watches"].get(key)
    results["checked"] += 1

    def record_error(message):
        entry_data = dict(entry or {})
        entry_data.update({
            "program": watch["slug"],
            "name": watch["name"],
            "chain": watch["chain"],
            "address": watch["address"],
            "proxy_type": watch["proxy_type"],
            "last_checked": now_iso(),
            "last_error": message,
        })
        state["watches"][key] = entry_data
        results["errors"].append({"key": key, "slug": watch["slug"], "error": message})

    address = watch["address"]
    if not address:
        record_error(f"invalid contract address: {watch.get('raw_address')!r}")
        return
    chain_id = resolve_chain(watch["chain"], chains)
    if not chain_id:
        record_error(f"unknown/missing chain {watch['chain']!r} for contract scope")
        return
    cfg = chains[chain_id]
    rpc_env = cfg.get("rpc_env") or ""
    rpc_url = os.environ.get(rpc_env, "").strip() if rpc_env else ""
    if not rpc_url:
        rpc_url = (cfg.get("public_rpc") or "").strip()
    if not rpc_url:
        record_error(f"missing RPC URL: set ${rpc_env} for chain {chain_id}")
        return
    rpc = JsonRpc(rpc_url, timeout=args.rpc_timeout)
    try:
        new_impl, new_beacon = read_implementation(rpc, address, watch["proxy_type"])
    except Exception as exc:  # noqa: BLE001 - network/driver errors recorded per watch
        message = str(exc).replace(rpc_url, "<rpc>")
        record_error(message)
        return
    if not new_impl:
        record_error(
            f"no implementation found for {watch['proxy_type']} proxy "
            f"(slot empty or call reverted)"
        )
        return

    prev_impl = ""
    prev_beacon = ""
    if entry:
        prev_impl = (entry.get("implementation") or "").strip().lower()
        prev_beacon = (entry.get("beacon") or "").strip().lower()
    if not prev_impl:
        prev_impl = (watch.get("implementation") or "").strip().lower()
        prev_beacon = prev_beacon or (watch.get("beacon") or "").strip().lower()

    changed = bool(
        prev_impl and (prev_impl != new_impl or (prev_beacon and new_beacon and prev_beacon != new_beacon))
    )
    first_observation = not entry and not prev_impl
    next_entry = {
        "program": watch["slug"],
        "name": watch["name"],
        "chain": chain_id,
        "address": address,
        "proxy_type": watch["proxy_type"],
        "implementation": new_impl,
        "beacon": new_beacon or "",
        "last_checked": now_iso(),
        "last_error": "",
    }
    if not changed:
        for field in ("changed_at", "previous_implementation", "notified_at", "delivery"):
            if entry and field in entry:
                next_entry[field] = entry[field]
        if entry and entry.get("implementation") == new_impl and entry.get("beacon", "") == (new_beacon or ""):
            results["unchanged"].append({"key": key, "implementation": new_impl})
        else:
            results["initialized"].append({
                "key": key,
                "implementation": new_impl,
                "reason": "baseline" if first_observation or not prev_impl else "scope baseline",
            })
        if not args.dry_run:
            state["watches"][key] = next_entry
        return

    message = build_message(watch, prev_impl, new_impl, prev_beacon, new_beacon or "")
    results["messages"][key] = message
    alert_meta = {
        "key": key,
        "slug": watch["slug"],
        "address": address,
        "chain": chain_id,
        "proxy_type": watch["proxy_type"],
        "previous_implementation": prev_impl,
        "implementation": new_impl,
        "previous_beacon": prev_beacon,
        "beacon": new_beacon or "",
    }
    if args.dry_run:
        alert = dict(alert_meta)
        alert["delivery"] = "dry-run"
        results["alerts"].append(alert)
        if not args.json:
            print(message)
        return
    next_entry["previous_implementation"] = prev_impl
    next_entry["changed_at"] = now_iso()
    if token and chat_id:
        next_entry["delivery"] = "pending"
        state["watches"][key] = next_entry
        pending = {
            "id": f"upgrade:{key}:{prev_impl}:{new_impl}:{time.time_ns()}",
            "kind": "upgrade",
            "slug": watch["slug"],
            "transport": "telegram",
            "result_key": "alerts",
            "message": message,
            "created_at": next_entry["changed_at"],
            "attempts": 0,
            "last_error": "",
            **alert_meta,
        }
        enqueue_pending(state, pending)
        persist_state(args, state)
        on_delivered, on_failed = upgrade_delivery_callbacks(state, results)
        deliver_pending(
            state, args, token, chat_id, send_telegram, on_delivered, results,
            only_ids={pending["id"]}, on_failed=on_failed,
        )
        if not args.json and any(
            err.get("slug") == watch["slug"] for err in results["errors"]
        ):
            print(message)
        return
    delivery = "stdout"
    next_entry["notified_at"] = now_iso()
    next_entry["delivery"] = delivery
    state["watches"][key] = next_entry
    alert = dict(alert_meta)
    alert["delivery"] = delivery
    results["alerts"].append(alert)
    if not args.json:
        print(message)
    log("[upgrade-watch] TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID not set; printed instead of sending")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--store", default=str(DEFAULT_STORE), help="tracker records directory")
    parser.add_argument("--watchlist", help="optional watchlist JSON with `contracts` entries")
    parser.add_argument("--chains", default=str(DEFAULT_CHAINS), help="chain registry JSON")
    parser.add_argument("--state", default="out/upgrade-watch/state.json")
    parser.add_argument("--slug", action="append", help="only watch this program slug")
    parser.add_argument("--status", action="append", help="tracker status filter; repeatable")
    parser.add_argument("--dry-run", action="store_true", help="print alerts but do not update state")
    parser.add_argument("--json", action="store_true", help="emit machine-readable summary")
    parser.add_argument("--rpc-timeout", type=float, default=30.0)
    parser.add_argument("--telegram-api-base", default="https://api.telegram.org")
    parser.add_argument("--telegram-max-attempts", type=int, default=4,
                        help="attempts per Telegram alert in one run (default: 4)")
    parser.add_argument("--telegram-retry-delay", type=float, default=0.5,
                        help="base delay in seconds for retries after the immediate first retry")
    args = parser.parse_args(argv)

    try:
        chains = load_chains(args.chains)
        watches = load_watches(args.store, args.watchlist, args.slug, args.status)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        log(f"[upgrade-watch] cannot load config: {exc}")
        return 2

    ai.load_env()
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    state_path = Path(args.state)
    state = load_state(state_path)
    results = {
        "checked": 0,
        "initialized": [],
        "unchanged": [],
        "alerts": [],
        "errors": [],
        "messages": {},
    }
    if not args.dry_run:
        on_delivered, on_failed = upgrade_delivery_callbacks(state, results)
        deliver_pending(
            state, args, token, chat_id, send_telegram,
            on_delivered, results, on_failed=on_failed,
        )
    if not watches:
        log("[upgrade-watch] no proxy-enabled contract scopes configured; nothing to poll")
    for watch in watches:
        try:
            check_watch(watch, args, state, token, chat_id, results, chains)
        except Exception as exc:  # noqa: BLE001 - one bad watch must not kill the sweep
            results["errors"].append({
                "key": watch.get("key", "?"),
                "slug": watch.get("slug", "?"),
                "error": f"{type(exc).__name__}: {exc}",
            })
    if not args.dry_run:
        save_state(state_path, state)
    if args.json:
        print(json.dumps(results, indent=2))
    else:
        log(
            "[upgrade-watch] checked=%d initialized=%d unchanged=%d alerts=%d errors=%d"
            % (
                results["checked"], len(results["initialized"]),
                len(results["unchanged"]), len(results["alerts"]),
                len(results["errors"]),
            )
        )
        for error in results["errors"]:
            log(f"[upgrade-watch] ERROR {error['slug']}: {error['error']}")
    return 1 if results["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
