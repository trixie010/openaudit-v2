---
name: target-intel
description: Score a bug-bounty or audit target from a pasted bounty program page and track self-hosted GitHub/email/portal programs. Extracts payout tiers, TVL, payable impacts, KYC/response terms, chains, assets, and competition signals into out/{slug}/program-intel.{md,json}; keeps verified program scope/submission routes in out/programs/ and optionally watches tracked repos for new diffs. Use at target intake, before spending audit budget, when the operator pastes a program page, or when managing a persistent program list.
---

# target-intel

The operator usually pastes the whole bounty page into chat. This turns that
paste into a structured, auditable **go/no-go score** before any pipeline budget
is spent. It is a heuristic decision aid, not a promise - the operator decides.

## Why this exists

Top hunters don't just find bugs better; they pick **winnable** programs (payout,
competition, payable impacts) and **keep duplicate submissions near zero**. This
tool makes the "is this program worth my hours?" decision explicit and repeatable,
and it seeds the impact table the referee will use later.

## Workflow

```bash
# save the pasted page (or pipe it)
python skills/target-intel/scripts/program_intel.py --slug myproto --text out/myproto/PROGRAM.md
pbpaste | python skills/target-intel/scripts/program_intel.py --slug myproto --stdin

# optional TVL enrichment + competition overrides
python .../program_intel.py --slug myproto --text PROGRAM.md \
  --defillama aave --participants 120 --freshness new
```

Writes `out/{slug}/program-intel.md` and `program-intel.json`, and prints a short summary.

## Program tracker (self-hosted GitHub/email/portal programs)

Use the local tracker instead of a new standalone MCP server or bulk-imported
program dumps. One JSON record per program lives under the gitignored
`out/programs/<slug>.json`; records keep scope assets, submission route, terms,
deadlines, diff baseline, status history, and verification timestamps.

```bash
# Create/update a record (or merge a JSON object with --record record.json)
python3 skills/target-intel/scripts/program_tracker.py upsert --slug acme \
  --name "Acme" --host-type github --program-type cash-bounty \
  --policy-url https://github.com/acme/core/security/policy \
  --submission-route https://github.com/acme/core/security/advisories/new \
  --repo https://github.com/acme/core

# Merge extracted intel after program_intel.py
python3 .../program_tracker.py import-intel --slug acme \
  --name "Acme" --host-type github --program-type cash-bounty \
  --policy-url ... --submission-route ...

# Import a local or fetched RFC 9116 security.txt as a lead (no auto-promotion)
python3 .../program_tracker.py import-security-txt --slug acme-email \
  --file out/acme/security.txt

# Verification requires policy_url, submission.route, >=1 scope, known program type
python3 .../program_tracker.py verify --slug acme --note "live policy checked"

# Lifecycle, listing, staleness, and detail
python3 .../program_tracker.py set-status --slug acme --status active
python3 .../program_tracker.py list --stale-days 30
python3 .../program_tracker.py list --needs-verification --json
python3 .../program_tracker.py show --slug acme
```

Rules:

- **Leads are not trusted**: `import-security-txt` and unverified imports stay
  `lead`; only `verify` promotes them after the required fields are present.
- **No automated outreach**: email routes are stored for manual submission only.
  Emails/forms are never sent by this tool.
- **Discovery feeds are optional**: third-party directories (e.g. self-hosted
  program lists, `security.txt` indexes) are raw leads. Do not bulk-import them
  into git; verify live policy, cash-vs-VDP status, scope, and submission route
  before promoting a record.
- **Do not add a new MCP server**: the CLI is the source of truth. Optional feeds
  such as `bugbounty.fyi` MCP can be used for discovery only; existing OpenAudit
  MCP tools are unaffected.

## Scope snapshots and proxy upgrade polling

Each `upsert` / `import-intel` / `import-security-txt` appends a `scope_snapshots`
entry (`ts`, `scopes`, `added`, `removed`) and prints added/removed scopes on
stderr. Use `import-intel --replace-scopes` when an upstream policy drops items
from scope. Contract scope items preserve proxy metadata (`proxy_type`,
`implementation`, `beacon`, `label`).

`skills/openaudit/scripts/watch_upgrades.py` polls implementation slots for
`kind=contract` scopes that declare a `proxy_type` (`eip1967`, `eip1967-beacon`,
`eip1822`, `eip1167`) from local tracker records (`--store out/programs`) and/or
committed `contracts` entries in `skills/target-intel/watchlist.json`. It sends
a Telegram alert through the same transport as `watch_diffs.py` when an
implementation (or beacon) changes, stores baselines in `--state`, and never
prints or stores RPC URLs. Telegram failures are retried immediately in the same
run with bounded backoff; if still undelivered, the alert is kept in the state's
`pending` queue (with the new implementation baseline recorded) and retried on
every subsequent poll until Telegram confirms delivery:

```bash
python3 skills/openaudit/scripts/watch_upgrades.py \
  --store out/programs --watchlist skills/target-intel/watchlist.json \
  --state out/upgrade-watch/state.json --dry-run --json
```

Cloud mode runs via `.github/workflows/upgrade-watch.yml` with an in-job
45-second polling loop and on manual dispatch. Each non-dry-run job self-dispatches
its successor on completion so polling does not depend on GitHub's unreliable
`schedule` events (the `*/5` schedule remains a fallback). It reads committed
`contracts` entries from the watchlist (add verified proxy addresses there;
local tracker records are gitignored and absent on a fresh runner) and resolves
RPC endpoints from `skills/openaudit/chains.json` via `JSON_RPC_<CHAIN>`
repository secrets or `public_rpc`. Configure at least the needed
`JSON_RPC_*` secrets (plus the existing Telegram secrets) before expecting cloud
alerts.

## Diff watch notifications

The lean committed watchlist is `skills/target-intel/watchlist.json` (program
policy/scope/payout metadata plus per-repo `diff_repos` with branch, extensions,
and paths). Scheduled cloud tracking runs via `.github/workflows/diff-watch.yml`
every 5 minutes with an in-job 45-second polling loop and on manual dispatch:
each poll checks remote heads with `git ls-remote`, clones only changed external
repos on the GitHub runner in a temp directory, diffs each repo's previous
commit against the new branch head, dedupes state in the Actions cache, sends
Telegram alerts using repository secrets with immediate retry and a persistent
`pending` queue for failed sends, and uploads preflight artifacts. No target
clone is kept in OpenAudit.

Manual cloud-mode run (with a local temp state file; use `--dry-run` to inspect):

```bash
python3 skills/openaudit/scripts/watch_diffs.py \
  --watchlist skills/target-intel/watchlist.json \
  --state /tmp/diff-watch-state.json \
  --out-root /tmp/diff-watch-out --dry-run --json
```

For local tracker records, configure `diff.repo` and moving refs, then poll:

```bash
python3 skills/target-intel/scripts/program_tracker.py upsert --slug acme \
  --diff-repo /path/to/existing/checkout \
  --upstream https://github.com/org/upstream --base-ref upstream/main --head-ref HEAD

python3 skills/openaudit/scripts/watch_diffs.py --dry-run --json
TELEGRAM_BOT_TOKEN=... TELEGRAM_CHAT_ID=... \
  python3 skills/openaudit/scripts/watch_diffs.py --fetch
```

`watch_diffs.py` watches `verified`/`active`/`running` records only, filters to
changed source files/functions, deduplicates by source-surface fingerprint in
`out/diff-watch/state.json`, and writes fresh `diff-preflight.{md,json}` files.
Keep Telegram secrets in environment variables/Actions secrets (never in the repo
or tracker). See `skills/openaudit/diff-hunting.md` for preflight usage and triage
rules.

## What it extracts

- **Payout table** per severity (Critical/High/Medium/Low) + max bounty.
- **TVL** (from the page, or DefiLlama via `--defillama`).
- **Payable impacts** (in-scope bullets) and **out-of-scope / known issues**.
- **KYC** requirement, **response time**, **chains**, contract addresses, GitHub repos.
- **Competition** signals (participants / submissions).

## Score (0-100, higher = better expected value)

| Component | Max | Basis |
|---|---|---|
| Payout | 30 | log-scaled max bounty to $1M |
| TVL | 20 | log-scaled to $1B (more value = more severe bugs) |
| Payable impacts | 15 | count of theft/freeze/drain/insolvency/governance etc. |
| Surface | 5 | addresses + repos |
| Response speed | 5 | <=24h full, <=72h partial |
| Freshness | 5 | `--freshness new/recent/old` (default neutral) |
| Competition | -10 | participants/submissions (crowded = lower EV) |
| KYC | -5 | friction |

Tier: **A** >= 70, **B** 50-69, **C** < 50.

## How to use the output

1. **Seed the impact table**: copy the extracted payout table verbatim into
   `SCOPE.md` and `kb/impact-ruleset.md` (the referee quotes it verbatim).
2. **Red flags**: missing TVL/payout/competition, KYC, "Low/Info out of scope",
   "domain X accepts ONLY Critical" - check these before committing hours.
3. **Go/no-go**: Tier C or heavy red flags -> prefer a different program; the
   scorer is transparent so you can override (e.g. known-quiet program).

## Limits

- Free-text parsing is heuristic; verify every number against the page.
- Competition is often not on the page - pass `--participants`/`--submissions`
  or don't trust that term.
- Freshness is operator-supplied (`--freshness`), not inferred.
- Tracker/watch are local state helpers, not proof that a program is live or
  payable; re-verify policy/scope and respect each platform's submission rules.
- `watch_diffs.py --fetch` (local mode) requires network access and an existing
  local checkout; cloud watchlist mode clones external repos only in an ephemeral
  temp directory on the runner. It never stores clones in OpenAudit and never
  submits findings.
