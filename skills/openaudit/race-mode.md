# Race mode / fastlane for external programs

Race mode is a thin, time-boxed wrapper around the existing audit pipelines. Use it
for contests or bounty launches where first-report speed matters, including
external platforms (Cantina, Code4rena, Sherlock, Immunefi) and self-hosted
GitHub/email programs. It does **not** relax the evidence, referee, or review-gate
rules.

## Preflight (before the clock starts)

1. Create or verify the tracker record:
   ```bash
   python3 skills/target-intel/scripts/program_tracker.py verify --slug <slug>
   ```
   Confirm program type (cash bounty vs VDP vs contest), payout/impact table, KYC or
   safe-harbor constraints, disclosure/embargo rules, and whether automation/AI is
   allowed by the platform.
2. Pin the source and scope:
   - save the exact commit/contract addresses and chain
   - write `out/<slug>/in-scope-files.txt`
   - record `--deadline` / `diff` fields in the tracker when applicable
   - snapshot the program page and known-issues link locally, but do **not** feed
     prior audits/known issues into discovery before CONFIRM/REPORT (Step 7)
3. Verify the toolchain and fastlane runtime before starting (same Category C
   prerequisites as bounty mode when fuzzing is planned; for a pure race, audit mode
   plus PoC/foundry is enough).
4. Check for an existing submitted-finding handoff from earlier runs:
   `out/<slug>/handoff/submitted-findings.md`. Never resubmit a recorded root key.

## Run

```bash
# Phase 1: split scope into coherent shards, then stream candidates
python3 skills/openaudit/scripts/split_scope.py --slug <slug> \
  --target-root <target> --parts <N> --group-depth <D>

# Claim roots, write task files, dedupe, and build the queue
python3 skills/openaudit/scripts/fastlane.py --slug <slug> \
  --phase corpus --platform cantina

# After PoC + report prep, run the Step 7.5 review gate, then mark submitted
python3 skills/openaudit/templates/review_gate.py --slug <slug> ...
python3 skills/openaudit/scripts/fastlane.py --slug <slug> \
  --mark C-001=submitted --reference <submission-url>
```

Fastlane behavior and guardrails:

- **Root claim/dedupe**: first active root key is claimed; later candidates with the
  same `dup_signature` (or file:line:type fallback) are skipped. Duplicate ID
  collisions with different root keys are logged and reported in `--json` output
  rather than silently collapsing.
- **Single writer**: ledger/candidate writes are atomic and protected by an advisory
  lock; run the parent as the only fastlane writer.
- **Review gate**: if `out/<slug>/review/review.jsonl` exists, `gate_verdict` is
  copied into the ledger. `duplicate`/`known-issue` candidates are not claimed.
  Marking `submitted` requires PoC-backed evidence **and** a `ready` review-gate
  verdict; `--force` is an explicit manual override that logs a warning.
- **Platform-agnostic tasks**: task files include the platform label, tracker
  program metadata when present (`out/programs/<slug>.json`), submission route,
  policy URL, and deadline. Pass `--platform` and use tracker fields or CLI
  overrides; do not assume Immunefi-specific editability rules.
- **Handoff**: submitted rows automatically regenerate
  `out/<slug>/handoff/submitted-findings.md` from the ledger. Later hunters read
  only that handoff for duplicate avoidance; they do not receive earlier candidates
  or reports.
- **Queue order**: severity first, then PoC readiness; timestamps (`claimed_at`,
  `updated_at`) are recorded for speed tracking. With `--sort-by-novelty`, confirmed
  findings that have an empty `corpus_context` come first; this is only a novelty
  signal for ordering PoC work and never bypasses the review gate.

## Time-box

- **T+0-10 min**: pin scope/commit, verify tracker record, split shards, launch at
  most two corpus hunters on the highest-risk shards.
- **During hunt**: after each candidate append, run fastlane; parent immediately
  starts PoC/wiki/review work on the top queue item. Do not wait for every shard to
  finish.
- **Cutoff**: stop discovering new roots when the deadline buffer is reached; finish
  evidence and submit manually. Respect the platform's closing time and edit rules.
- **After submission**: record reference/notes in fastlane, which updates the ledger
  and submitted handoff, then advance the tracker status (`running` -> `submitted`,
  or `active` while continuing bounty work).

## What remains forbidden

- No automated submission or emailing on the operator's behalf; submissions are
  manual after the review gate.
- No weakening of blind discovery: known issues/prior audits/corpus dedup are for
  report-time duplicate checking, not discovery prompts.
- No changes to the frozen evaluation baselines (e.g., TraitForge blind scores).
- Never modify target source to make a PoC pass; PoCs live only in allowed test
  paths.
