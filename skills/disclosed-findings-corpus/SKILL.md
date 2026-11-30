---
name: disclosed-findings-corpus
description: Ground hypothesis generation against a searchable corpus of past disclosed vulnerability findings (Web3 Audit Corpus: C4/Sherlock/Cantina/Spearbit/firm reports, DeFiHackLabs real exploit PoCs, Rekt post-mortems), for protocols where blind-only discovery risks missing known bug patterns. Run FIRST among the Category B pipelines in Step 5, or when the target uses a common DeFi primitive (vault, AMM, lending, bridge) that past disclosed bugs cover well.
---

# disclosed-findings-corpus

A Category B pipeline, same tier as pashov/trailofbits/kadenzipfel/etc. - it
produces a report and answers kritt.md rows exactly like those do. What makes
this one different: instead of a fixed, author-written checklist, it searches
a growing corpus of ~42,000 real disclosed findings (Web3 Audit Corpus:
Code4rena, Sherlock, Cantina, Spearbit, Trail of Bits, OpenZeppelin, Cyfrin,
Pashov and more) plus real exploit PoCs (DeFiHackLabs) and post-mortems (Rekt).

## Why this runs FIRST, alongside the blind pipelines

openaudit's own discovery-stays-blind rule (Step 7) exists because priming an
agent with "here's what this bug class looks like" risks severity anchoring
and pattern-matching laziness. That's a real risk for a strong model with its
own latent knowledge of bug patterns. It's a worse tradeoff for a WEAK model -
less to draw on without grounding means lower recall, not better judgment.

The fix here isn't to override the blind rule, it's to make this one
pipeline's hint-matching safe to combine with it: **a retrieved pattern is
never itself a finding.** You may only report ANSWERED if you can cite the
exact line(s) in THIS target's own code that cause the problem - restating
the retrieved pattern's description, with no line of the target's own code to
point to, is REFUTED or UNANSWERED, never ANSWERED. Run this pipeline FIRST
among the Category B agents, then the other blind pipelines; later agents must
not read this pipeline's report/candidates/ledger during Step 5. Let Step 5.5's
referee weigh all of them together, same as any other pipeline's candidates.

## Setup (once per machine, not per run)

Retrieval uses SQLite FTS5 from the Python stdlib - **no pip install, no
sklearn/scipy/numpy, no embeddings API**. Ingestion of Solodit/DeFiHackLabs
needs only `requests` (already in the openaudit venv); the optional Rekt
scraper additionally needs `beautifulsoup4`.

```bash
cd skills/disclosed-findings-corpus
python scripts/ingest/ingest_findings.py data/sample_findings.jsonl   # tiny starter set
python scripts/retrieval/index.py                                     # smoke-test FTS5 retrieval
```

Build the main corpus from the open Web3 Audit Corpus snapshot (no API key):

```bash
mkdir -p ~/.local/share/openaudit/corpus/web3-audit
cd ~/.local/share/openaudit/corpus/web3-audit
curl -L -C - -O https://github.com/DicksonWu654/web3-audit-corpus/releases/latest/download/findings.jsonl.gz
curl -L -O https://github.com/DicksonWu654/web3-audit-corpus/releases/latest/download/DATA_DICTIONARY.md
curl -L -O https://github.com/DicksonWu654/web3-audit-corpus/releases/latest/download/LICENSE-DATA.md
cd -

python scripts/ingest/sources/web3_audit.py
python scripts/ingest/ingest_findings.py data/web3_audit.jsonl
```

That keeps EVM-ish High/Medium/Critical findings with usable body text, maps
`vuln_leaf` to `bug_class`, infers `protocol_type`, and keeps the original
report URL; exact-content duplicates are dropped so top-k results stay distinct. Narrow it with `--firms code4rena sherlock cantina spearbit` or
probe with `--limit 1000`. The raw snapshot is ~97 MB compressed; the SQLite
DB with FTS is ~800 MB and lives at `data/findings.db` (gitignored). Re-run
the two scripts after a new release to refresh. Derived metadata is CC BY 4.0;
finding text stays with the publisher, so keep the URL with every citation.
The corpus is AI-extracted: verify the linked original before relying on a row.

Optional extra sources (each is independent):

```bash
export CYFRIN_API_KEY="..."   # solodit.cyfrin.io -> profile -> API Keys
python scripts/ingest/sources/solodit.py --impact HIGH MEDIUM --out data/solodit.jsonl
python scripts/ingest/sources/defihacklabs.py --since 2023-01 --out data/defihacklabs.jsonl
python scripts/ingest/sources/rekt.py --limit 50 --fetch-articles --out data/rekt.jsonl
```

**Classify a batch** (the Solodit/DeFiHackLabs/Rekt scripts leave
`bug_class`/`protocol_type`/`root_cause`/`pattern` empty on purpose - that's
your reasoning, not a second API call from inside the script; the Web3 Audit
adapter fills them from the corpus metadata and body text): read a batch of the output JSONL, and for
DeFiHackLabs records use `poc_source` (the real exploit code), for Rekt
records use `_article_text` - infer and fill in the schema fields yourself,
write the completed JSONL, then:
```bash
python scripts/ingest/ingest_findings.py data/your_classified_batch.jsonl
```
This is slow to do exhaustively (900+ DeFiHackLabs files, ~330 Rekt entries) -
classify a relevant slice (matching the target's protocol type) rather than
everything, and re-run as you classify more over time; `ingest_findings.py`
is append-only, so partial batches accumulate.

**Blind-eval note:** when replaying a contest, do not query this corpus for
that contest/firm during discovery. The corpus contains many C4/Sherlock
contests, so use the repeatable exclusions on `query.py` (and on the index
constructor for scripts) until `candidates.csv` is written:

```bash
python scripts/retrieval/query.py "share inflation" --exclude-protocol Vultisig --exclude-url 2024-06-vultisig
```

`--firms` on ingest is too coarse for a replay (it drops the whole firm);
prefer target/project + contest-slug exclusion. The corpus is for Step 5's
first Category B pass and Step 7 dedup; it is not a substitute for the other
blind discovery pipelines.

**Refresh:** `web3_audit.py` reads the release file and writes a filtered
JSONL; `ingest_findings.py` appends by `source_id` (the Web3 adapter maps
`finding_uid` into it) and rebuilds the on-disk FTS tables (`hint_fts`,
`dedup_fts`). Queries are milliseconds after that.

## Running this pipeline on a target

For **every** in-scope function (same scope as every other Category B
pipeline, from SCOPE.md / in-scope-files.txt) - not only the suspicious ones.
Retrieval coverage is part of audit coverage.

1. **Query for hints**, scoped by the target's protocol type:
   ```bash
   python scripts/retrieval/query.py "deposit mints shares, asset donated directly to vault" --protocol-type vault --top 3
   ```
   This returns the closest patterns, each with severity/bug_class/root_cause/
   preconditions. Write the query as a plain description of what THIS code
   does (its behaviour), not as a bug name - you are asking "what does code
   shaped like this break as elsewhere?", not "confirm my hypothesis".

   **At minimum, one query per function.** Use the function's own behaviour
   plus the applicable lifecycle edges:
   - state transition: initialize / launch / migrate / lock / vest / finalize
   - external calls, price or liquidity reads, oracle use
   - accounting: shares, fees, remainder, rounding, checkpoint updates
   - access: who can call, whitelist/role/membership checks, default/zero index
     or empty-membership behavior
   - token semantics: transfer, approve, burn, ERC721 ownership/cap
   - shared-state: one aggregate position/pool serving multiple users
   - launch/initial liquidity: who sets the first price, one-sided liquidity,
     exact-price/tick checks, and whether the first actor can block later users

   A query that returns no useful hit still gets a `no-hint` ledger row; it
   is evidence of coverage, not a reason to skip the function.

2. **Write the hint-triage ledger as you go** (mandatory):
   `out/{slug}/reports/disclosed-findings-corpus.hints.csv`.
   Every top-k hit gets an outcome, and every in-scope function gets at least
   one row. Nothing is dropped silently.
   Start from `templates/hint-ledger.sample.csv`. Header:
   ```csv
   unit_key,function,file,line,query,hint_rank,hint_title,hint_source,hint_url,outcome,citation,candidate_id,reason
   ```
   Outcomes:
   - `applied` - a candidate; requires `candidate_id` and a real `file:line`
   - `refuted` - the target has a blocking line; requires that `file:line` and reason
   - `unrelated` - same shape, different failure; requires a reason, and is **not
     allowed for rank-1 or high-risk hints** (liquidity, fee, oracle, whitelist,
     initialize/launch, overflow, reentrancy, share, withdraw, lock, approval,
     bypass, DoS). Those must be `refuted` with a blocking line, `applied`, or a LEAD.
   - `no-hint` - query ran, corpus had no useful hit
   - `pending` - allowed while working; **never** at referee time
   Do not delete or rewrite old rows; append. Stable `unit_key` = the
   `functions.csv` key (`Contract.function`) is best.

3. **Decide if a hint applies**, with the hard citation rule from above. For
   each retrieved hint, ask: does this target's code have a LINE that causes
   the same failure, not just a resemblance in shape? If yes, it becomes a
   finding candidate with a cited line. If no, mark it `refuted`/`unrelated`
   with the blocking line/reason. A related pattern you cannot yet disprove
   is a LEAD, not a silent drop.

4. **Write findings** to `out/{protocol_slug}/reports/disclosed-findings-corpus.md`,
   following the same canonical schema every other Category B pipeline uses
   (id, source_pipeline, severity_claim, vulnerability_type, file, line,
   summary, malicious_actor, trigger_flow, malicious_input_example,
   exploitable) - `source_pipeline: disclosed-findings-corpus`, plus note
   which retrieved finding (title + original source) grounded each one, for
   the referee's dup-risk reasoning later. Include the ledger summary
   (`rows`, `covered`, `applied`, `refuted`, `unrelated`, `no-hint`,
   `pending=0`) and any high-risk function with only `no-hint`.

   **Race mode / split hunters:** when the orchestrator assigns
   `fastlane/scope-{N}.txt`, write candidates to
   `out/{protocol_slug}/candidates.corpus-{N}.csv` and the hint ledger to
   `out/{protocol_slug}/reports/disclosed-findings-corpus.hints-{N}.csv`.
   Never write to the shared `candidates.csv`; two hunters must not overwrite
   each other. Use those exact paths in the validator below.

5. **Answer kritt.md rows** exactly like every other Category B pipeline does
   in Step 5 - this pipeline's angle is an ADDITIONAL vote on Tier S rows, not
   a replacement for whichever pipeline already answered a row.

## Validate the ledger before handing off

```bash
python scripts/validate_hint_ledger.py \
  --ledger out/{slug}/reports/disclosed-findings-corpus.hints.csv \
  --functions out/{slug}/kb/functions.csv \
  --candidates out/{slug}/candidates.csv \
  --target-root /path/to/target
```

For a split hunter, substitute `candidates.corpus-{N}.csv` and
`disclosed-findings-corpus.hints-{N}.csv` for the shared paths, and add
`--scope-file out/{slug}/fastlane/scope-{N}.txt` so coverage is checked only
against your half of the target.

It fails on: missing in-scope function coverage, `pending`, a blank query,
`applied` without a candidate/citation, `refuted` without a blocking citation
or reason, a top-ranked/high-risk hint marked `unrelated`, a citation line that
does not exist, and (when candidates.csv is supplied) an `applied` id that is
not in the candidate set. A green ledger is required before the Step 5.5
referee can call this pipeline complete.

## Dedup search is a SEPARATE job from hint search - don't conflate them

`hint_search()` above is abstract pattern matching, used during discovery.
This corpus is ALSO useful for Step 7's existing-audit-report search, but
that's a different query:
```bash
python scripts/retrieval/query.py "oracle spot price used for collateral, no TWAP" --dedup --protocol-name MyProtocol --top 5
```
`dedup_search` is scoped to the SAME named protocol (protocol-name substring,
so `Tornado` matches `Tornado.Cash`/`Tornado Blast` variants), used at
confirm/report time only, same blind-discovery-stays-blind rule as Step 7
already follows. Don't call it during Step 5 - that's exactly the anchoring
risk the blind rule protects against; it belongs in Step 7, alongside
everything else Step 7 already does.

## What this pipeline does NOT do

No LLM calls happen inside any script here - every classification and every
"does this hint apply" judgment is your own reasoning, using whatever model
is running this session. Retrieval is SQLite FTS5 bm25 (zero API calls, zero
third-party deps). There is no embeddings backend; if you later want semantic
search, add it as a separate opt-in module rather than making it the default.

## Honesty notes carried over from where these scripts came from

- `scripts/ingest/sources/solodit.py`: the request side (endpoint, header,
  rate limit) is built from Cyfrin's documented spec; the exact response
  field names are undocumented, so the mapping is defensive and logs the
  first result's raw keys - check that output on your first real run.
- `scripts/ingest/sources/rekt.py`: the leaderboard's content was confirmed
  real; its HTML selectors are inferred from rendered content, not verified
  byte-for-byte against raw HTML. Run `--limit 3` first and check the output.
- `scripts/ingest/sources/defihacklabs.py`: tested against the real repo,
  ~75-86% header-parse coverage depending on date range; `poc_source` (the
  actual exploit code) is kept for every file regardless of header-parse
  success.
- `scripts/ingest/sources/web3_audit.py`: the release is AI-assisted
  extraction/classification with measured error rates; some publisher bodies
  are withheld. Every row keeps `source_url`, and `as_dedup_record()` prints
  it. A corpus hit is a hint, never a finding.
