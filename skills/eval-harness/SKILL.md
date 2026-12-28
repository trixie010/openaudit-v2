---
name: eval-harness
description: Run openaudit BLIND against past Code4rena contests with known High/Medium findings and score recall, false positives, and duplicate submissions. Use when measuring audit-pipeline quality, regression-testing prompts, or tuning for fewer duplicates and higher unique-finding recall. Ground truth = code-423n4/<contest>-findings (report.md + data/*.json); produced findings = out/<slug>/candidates.csv.
---

# eval-harness

A meta-tool, **not** an audit pipeline. It answers "is openaudit actually finding
the real bugs, and how many junk/duplicate submissions is it producing?" by
replaying past contests where the answer key is public.

It is deliberately **outside** the Category B roster and must never run during a
live audit - it would leak the answer key into a blind run.

## Why Code4rena

Every C4 contest ends with a `code-423n4/<YYYY-MM>-<name>-findings` repo that ships:

- `report.md` - the official, **deduped** report: `## [[H-01]/[M-01]] Title` sections
  with Impact / Proof of Concept / Mitigation, and YAML front-matter (`slug`,
  `title`, `date`, `contest`). This is the answer key.
- `data/<warden>-<issue>.json` - every individual submission: `{risk, title,
  issueId, originalIssueId, ...}` where `risk` is `3`=High, `2`=Medium, `Q`=QA.
  `originalIssueId` maps duplicates to one root, so we can measure duplicate rate.

No API key, no live code4rena.com - repos are on GitHub and fetched with `git`.

## Produced artifact

openaudit writes `out/<slug>/candidates.csv` (canonical schema from
`skills/openaudit/templates/candidates.sample.csv`). The harness scores that,
falling back to the final report only if the CSV is absent.

## Workflow

```bash
# 1. Fetch answer key + target (reuse local clones with --findings-src / --target-src)
python scripts/evalctl.py fetch 2024-07-reserve --workdir ~/openaudit/eval-runs/2024-07-reserve

# 2. Print the BLIND brief and run openaudit on target/ in a SEPARATE session.
#    IMPORTANT: run with the answer key out of sight (see "Blindness" below).
python scripts/evalctl.py blind 2024-07-reserve --workdir ~/openaudit/eval-runs/2024-07-reserve
#    ... operator runs /openaudit against target/, producing out/<run-slug>/candidates.csv

# 3. Parse produced findings
python scripts/evalctl.py parse 2024-07-reserve \
  --workdir ~/openaudit/eval-runs/2024-07-reserve \
  --candidates ~/openaudit/out/<run-slug>/candidates.csv

# 4. Score (deterministic shortlist; optional LLM tie-break via --judge-cmd)
python scripts/evalctl.py score 2024-07-reserve \
  --workdir ~/openaudit/eval-runs/2024-07-reserve \
  --threshold 0.34 --judge-floor 0.18
```

Outputs, under `--workdir`:

| Path | Meaning |
|---|---|
| `_answer_key/ground_truth.jsonl` | unique H/M answer key (title, severity, body, issue URL) |
| `_answer_key/meta.json` | slug/title/date/contest + counts + dup stats |
| `target/` | blind source tree (git clone at HEAD) |
| `produced.jsonl` | normalized produced findings |
| `score.json` | machine-readable metrics (including `matched_gt_ids` / `missed_gt_ids`) |
| `baseline.json` | pinned score to regress against (from `evalctl.py baseline`) |
| `scorecard.md` | human scorecard (missed GT, FPs, duplicates) |
| `missed-roots.md` | unmatched roots + nearest produced row (from `evalctl.py misses`) |
| `funnel.md` / `funnel.json` | surfaced vs promoted recovery stages (from `evalctl.py funnel`) |
| `BLIND_BRIEF.md` | scope + rules handed to the audit run |

## Regression gate (run before AND after every pipeline change)

The scorer is only useful if a change cannot silently trade recall for precision. Pin a run you
have inspected, then make every subsequent change prove itself against that baseline:

```bash
# Pin the current scored run (do this only after reading scorecard.md)
python scripts/evalctl.py baseline 2024-07-reserve \
  --workdir ~/openaudit/eval-runs/2024-07-reserve --note "pre-krait-ports"

# ...change prompts/gate, re-run the SAME contest blind, parse + score...

# Nonzero exit on: any new false positive, >2pp recall drop, any new submit overclaim,
# or any newly missed answer-key root (root swaps count even when recall is flat)
python scripts/evalctl.py regress 2024-07-reserve \
  --workdir ~/openaudit/eval-runs/2024-07-reserve
```

### Missed-root map

`score.json` records matched/missed root IDs, and `regress` fails when a root
that was matched at baseline is missed now - percentage recall alone hides a
one-for-one swap. `score` also records artifact warnings when the 8.6/8.7/8.8
trigger attestations in `cross-cutting.md` are missing or malformed, when a
triggered pass report is absent, or when `dismissal-ledger.csv` fails
`dismissal_lint.py --target-root`. After scoring, write the diagnostic map:

```bash
python scripts/evalctl.py misses 2024-07-reserve \
  --workdir ~/openaudit/eval-runs/2024-07-reserve
```

It lists every unmatched H/M root with its nearest produced row and marks
`cosine-near` (diagnostic cosine >= 0.10) versus `no near row`. Cosine-near is
a shortlist for inspection, not evidence the root was found; confirm with the
code anchor or judge. A root with no near row is a discovery gap; a
cosine-near root may still be a referee/PoC gap. Missed roots are regression
targets, never backfilled into the frozen set.

### Two-stage recovery funnel

Recall alone hides whether a miss was discovery or promotion. After a run, write
a surfacing ledger and score the two stages separately:

```bash
python scripts/evalctl.py funnel 2024-07-reserve \
  --workdir ~/openaudit/eval-runs/2024-07-reserve \
  --ledger skills/eval-harness/tests/fixtures/traitforge-funnel.csv
```

The ledger columns are `gt_id,severity,surfaced,promoted_raw,promoted,poc,anchor`.
`surfaced` means the mechanism appeared at all, even if dismissed; it is a
human/ledger judgment, not a cosine score. `promoted_raw` is the pre-audit H/M
filter and `promoted` is after re-adjudication. A promoted row without an anchor
is rejected, and `promoted=1` requires `surfaced=1`. The output reports surface
rate, raw promotion rate, reviewed promotion rate, PoC rate and end-to-end rate,
overall and per severity.

The TraitForge fixture is the calibration point: **12/15 surfaced, 0/12 promoted
raw, 12/12 promoted after audit, 12/12 PoC-backed**. Success on the next blind
run is fewer unanchored dismissals at the same surface rate, not a higher
assisted promotion number.

Rules:
- **Never baseline a run you have not reviewed.** A bad run pinned as "good" turns the gate into
  a ratchet toward the wrong behavior.
- **Re-run the same contest and a held-out contest.** The same-contest replay proves nothing
  regressed; the held-out contest proves the change generalizes. Do not tune on one and call it
  a result.
- **New false positive = hard fail**, not a tradeoff. A recall gain bought with FPs is not a gain
  under C4/Sherlock duplicate and validity rules.
- `duplicates` increases are a warning today; treat them as blocking once the roster settles.

## Metrics (how to read the scorecard)

- **Recall (all)** = unique GT H/M matched by ANY produced row / total GT H/M.
  "Did openaudit surface the bug at all?"
- **Recall (PoC-backed)** = same, restricted to produced rows that are BOTH
  confirmed (`status=confirmed-*` or `referee_verdict=CONFIRMED`) AND backed by a
  PoC (`poc_status` marks executable/differential/written/passing/verified/poc).
  This is the submission-grade metric.
- **Recall (read-confirmed)** = same, restricted to confirmed rows regardless of
  PoC. The gap vs PoC-backed = findings that look right but are unproven.
- **Precision (PoC-backed / read-confirmed)** = aligned submitted H/M / all such
  H/M. Low value = many false positives reaching that grade. Only PoC-backed rows
  should be treated as real submissions; `confirmed-read` is never submittable.
- **Duplicates** = extra aligned produced rows beyond the first per GT root.
  This is the metric to minimize; it maps to C4/Sherlock duplicate penalties.
- **Per-severity recall** = separate High vs Medium recall (missing Highs hurts most).
- **Per-severity PoC-backed recall** = the same split at submission grade. A 100%
  High recall that is only read-confirmed is not a 100% High submission result.
- **PoC-backed coverage** = produced PoC-backed H/M / produced read-confirmed H/M.
  Low coverage = the pipeline is producing plausible-but-unproven findings. Use it
  to separate discovery quality from verification throughput before tuning either.
- **Submission overclaims** = H/M rows marked `submission_advice=submit` that are
  not PoC-backed. This must be 0; any other value means the run is claiming a
  submission-grade result without the required evidence.

Matching is a deterministic TF-IDF shortlist (cosine over title+body vs
title+summary+trigger). Each GT is matched by its best produced row; produced rows
above `--threshold` align to their best GT. Rows in `[--judge-floor, --threshold)`
are judged against the **top-k** GT candidates (`--topk`, default 5), not only the
single best cosine: a true root often sits just below an unrelated high-similarity
row. Pass `--judge-cmd` to enable the judge. Every alignment records
`via=threshold|judge|manual` and the judge reason in `score.json` and
`scorecard.md`; decisions are cached in `<workdir>/judge-cache.json`.

If a reviewed pair is still wrong (the judge can conflate two similar roots), put
it in `<workdir>/match-overrides.json`:

```json
{"C-001": {"gt_id": "H-04", "reason": "generation-reset root, not the mintWithBudget root"}}
```

Overrides bypass cosine/judge for that produced row and are reported as
`via=manual`; they are for inspected matches only, never for tuning a score
before reading the scorecard.

### Report the discovery roster

`parse` carries `source_pipeline`, and every `score.json` / `scorecard.md`
lists the pipelines that produced the candidates. A score from a partial roster
is a partial score: state the roster next to the recall number ("40%, four
pipelines, cross-cutting/accounting passes not run"). Do not compare a subset
replay against a full-roster baseline without saying so.

### Threshold calibration (read before tuning)

Absolute cosine thresholds do NOT port across contests - GT body length and wording dominate.
C4 `report.md` bodies also start with a multi-KB "Submitted by ... also found by ..."
attribution list, which alone can push a correct pair below 0.1. Observed on blind replays:

| Contest | Correct-pair sims | Best false sim | Gap-midpoint |
|---|---|---|---|
| 2024-06-vultisig | 0.181-0.242 | 0.151 | ~0.17 |
| 2024-05-munchables | 0.141-0.230 | 0.121 | ~0.13 |
| 2024-07-traitforge | 0.090-0.230 | ~0.10 | ~0.10 |

A best-vs-second margin rule was also tried and rejected: a false pair scored ratio 2.64 while a
true pair scored 1.11. So do not tune a new global threshold on one contest and call it a score -
report the default run AND the judged/top-k run, and inspect the matched-pairs table. Any threshold
that recovers the true pairs on these runs is post-hoc; treat it as diagnostic, not a general default.

### `--judge-cmd` protocol

The command is run once per borderline pair on stdin as JSON:

```json
{"produced": {...}, "truth": {...}, "similarity": 0.27}
```

and must print `{"match": true|false, "reason": "..."}` on stdout.

A bundled OpenAI-compatible judge is included:

```bash
export JUDGE_BASE_URL=https://api.openai.com/v1   # any compatible endpoint
export JUDGE_API_KEY=...
export JUDGE_MODEL=gpt-4o-mini                    # optional
python skills/eval-harness/scripts/evalctl.py score <slug> \
  --judge-cmd "python3 skills/eval-harness/scripts/judge_llm.py"
```

Smoke-test the plumbing without a network call with `judge_llm.py --self-test`; pointing
`--judge-cmd` at that mode confirms evalctl invokes the judge and consumes its verdict.
Any other command that follows the protocol also works.

### `opencode run` backend (no separate API key)

`judge_opencode.py` classifies with a no-tool opencode agent, reusing the provider and auth
already configured for opencode. Install the agent once (the repo copy is the source of truth):

```bash
ln -s "$PWD/skills/eval-harness/agents/eval-judge.md" \
      ~/.config/opencode/agents/eval-judge.md
```

Then:

```bash
export JUDGE_OPENCODE_MODEL=<provider/model>   # optional; default = opencode's configured model
python skills/eval-harness/scripts/evalctl.py score <slug> \
  --judge-cmd "python3 skills/eval-harness/scripts/judge_opencode.py"
```

The agent deliberately pins no model, so it uses opencode's configured default. `opencode run`
is a fresh process, so that is the config default rather than the model currently selected in a
TUI; set `JUDGE_OPENCODE_MODEL` (or pass `--model`) to follow your current pick without editing
the agent. The wrapper runs `opencode run --pure` in a scratch dir and disables MCP for the judge
process (`--with-mcp` keeps it). The agent must keep `read` allowed: denying it makes
`opencode run` hang before the model call. Smoke-test with `judge_opencode.py --self-test`
(no model call) or inspect the command with `--dry-run`.

If the judge fails, the pair stays unmatched (deterministic result is the floor).

## Corpus A/B probe (prep, run after the blind candidates exist)

The corpus contains many past C4/Sherlock contests, including these eval targets. Do **not**
query it during discovery for an eval run. After `candidates.csv` is written, this probe
measures whether the corpus would have been useful and confirms the exclusions are working:

```bash
# default excludes the contest's title + slug (zero-leakage probe)
python skills/eval-harness/scripts/corpus_probe.py 2024-06-vultisig \
  --workdir ~/openaudit/eval-runs/2024-06-vultisig

# leakage baseline: intentionally leave the target's own rows in
python skills/eval-harness/scripts/corpus_probe.py 2024-06-vultisig \
  --workdir ~/openaudit/eval-runs/2024-06-vultisig --no-meta-excludes
```

It writes `<workdir>/corpus_probe.md` + `.json`:

- The default query is title-only (best signal/speed). Add `--body-chars 400` only if you want
  more context; long answer-key bodies add common-word noise and slow FTS.
- `gt_with_hits` / `gt_total` = retrieval ceiling, **not** recall. Read the markdown and judge
  whether a hint is actually relevant to the answer-key finding.
- `same_contest_hits_with_exclusions` must be `0`. `leakage_without_exclusions` must be `>0` for
  a contest that is in the corpus, proving the check is live.
- The real A/B is still a full blind replay with and without `disclosed-findings-corpus` in the
  pipeline roster, scored with `evalctl.py`. Compare recall (all + High), read-confirmed
  precision, and duplicate count. Do not tune on one contest.

## Blindness (critical)

The answer key must not reach the auditing agent, or the score is meaningless.
The harness keeps it in `_answer_key/` inside the workdir, but a strong model can
snoop sibling paths. For a **clean** measurement, either:

1. copy only `target/` to a separate machine/user/session and run openaudit there, or
2. fetch the answer key into a workdir sibling the audit session is told not to read
   (the `blind` brief states this explicitly), or
3. run `fetch --skip-target`, audit a pre-existing clean clone, and score later.

`blind` refuses to print the answer key and only surfaces scope + target path.

## Notes / limitations

- C4 `report.md` is already deduped; `data/*.json` is used for duplicate *statistics*,
  not to inflate the key.
- Some contests ship an empty High set (`2024-07-reserve` = 0 High / 7 Medium); read
  per-severity recall, not just the total.
- The target clone is `code-423n4/<slug>@HEAD` (C4 freezes these post-contest). Record
  the cloned SHA in `meta.json` for reproducibility.
- This harness scores *findings discovery*, not report prose quality.
