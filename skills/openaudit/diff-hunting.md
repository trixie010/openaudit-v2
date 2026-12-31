# Diff hunting

Diff hunting focuses audit budget on code that changed relative to an upstream or
previous release. It is usually a better novelty signal than another generic pass:
forks miss backports, upgrades add initialization/storage paths, and a small changed
surface is cheaper for one auditor to cover deeply than a whole protocol.

Use it when:

- a target repo is a fork (or vendored copy) of an upstream project
- a protocol deploy contains a new release/upgrade with a public commit range
- a bounty target or contest pins a commit that differs from the previous audited version
- a tracked self-hosted program publishes new source changes (watch mode below)

## 1. Pin provenance safely

Work in an existing local checkout or a scratch path **outside the OpenAudit repo**
(`out/` is fine as an ignored workspace; never commit an external repo into OpenAudit).
Fetch the upstream/branch refs you need in that checkout, for example:

```bash
git -C /path/to/target-checkout remote add upstream https://github.com/org/upstream.git  # once
git -C /path/to/target-checkout fetch upstream --prune
```

Record the diff baseline in the program tracker:

```bash
python3 skills/target-intel/scripts/program_tracker.py upsert --slug myproto \
  --diff-repo /path/to/target-checkout \
  --upstream https://github.com/org/upstream \
  --base-ref upstream/main \
  --head-ref HEAD
```

`diff.base_commit` / `diff.target_commit` can be added too; the watcher uses
`base_ref` (or falls back to `base_commit`) and `head_ref` (default `HEAD`).

## 2. Run the deterministic preflight

```bash
python3 skills/openaudit/scripts/diff_hunt.py --slug myproto \
  --repo /path/to/target-checkout \
  --base upstream/main --head HEAD \
  --in-scope-file out/myproto/in-scope-files.txt
```

If there is no `in-scope-files.txt` yet, omit the flag; the tool falls back to all
changed source files and excludes common tests/scripts/mocks/docs/vendor paths.
With a scope file, the file is authoritative and the noise-directory heuristic is
not applied.

Outputs:

- `out/myproto/diff-preflight.md` - human-readable triage surface
- `out/myproto/diff-preflight.json` - structured data for agents/scripts

What the preflight computes:

- **Provenance**: full base/head SHAs, refs, subjects, and commit divergence in both
  directions (including commits present upstream but absent from target).
- **Changed source surface**: in-scope files with addition/deletion counts.
- **Changed functions/modifiers/constructors**: maps diff lines to enclosing
  Solidity definitions at base and head.
- **Risk tags**: `ACCESS_CONTROL`, `INITIALIZATION_UPGRADE`, `EXTERNAL_CALL`,
  `ARITHMETIC_CAST_ROUNDING`, `STORAGE_ASSEMBLY`, `ORACLE_PRICE_RATE`,
  `SIGNATURE_REPLAY`, `TIME_EPOCH_BOUNDARY`, `SELF_DESTRUCT`.
- **Blast radius**: grep-level references to changed function names in in-scope
  source files. This is a hint only; validate callers/callees with the ChainScope
  dependency map or Slither before ranking candidates.
- **Divergence warnings**: upstream commits not in the target are especially worth
  checking for missing fixes/partial backports.

The preflight does **not** prove exploitability and does not replace Pipeline
8.5-8.8, the referee, dismissal lint, or PoC requirements.

## 3. Triage checklist

For each changed function/state variable:

1. What invariant or trust assumption changed between base and head?
2. Which external entrypoint reaches it, and through what call chain?
3. Is this a fork-only feature, a partial backport, a missing upstream fix, or a
   parity mismatch between parallel branches?
4. Did an initialization/upgrade/storage-layout change create a state reachable only
   on the target deployment?
5. Is there a changed boundary condition (rounding, truncation, zero default,
   non-default parameter, epoch/clock rollover) that generic review misses?
6. Does the change introduce an external call before/after state updates, or a new
   allowance/role path?

Record real mechanisms as candidates in the normal `out/{slug}/candidates.csv` flow
with file:line anchors, then run the existing referee, dismissal-lint, PoC, review
gate, and manual submission steps.

## 4. Novelty and duplicate checks

- An empty corpus/memory match means **unknown**, not novel.
- Use the upstream history check to distinguish a target-only regression from a bug
  already fixed upstream (the latter may be known or out of scope).
- Do not feed prior audits, known-issues lists, or other agents' findings into
  discovery. Keep discovery blind; run prior-audit and corpus checks at CONFIRM/REPORT
  time per SKILL.md Step 7 and the review gate.
- Reframe only when the root cause genuinely differs; cite the differing mechanism.

## 5. Watch mode for tracked programs

`watch_diffs.py` compares the previous watched commit with the new commit using the
same preflight logic, writes fresh `diff-preflight.{md,json}` files when the source
surface changes, and sends a short alert only when the source-surface fingerprint is
new. Docs-only, test-only, and out-of-scope commits do not alert.

### Cloud watchlist mode (recommended)

The committed lean watchlist is `skills/target-intel/watchlist.json`. The
GitHub Actions workflow `.github/workflows/diff-watch.yml` keeps a job alive for
280 seconds polling every 45 seconds and can also be dispatched manually
(`dry_run` / `force_notify` inputs). Because GitHub-hosted `schedule` events can be
delayed or dropped, each non-dry-run job dispatches its own successor on completion
(`gh workflow run`, using `actions: write`); the `*/5` schedule remains only as a
fallback. The workflow concurrency group collapses duplicate pending runs, so polling
continues with only runner startup time between jobs:

- Each poll first checks every branch head with `git ls-remote`; only when a head
  differs from the recorded baseline does it clone that repo **on the GitHub runner**
  into an ephemeral temp directory outside the workspace, shallowly
  (`--filter=blob:none --depth=200`), and diff `seen_commit..head` filtered by the
  watchlist's configured paths/extensions.
- Dedupe state lives in the runner's Actions cache at `out/diff-watch/state.json`
  (never committed). Preflight output, the latest JSON result, and state are uploaded
  as workflow artifacts; the Telegram alert links the workflow run.
- Telegram secrets come from repository Actions secrets `TELEGRAM_BOT_TOKEN` and
  `TELEGRAM_CHAT_ID`. If local env vars are unset, alerts print to stdout and are
  marked `stdout`.
- A failed Telegram send is retried immediately in the same run (zero-delay first
  retry, then bounded backoff). If all attempts fail, the alert stays in the state's
  `pending` queue with its full message while the repo baseline advances, so later
  commits queue as separate alerts; every subsequent poll retries pending alerts until
  Telegram confirms delivery. The delivered fingerprint/timestamp is only recorded
  after confirmation.
- Run one or more programs manually (still clones only on the runner, not locally):

```bash
python3 skills/openaudit/scripts/watch_diffs.py \
  --watchlist skills/target-intel/watchlist.json \
  --state out/diff-watch/state.json \
  --out-root out/diff-watch/preflights --dry-run --json
```

### Local tracker mode

For a local checkout, `watch_diffs.py` polls verified/active/running tracker records
with a configured `diff.repo` and `diff.base_ref`/`diff.head_ref`:

```bash
# print-only / inspect without marking as delivered:
python3 skills/openaudit/scripts/watch_diffs.py --dry-run --json

# update remote refs in tracked checkouts, compare, and notify:
TELEGRAM_BOT_TOKEN=... TELEGRAM_CHAT_ID=... \
  python3 skills/openaudit/scripts/watch_diffs.py --fetch
```

Configuration rules:

- Read `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` from the environment; never commit
  them.
- State lives at `out/diff-watch/state.json`; alerts are deduplicated by a fingerprint
  of changed source files/functions/risk tags/lines.
- `--dry-run` writes/prints the alert without advancing `seen_commit`, queueing a
  pending alert, or setting `notified_fingerprint`, so a later real run still delivers
  it.
- `--telegram-max-attempts` (default 4) and `--telegram-retry-delay` (default 0.5s)
  control in-run retries; the first retry is immediate.
- `--fetch` (local mode) runs `git fetch --all --prune` in the tracked local checkout;
  without it, the watcher only sees refs already present locally.
- No target clone is created inside the OpenAudit repository and no target source is
  modified. Telegram messages contain only metadata/paths, not exploit details.
- `--status` defaults to `verified`, `active`, `running`; leads and stale/rejected/
  submitted programs are ignored unless explicitly selected.
