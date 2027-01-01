# Audit Pipeline Reference

This file describes how an AI agent should run each audit skill pipeline.
Each pipeline is a combination of tools (Slither, Aderyn, Semgrep, Wake detectors),
AI-driven methodology skills (structured markdown prompts the agent follows),
and the Category C fuzzing executor (Recon Magic + Chimera + Medusa + Echidna).

## Pipeline Categories

### Category A: Static Analysis Tools (automated)

These pipelines run external binaries on the source code. They produce machine-readable output
that the agent parses and includes in the report.

| Pipeline | Tool | Command | Output |
|----------|------|---------|--------|
| Slither | Python static analyzer | `uv run slither {src_dir} --json {output}.json` | JSON with detectors, severity, locations |
| Aderyn | Rust static analyzer | `aderyn {src_dir} --output {output}.md` | Markdown report with H/L findings |
| Semgrep | Pattern matching | `uv run semgrep --metrics=off --config "r/solidity" --json {src_dir}/ > {output}.json` | JSON with rule matches |
| Wake detectors | Ackee Python static analyzers | `uvx wake-exec detect {src_dir}` | independent detector signal (different authors than Slither); do NOT adopt Wake's compile/test stack |

**Important**: The source directory must be a git repository for Semgrep to scan files.
Run `git init && git add -A && git commit -m init` in the source dir if needed.

**Solc version**: Match the compiler version used by the contract (check `pragma solidity` lines).
Install with: `uv run solc-select install {version} && uv run solc-select use {version}`

### Category B: AI-Driven Methodology Skills (agent reads and follows)

These are structured markdown prompts. The agent reads the skill file and follows
the methodology step by step against the downloaded source code. **No external tools needed** —
the agent performs the analysis using its own reasoning over the code.
Every Category B agent additionally carries the KRITT ledger duty (SKILL Step 5): tier S rows
answered per pipeline, tier M cleared once per mechanism family, role-gate refutations only via
the 3-part bypass sub-check - and all output via the canonical finding schema + task-registry
resumability (subagent-protocol.md).

Each skill targets different vulnerability classes and uses different techniques.
Running all of them provides defense-in-depth: what one misses, another catches.

**Mandatory Category B launch order**: Pipeline numbers are stable IDs, not launch order.
Pipeline 10.5 `disclosed-findings-corpus` is the FIRST Category B agent, before Pipeline 4
Pashov and every other Category B skill. Let it write its candidates + validated hint ledger
first, then start Pashov. Later Category B agents must not read its report/candidates/ledger
during Step 5; the corpus pipeline remains an independent vote for Step 5.5. This ordering is
a scheduling rule, not a blind-rule exception.

### Category C: Fuzzing Executor (Recon Magic + Chimera + Medusa + Echidna)

See [fuzzing-pipeline.md](./fuzzing-pipeline.md) for the full operating procedure and
[`../fuzzing/SKILL.md`](../fuzzing/SKILL.md) for the reviewed invariant/property-QA, harness,
campaign, and triage guidance (required in bounty/full). Runs as a PARALLEL track to A and B
(never gates them, never gated by them) on the night shift. Feeds the shared
`out/{protocol_slug}/candidates.csv`; violations become Foundry PoC skeletons via `runes`
(Enigma-Dark) and then face the Step 5.5 referee like everything else.

---

## Solidity-Applicable Pipelines (run all of these for EVM audits)

### Pipeline 0: Knowledge Base (Stage 0.5 - runs BEFORE all others)
- **Repo**: built-in stage; graph layer from deps/chainscope, manifest from slither Python API
- **Type**: prerequisite for Categories B and C
- **What it produces** (10 artifacts, out/{slug}/kb/): MECHANICAL: functions.csv (canonical,
  compiler-grounded manifest), graph-functions.csv (parser layer), chainscope.db (queryable
  graph), slither-manifest.json (raw slither run; detectors also feed Category A),
  dependency-map.md (per-function reads/writes/calls from the graph), reconciliation.md
  (compiler-vs-parser diff; parser gaps flagged). AGENT-GENERATED: function-docs.md,
  access-control.md (role matrix), invariants.md (properties tagged with recon-magic classes:
  PROFIT/CANARY/WTOK/ACCUM/STATE_MACHINE/FEE_VOL/DOOMSDAY/NEGATIVE), kritt.md (KRITT question
  ledger, two tiers via templates/kb_kritt.py: TIER M mechanical family-aggregated rows from the
  graphs - slot-writer, external-call, sink, gate-bypass, parser-gap, floor-not-cap; TIER S
  semantic rows from invariants.md - graph-invisible, per-pipeline, where Highs live. 30+ is a
  FLOOR; the run is not done while rows stay UNANSWERED; role-gate refutations require the
  3-part bypass sub-check)
- **Why**: anti-skimming. Every later agent cites KB entries instead of re-reading raw code, and
  every report must end with BOTH a per-function coverage matrix checked against functions.csv AND
  a kritt question ledger where every question is ANSWERED / REFUTED (with blocking line) /
  UNANSWERED (re-queued) - completion is gated on the ledger, not on "feeling done".
- **Structural graph layer - ChainScope** (`deps/chainscope`): `cs_profile.py {src} --strategy
  bounty --json`, then cs_paths/cs_sinks/cs_state/cs_trace/cs_cross/cs_summary answer: riskiest
  functions, who writes balance slots, deposit->delegatecall paths, trust-boundary crossings,
  production-vs-research provenance. Outputs: priority order for fuzz target-functions.json +
  property targets for the KB (its own README is honest: "Map, not researcher").

### Pipeline 1: Slither (static analysis)
- **Repo**: Built-in (pyproject.toml dependency)
- **Type**: Category A — automated tool
- **What it finds**: Reentrancy, uninitialized variables, shadowing, unchecked calls, compiler bugs
- **Run**: `uv run slither {src_dir} --json {output_dir}/slither-output.json`
- **Parse**: Group findings by impact (High/Medium/Low/Informational), filter out Informational

### Pipeline 2: Aderyn (static analysis)
- **Repo**: Installed via `cargo install aderyn`
- **Type**: Category A — automated tool
- **What it finds**: Unsafe casting, unprotected initializers, centralization risks, locked ether
- **Run**: `aderyn {src_dir} --output {output_dir}/aderyn-report.md`
- **Note**: May panic on non-standard version strings — the report is still generated before the panic

### Pipeline 3: Semgrep (pattern matching)
- **Repo**: Built-in (pyproject.toml dependency)
- **Type**: Category A — automated tool
- **What it finds**: Gas optimizations, unsafe patterns, coding style issues
- **Run**: `uv run semgrep --metrics=off --config "r/solidity" --json {src_dir}/ > {output_dir}/semgrep-results.json`
- **Important**: Always use `--metrics=off` to prevent telemetry

### Pipeline 4: Pashov Solidity Auditor (AI methodology, v4.1)
- **Repo**: `deps/pashov-skills/`
- **Type**: Category B — AI-driven methodology
- **Launch position**: SECOND Category B agent, only after Pipeline 10.5's corpus candidates +
  validated hint ledger are written. Never start Pashov ahead of the corpus pass.
- **What it finds**: Business logic bugs, attack vectors across 12 specialist agent lenses
- **Skill file**: `deps/pashov-skills/solidity-auditor/SKILL.md`
- **How to run**:
  1. Read `deps/pashov-skills/solidity-auditor/SKILL.md` completely (462 lines; it is an
     orchestrator contract, not a checklist)
  2. Discover in-scope files with the exact `find` command the skill mandates — use Bash `find`,
     with `-type f` (Hardhat writes build artifacts into directories named `Contract.sol/`)
  3. Discover the agent roster from `deps/pashov-skills/solidity-auditor/references/hacking-agents/`
     — 12 specialist agents (`access-control`, `asymmetry`, `boundary`, `economic-security`,
     `execution-trace`, `first-principles`, `flow-gap`, `invariant`, `math-precision`,
     `numerical-gap`, `periphery`, `trust-gap`) plus `shared-rules.md`
  4. Read the shared prep set in one batch: `references/agent-prompts.md`, `references/judging.md`
     (confidence threshold `75`), `references/report-formatting.md`, `references/report-language.md`
  5. Spawn the 12 agents in parallel, one agent per hacking-agents file, each armed with
     `shared-rules.md`. If parallel agents are unavailable, run them sequentially per file
  6. For loop mode (`--loop [N]`, default 3): each pass is told what earlier passes found; runs
     write `run-{n}.md` markers, dedupe + gate-evaluate per pass (`references/dedup-and-assembly.md`)
  7. **The report is assembled by shell, not by the model.** Turn 5 runs
     `deps/pashov-skills/solidity-auditor/references/assemble.sh --dir .solidity-auditor/runs/{stamp}`
     which writes `{dir}/full-report.md`. Do NOT compose or reword a report yourself — the
     assembler is the only report producer and its structure check surfaces unreadable blocks
  8. Read the assembled `full-report.md` and summarise it into `{output_dir}/pashov-skills.md`,
     preserving the assembler's confidence scores, `seen in k/N runs`, and `NEW`/`KNOWN` memory tags
- **In-scope files**: All `.sol` files EXCEPT dependency/build dirs (`node_modules/`, `lib/`,
  `artifacts/`, `cache/`, `out/`, `broadcast/`, `coverage/`, `typechain*/`) and non-production
  (`interfaces/`, `mocks/`, `test/`, `*.t.sol`, `*Test*.sol`, `*Mock*.sol`). **Deploy scripts
  stay in scope** (`script/`, `deploy/`, `*.s.sol`) — they set constructor args and hand over
  ownership, so they carry real bugs. An explicitly named file on the command line is always
  scanned regardless of the exclude pattern
- **Output**: Assembled at `.solidity-auditor/runs/{stamp}/full-report.md`; summarised to `{output_dir}/pashov-skills.md`
- **Note**: v4 replaced the old `references/attack-vectors/attack-vectors-{1,2,3,4}.md` scheme
  with the 12 `hacking-agents/` files and dropped the mandatory marker protocol in favour of
  shell assembly. Follow the current `SKILL.md`, not earlier descriptions of 4 attack-vector files

### Pipeline 5: SCV-Scan / kadenzipfel (AI methodology)
- **Repo**: `deps/kadenzipfel-scv-scan/`
- **Type**: Category B — AI-driven methodology
- **What it finds**: 36 specific vulnerability types from a curated database
- **Skill file**: `deps/kadenzipfel-scv-scan/SKILL.md`
- **How to run**:
  1. Read `deps/kadenzipfel-scv-scan/SKILL.md`
  2. **Phase 1**: Read `deps/kadenzipfel-scv-scan/references/CHEATSHEET.md` — memorize all 36 patterns
  3. **Phase 2a**: Grep-scan the source code for trigger patterns from the cheatsheet
  4. **Phase 2b**: Semantic read-through of source code for logic patterns
  5. **Phase 3**: For each candidate, read the full reference file (e.g. `references/reentrancy.md`)
     and walk through Detection Heuristics and False Positive conditions
  6. **Phase 4**: Report confirmed findings only
- **Output**: Write to `{output_dir}/kadenzipfel-scv-scan.md`

### Pipeline 6: Forefy Smart Contract Audit (AI methodology)
- **Repo**: `deps/forefy-context/`
- **Type**: Category B — AI-driven methodology
- **What it finds**: Protocol-specific vulnerabilities, cross-contract issues, economic attacks
- **Skill file**: `deps/forefy-context/skills/blockchain/smart-contract-audit/SKILL.md`
- **How to run**:
  1. Read `deps/forefy-context/skills/blockchain/smart-contract-audit/SKILL.md`
  2. Detect protocol type (DEX, lending, pool, governance, etc.)
  3. Read language-specific checks from `deps/forefy-context/skills/blockchain/smart-contract-audit/solidity-checks.md`
  4. Read vulnerability patterns from `deps/forefy-context/skills/blockchain/smart-contract-audit/reference/solidity/`
  5. Follow the 5 audit layers: protocol → economic → access control → integration → technical
  6. Apply the multi-expert framework from `deps/forefy-context/skills/blockchain/smart-contract-audit/multi-expert.md`
- **Output**: Write to `{output_dir}/forefy-context.md`

### Pipeline 7: QuillAI Behavioral State Analysis (AI methodology)
- **Repo**: `deps/quillai-qs-skills/`
- **Type**: Category B — AI-driven methodology
- **What it finds**: State invariant violations, economic exploits, access control gaps
- **Skill file**: `deps/quillai-qs-skills/plugins/behavioral-state-analysis/skills/behavioral-state-analysis/SKILL.md`
- **How to run**:
  1. Read the SKILL.md above
  2. Classify the contract type (DEX, lending, vault/pool, utility, governance, etc.)
  3. Select relevant threat engines based on contract type
  4. **Phase 1**: Behavioral decomposition — extract states, invariants, roles, value flows
  5. **Phase 2**: Threat modeling with Economic, Access Control, State Integrity engines
  6. **Phase 3**: Exploit verification — build attack sequences for Critical/High
  7. **Phase 4**: Confidence scoring
- **Additional QuillAI plugins to run** (each has its own SKILL.md in `plugins/{name}/skills/{name}/`):
  - `reentrancy-pattern-analysis` — all reentrancy variants
  - `oracle-flashloan-analysis` — price manipulation, flash loans (if protocol uses oracles)
  - `proxy-upgrade-safety` — storage collisions, function clashing (if proxy pattern detected)
  - `external-call-safety` — unsafe calls, fee-on-transfer tokens
- **Output**: Write to `{output_dir}/quillai-qs-skills.md`

### Pipeline 8: Auditmos DeFi Checklists (AI methodology)
- **Repo**: `deps/auditmos-skills/`
- **Type**: Category B — AI-driven methodology
- **What it finds**: DeFi-specific vulnerabilities across 14 categories
- **How to run**:
  1. Read `deps/auditmos-skills/skills/always-checklist.md` — the master checklist
  2. Based on the protocol type, read the relevant domain-specific skill:
     - Pool/vault → `audit-staking/`, `audit-slippage/`
     - Lending → `audit-lending/`, `audit-liquidation/`, `audit-liquidation-calculation/`
     - Oracle-dependent → `audit-oracle/`
     - Has signatures → `audit-signature/`
     - Math-heavy → `audit-math-precision/`
     - General → `audit-reentrancy/`, `audit-state-validation/`
  3. For each applicable skill, read its checklist.md and systematically verify each item
- **Output**: Write to `{output_dir}/auditmos-skills.md`

### Pipeline 8.5: Cross-cutting checks (mandatory, every target)
Six cheap generic passes that keep paying off. Run them in every mode regardless of protocol
type; they are independent of the AI checklists. Write results to
`{output_dir}/cross-cutting.md` with one row per checked call/feature:
`location | check | result | finding-id`. At the top of that file record the conditional-mandatory
triggers: `8.6: run | waived - <reason>`, `8.7: run | waived - <reason>`,
`8.8: run | waived - <reason>`.

1. **Slippage and deadline controls on externally-influenced calls.** For every call whose
   token amounts depend on live pool/market state - Uniswap-style `burn`, `collect`, `mint`,
   `swap`, `addLiquidity`/`removeLiquidity`, `decreaseLiquidity`, `exactInput*`; lending
   `liquidate`/`redeem`/`withdraw` - require caller-supplied `amount0Min`/`amount1Min` (or
   `amountOutMin`) and `deadline`, and verify they are enforced. Missing or ignored bounds let a
   front-runner sandwich the user (Medium; High if repeatable to drain). Do not accept "the
   router is trusted" unless the call is provably router-only AND the router supplies bounds.
   Typical smells: `pool.burn(...)` followed by a transfer with no min check;
   `collect(type(uint128).max, type(uint128).max)`; swaps with `amountLimit = 0`; a `deadline`
   argument that is never compared to `block.timestamp`.
   Treat a payout from a shared pot (`nuke`/`claim`/`redeem`/`withdraw` where the amount is
   `poolBalance * factor`) as market-dependent even when no AMM is in scope: another user can
   change the pool balance between sign and execution. Missing caller-supplied `minOut` and a
   deadline is a finding (Medium when the loss is repeatable; Low only when the amount is a
   documented fixed formula independent of live balance).
2. **Documentation-vs-code parity.** Read every README/NatSpec/whitepaper/docs link in scope and
   list each promised feature or guarantee; grep the code for each. Missing or contradictory
   implementation is a finding (e.g. docs say the token is burnable but there is no `burn`;
   docs say pausable but no pause path; docs say fee <= X but the setter is unbounded; docs claim
   immutable/renounced ownership but an admin remains). Severity follows the program impact
   table: cosmetic-only divergence (event text, unused variable, explicitly aspirational doc)
   is Low/QA; a promised property whose violation changes supply, price, claim size, liveness,
   or game parameters is at least Medium even when no on-chain consumer enforces it. Do not
   close the latter as a checked-clean row. Include token-standard expectations (`burn`/`burnFrom`, `permit`), upgradeability claims, and
   documented caps/limits. For every documented role or permission, also open the function and
   cite the enforcing modifier/`require` plus every writer of the role mapping: a docs/comment
   claim the code does not enforce - or a role that anyone can initialize or grant - is an
   access-control finding, not a docs nit (referee step 3b). Also check inherited-guard
   reachability: if live paths carry `whenNotPaused`, a role modifier, or another inherited
   guard, confirm its control function/setter/role writer is actually callable. Live
   `whenNotPaused` functions with no accessible pause/unpause are a finding, not dead code,
   even when a README claims pausability is not offered - the code's guard states intent.
3. **Branch parity.** For every alternate or privileged branch (`if (msg.sender == X)`,
   `if (migration)`, `if (initializing)`, `else`, early `return`), compare it against the main
   path and require it to preserve the same invariants: remainder/rounding updates, fee
   snapshots, allowance/balance checks, event and state writes, caps. Diff the branches line by
   line and ask "which write from the main path is missing here?". A branch that skips a
   remainder reset, a fee checkpoint, or a validation is a finding even when reachable only from
   a trusted contract, because it changes user accounting.
4. **Dual set-membership.** Every approve/disapprove, allow/deny, add/remove, sign/cancel, or
   vote-for/vote-against pair must reject the opposite membership and be idempotent. Check both
   directions: adding to set A must fail if the caller is already in set B, and vice versa;
   removing must not leave a stale entry that still counts. Tally bugs here silently let one
   actor count in both camps or double-count after a delete/re-propose.
5. **Uniqueness and cardinality invariants.** For every "unique", "one per", or sentinel concept
   (one golden-god/winner per generation, unique nullifier, one mint per address, exactly-N
   winners), write the invariant and attack it: is the sentinel reachable in every epoch or can
   it strand in trailing slots, can two paths (mint/forge/airdrop) create it twice, does a
   counter reset preserve cardinality at rollover, and is the zero/duplicate case treated as
   valid? Typical smells: a sentinel written only by the early batches; a reset that zeroes a
   count shared with pre-existing children; `>`/`>=` around the max; a "first one wins" loop
   that can settle twice. Also test same-input derivation (repeated forging with the same
   parent pair produces the same average entropy; two mints from the same seed) and sequence
   capacity: compare the PRNG/entropy cursor cycle (`slots * valuesPerSlot`) with the planned
   supply (`maxEpochs * perEpochCap`). A shorter cycle reuses values and breaks a
   unique-per-token promise even when each individual mint is unique within its epoch.
   If a guard rejects a sentinel in a packed/random value, check the granularity: guarding the
   packed slot does not prevent the sentinel in a later slice.
6. **Epoch/rollover boundaries.** For every generation/round/period/phase transition, check all
   triggers (mint vs forge vs admin poke vs timestamp) apply the same checks, that state written
   before the increment is not erased, that price/cap/counters follow the documented progression,
   and that the transition is reachable exactly once. Exercise the `max-1`, `max`, `max+1`
   boundary - most off-by-one and lost-child bugs live there.
   Add transfer-clock coupling: if a maturity/cooldown clock is `lastTransferredTimestamp` or
   similar, test sale -> cancel -> protected action; an escrow round-trip that resets the clock
   can DoS nuke/claim for the full maturity period.

**Dismissal standard for all 8.5/8.6/8.7 artifacts:** copy every `checked-clean`/QA-suppressed
row into `out/{slug}/reports/dismissal-ledger.csv` (`finding_id` or `gt_id`, severity, title,
claimed_refutation, anchor, verdict) and append every non-clean mechanism/finding row to
`candidates.csv` with its code anchor and proposed harm. A pass may set `severity_claim` but must
not withhold a mechanism as Low/QA; Step 5.5 assigns final severity. Every `checked-clean` row
must cite the exact code line(s) that make the attack impossible. "No on-chain consumer", "the
admin can fix it", "the docs say X", "the deploy script does Y", "deployment ordering",
"protocol-favouring", and "no AMM" are hold-open reasons, not clean rows. If no enforcing line
exists, the row is a candidate (default promote). The 12 TraitForge dismissals are the regression
fixture: 11 promote, 1 hold-open, 0 valid. A named-and-cleared root is a **promotion miss**, not
a discovery miss; record it as such. Lint the ledger with
`python templates/dismissal_lint.py out/{slug}/reports/dismissal-ledger.csv --target-root <target>`;
a `valid` row without a real `.sol:line` anchor or with a forbidden reason exits nonzero. With
`--target-root`, blank/comment lines, pragma/import headers, and anchors outside the named function
are printed as advisory `WARN` lines; add `--strict-anchors` to make those fail a release gate.
All 12 promoted roots were then given passing Foundry PoCs. The assisted union scored
88% recall / 76% PoC-backed; that is a promotion ceiling, not blind recall, and the blind
run stayed at 40% / 28%.

### Pipeline 8.6: Accounting-first pass (conditional-mandatory)
Adapted from 0xSimao's `evm-cortex` (MIT) - <https://github.com/0xSimao/evm-cortex>.
**Run trigger:** the target tracks user balances/shares/debt or holds pooled/escrowed assets
(vault, AMM, lending, staking, bridge, escrow, game pot). If the trigger matches, run this pass
and write `{output_dir}/accounting-first.md`; if it does not, record
`8.6: waived - <reason>` at the top of `cross-cutting.md`. It targets the class line-by-line
review misses: value that can leave without the matching total update.

1. **Money map.** List every asset sink/source, every tracked total (`totalAssets`,
   `totalSupply`, `totalDebt`, reserves), every per-user balance/shares/debt, and every
   function that changes them.
2. **Asymmetry table.** For each path (deposit/withdraw/mint/burn/borrow/repay/liquidate/
   swap/claim), record which totals increase vs decrease. Flag any path where value can
   enter/leave without a matching write, or where a write is skipped on a branch.
3. **Invariants.** State the solvency/sum invariants (e.g. `sum(userShares) == totalShares`,
   `assets >= liabilities`, share price monotonic except yield/fees) and test each with the
   smallest deposit/withdraw/donation sequence that could break it.
4. **Cohort / Last User Out.** Model two users with different entry times; if an early user
   can withdraw more than they put in while a later user is left with a loss, that is the
   exploit shape. Check donation, direct transfer, fee-on-transfer, and rebasing behavior.
5. **Rounding direction.** For every division/multiplication, check the direction favors the
   protocol, not the user, and that a zero/1-wei state cannot be weaponized. Also check division
   order: dividing before multiplying (e.g. days before a rate) discards precision; a
   protocol-favouring floor can still underpay users materially. Compare the integer result to
   the exact rational.
6. **Percentage semantics.** If a parameter named a cut/fee/share is documented as a percentage
   (10 means 10%), `x / feeParam` is not that percentage: p=10 happens to give 10%, but p=20
   gives 5% and p=5 gives 20%. Use `x * feeParam / 100` (or bps). Test the default and at least
   two changed values; a wrong split is a finding, not rounding.
7. **Defaults vs documented targets.** Compare every default constant (maturity, price
   increment, fee, multiplier) with the docs/whitepaper target. A default that makes a
   documented mechanic inert or 100x slower is a finding. Check that every variable the mechanic
   depends on is actually set by the constructor/deploy path, not assumed to be set later.
8. **External-call ordering.** In claim/withdraw paths, update `rewardDebt`/`pending`/
   checkpoints BEFORE the external transfer. A callback that re-enters the accounting can
   advance `totalRewardDebt` between the pending calculation and the post-call checkpoint,
   wiping the caller's just-accrued share; flag any post-call checkpoint write.
9. **Exit / locked funds.** Ask who can withdraw the last unit and whether a state exists with
   a positive balance and no caller able to claim it (all tokens burned, no eligible NFT, no
   owner sweep). A documented claim path that can strand the pot is a finding.

Write `{output_dir}/accounting-first.md` with one row per path and the invariant it can break.
Every finding row also goes into `candidates.csv` (the pass may propose severity; Step 5.5 grades
it); every checked-clean row also goes into `reports/dismissal-ledger.csv`.

### Pipeline 8.7: State-inconsistency pass (conditional-mandatory)
Adapted from Krait's state-auditor methodology (credit ZealynxSecurity/krait, which in turn
credits PlamenTSV/plamen, MIT). Pipeline 8.6 asks "can value leave without a matching total
update?"; this pass asks the complementary structural question: "which operation updates one
side of a coupled state pair without the other?" - including desync that is invisible within a
single function and only appears across parallel paths or partial operations. **Run trigger:**
the target has coupled accounting/state pairs (shares↔totals, debt↔collateral, listing↔escrow,
counts↔supply, timestamp↔eligibility) or parallel paths writing the same state (vault, AMM,
lending, perps, staking, bridge, escrow). If triggered, run after `accounting-first` and the KB
graph exist and write `{output_dir}/state-inconsistency.md`; if not, record
`8.7: waived - <reason>` at the top of `cross-cutting.md`. This is the angle line-by-line review
and the accounting pass most often miss.

1. **Coupled-state dependency map.** For every storage variable, answer "what other state MUST
   change when this one changes?". Record the pair and its invariant, e.g.
   `shares[user] <-> totalShares` (`sum(shares) == totalShares`),
   `collateral <-> debt` (health factor from both), `stake <-> rewardDebt`,
   `position.size <-> accumulatedFunding`, `lpBalance <-> rewardCheckpoint`.
2. **Mutation matrix.** For each state variable, enumerate EVERY write path: direct
   increment/decrement, `delete`, implicit writes via internal calls, batch loops, callbacks and
   hooks, initialize/migrate/admin overrides. Mark uncertain mutation points `???` - those are
   primary targets, not "probably fine".
3. **Desync cross-check.** For every write to one side, verify the counterpart is updated or the
   invariant is provably preserved. Check five shapes: full removal (are ALL coupled fields
   reset, or does orphaned state remain?), partial reduction (are coupled values reduced
   proportionally, or do they reflect the old full amount?), increase, transfer/migration
   (does ALL coupled state move, not just the primary value?), and batch operations
   (is coupling maintained per iteration?).
4. **Ordering window.** Within a function, track the order of writes to each side. A pair that
   is inconsistent between two writes is a reentrancy/observation window even when the function
   ends consistent; note any external call that falls inside it.
5. **Parallel-path diff.** Compare functions that do the same job on the same state:
   `deposit` vs `mint`, `withdraw` vs `redeem`, `withdraw` vs `liquidate`,
   `transfer` vs `transferFrom`, normal vs emergency/admin path. A write present on one path
   and missing on its sibling is a finding - diff them line by line and ask "which coupled write
   from the main path is missing here?".
6. **Multi-step journey.** Simulate `deposit -> partial withdraw -> claim`,
   `borrow -> partial repay -> borrow more -> liquidate`,
   `stake -> delegate -> undelegate -> claim`, `open -> modify -> close`. After each step ask:
   if a function reads BOTH sides of the pair now, does it get consistent values?
7. **Masking code is a red flag, not a safety net.** Flag ternaries/clamps that silence an
   underflow (`x > y ? x - y : 0`), `try/catch` around an operation that "should never revert",
   early returns on zero, `Math.min(calculated, available)`, and checked arithmetic that only
   converts a corruption into a revert. For each, state which invariant is actually broken
   underneath and whether the masked condition can be reached with value/liveness loss.
8. **Cross-feed, blind-safe.** Cross-reference Category A static output and the KB graphs
   (`cs_state` slot writers, `dependency-map.md`) for writes the source read missed. Do NOT read
   other Category B reports or candidates during Step 5 - that cross-feed happens at Step 5.5.
9. **Transfer-clock coupling.** Map every timestamp used as a maturity/cooldown clock and every
   path that writes it (mint, transfer, escrow, cancel, forge). If a routine escrow/cancel
   resets the clock, the protected action is DoS'd for the full period; report the sequence, not
   just the field.
10. **Initialization readiness.** For every external input/oracle/entropy array, check whether
    the consumer can read before the producer's initialization completes. A zero/default read
    that mints, burns, or prices is a finding; do not assume the deploy script orders it
    correctly.

Write `{output_dir}/state-inconsistency.md` with the dependency map, the mutation matrix, and
one row per desync candidate in the canonical schema (`source_pipeline=state-inconsistency`):
coupled pair, invariant, breaking operation + `file:line`, concrete trigger sequence, downstream
consequence, and any masking code. A proven desync is a candidate by default - do not kill it
because a full drain is not yet demonstrated, and do not mark it CONFIRMED without a WHO-loses-
WHAT `harm` statement. Severity follows the program impact table; a desync with no value or
liveness consequence stays a LEAD in the drop log, never a silent deletion. Every candidate/finding
row also goes into `candidates.csv`; every checked-clean/QA-suppressed row also goes into
`reports/dismissal-ledger.csv`.

### Pipeline 8.8: Economic / game-theory pass (conditional-mandatory)
**Run trigger:** the target has a native economy: mint/forge/claim, a pooled prize pot, a
bonding curve, staking rewards, or any place where one user class's payout is another class's
loss. If the trigger matches, run this pass and write `{output_dir}/economic-game-theory.md`; if
not, record `8.8: waived - <reason>` at the top of `cross-cutting.md`. This pass is deliberately
run by a **fresh-context agent that reads only the in-scope source and `SCOPE.md`** - not the
KB, not other reports, not candidates - so cross-contract value composition is not anchored by
the file-by-file view. It complements 8.6 (accounting totals) and 8.7 (coupled state) by asking
who is economically harmed, not just which write is missing. Every finding row also goes into
`candidates.csv` with its code anchor and proposed harm.

1. **Money map.** Where does ETH/token value enter, accumulate, and leave? Name every payer
   and every payee, including the protocol, owner, dev/DAO funds, and passive holders.
2. **Incentive alignment.** For each actor (minter, forger, merger, nuker, trader, operator,
   dev), state the rational strategy and whether it extracts value from another class. Look for
   free options (mint only favorable draws, forge a child while keeping both parents, claim
   from a shared pot then exit).
3. **Formula stress.** Push every price/fee/share/multiplier/budget formula to its boundary
   (0, 1, max, generation transition) with concrete numbers. Flag cliffs, runaway inflation,
   stranded value, and first-mover/MEV advantage.
4. **Cohort / bank-run model.** Two users entering at different times: can the early one exit
   whole while the late one absorbs the loss? Is the pot negative-sum once fees and the dev cut
   are counted?
5. **Severity translation.** Every hypothesis must end in WHO LOSES WHAT (specific user class +
   funds/liveness) and map to the program impact table; otherwise it is a design note, not a
   finding.

Write `{output_dir}/economic-game-theory.md` with ranked hypotheses (id, mechanism,
`file:line`, numbered path, numeric example, harm, impact class, cheapest falsifying test) and
a dropped/not-economic list. Feed the rows into the Step 5.5 referee like any other pipeline;
do not let this pass read the referee's other inputs first.

### Pipeline 9: Trail of Bits Skills (AI + tools)
- **Repo**: `deps/trailofbits-skills/`
- **Type**: Category A+B — mixed
- **What it finds**: Entry point analysis, specification compliance, architecture review
- **How to run**:
  1. Read `deps/trailofbits-skills/CLAUDE.md` for orientation
  2. **Entry point analysis**: Read `deps/trailofbits-skills/plugins/entry-point-analyzer/skills/entry-point-analyzer/SKILL.md`
     and identify all state-changing entry points in the contract
  3. **Spec-to-code compliance**: Read `deps/trailofbits-skills/plugins/spec-to-code-compliance/skills/spec-to-code-compliance/SKILL.md`
     and check if the implementation matches documented specifications
  4. **Audit context building**: Read `deps/trailofbits-skills/plugins/audit-context-building/skills/audit-context-building/SKILL.md`
     to build architectural context
  5. If CodeQL is installed, run CodeQL queries from the static-analysis plugin
- **Output**: Write to `{output_dir}/trailofbits-skills.md`

### Pipeline 10: Archethect SC Auditor (AI methodology + MCP tools)
- **Repo**: `deps/archethect-sc-auditor/`
- **Type**: Category A+B — mixed
- **Skill file**: `deps/archethect-sc-auditor/skills/security-auditor/SKILL.md`
- **How to run**:
  1. Read the SKILL.md above for the Map-Hunt-Attack methodology
  2. **Setup**: Review scope and codebase structure
  3. **Map**: Build architecture map (contracts, inheritance, external calls, storage)
  4. **Hunt**: Identify vulnerabilities using the methodology
  5. **Attack**: Develop proof-of-concept exploits for critical findings
  6. If MCP tools are configured, use them to run Slither/Aderyn/search Solodit
- **Note**: The MCP tools component requires `npm install` and Node.js setup. The methodology skill
  works standalone without MCP.
- **Output**: Write to `{output_dir}/archethect-sc-auditor.md`

### Pipeline 10.5: Disclosed Findings Corpus (Category B, FIRST retrieval-grounded)
- **Skill**: `skills/disclosed-findings-corpus/SKILL.md` (local addition, not a `deps/` submodule)
- **Type**: Category B — AI methodology, grounded by retrieval over past disclosed findings
- **What it finds**: recurrent, well-documented DeFi bug classes (oracle manipulation, share
  inflation, reentrancy, signature replay, rounding/precision, access control) whose *shape*
  appears in the target — the classes greedy per-file scanners miss and that poor recall causes
  weak models to overlook
- **Prereq**: corpus DB built once (`data/findings.db`); see that skill's SKILL.md "Setup".
  Retrieval is SQLite FTS5 (stdlib) — no sklearn/numpy/embeddings needed
- **How to run** (per in-scope file/function, same scope as other Category B pipelines):
  1. `python scripts/retrieval/query.py "<what this code does>" --protocol-type <lending|amm|vault|staking|bridge> --top 3`
     (run from `skills/disclosed-findings-corpus/`)
  2. Treat each returned pattern as a hint to check against THIS target's code
  3. **Hard rule — a retrieved pattern is never itself a finding.** Report ANSWERED only if you
     can cite the exact line(s) in THIS target's code that cause the failure; restating the
     retrieved pattern with no target line to point at is REFUTED/UNANSWERED
  4. Write findings to `out/{protocol_slug}/reports/disclosed-findings-corpus.md`, and record
     which retrieved finding (title + source) grounded each one
  5. Write the mandatory hint-triage ledger
     `out/{protocol_slug}/reports/disclosed-findings-corpus.hints.csv` - one row per in-scope
     function, every top-k hint marked `applied|refuted|unrelated|no-hint`, with a target
     `file:line` for applied/refuted. Validate it with
     `scripts/validate_hint_ledger.py` before the Step 5.5 referee; `pending` rows and
     uncovered functions are gaps, not "nothing found".
- **Dedup use is separate** (Step 7 / confirm time): `python scripts/retrieval/query.py "<finding>" --dedup --protocol-name "<target>"`
  uses a protocol-name substring scope (so `Tornado` matches `Tornado.Cash`) — never call it
  during Step 5 discovery (blind rule)
- **Why first, not instead**: run it before Pashov so corpus hints become candidates and a
  validated ledger early. It remains an ADDITIONAL independent vote, same tier as
  pashov/kadenzipfel/forefy — Step 5.5's referee weighs it with the rest.
- **Output**: `{output_dir}/disclosed-findings-corpus.md` + `{output_dir}/disclosed-findings-corpus.hints.csv`

### Pipeline 11: Recon Magic Fuzzing Executor (Category C)
- **Repo**: `deps/recon-magic-framework` (Python workflow engine, 75 phase-prompt files)
- **Type**: executable pipeline - runs Chimera harnesses under Medusa AND Echidna
- **What it finds**: violations of the generated property tiers - attacker profit, fee-volume
  conservation ghosts, accumulation/rounding drift, state-machine illegal transitions, weird-token
  behaviors (WTOK), reentrancy via callback mocks, negative/DOOMSDAY properties
- **Run**: per [fuzzing-pipeline.md](./fuzzing-pipeline.md) - throwaway clone, scope gate via
  target-functions.json (from kb/functions.csv), reviewed fuzzing skill pack
  (`skills/fuzzing/` including optional collaborative property specification), chimera-test-linter
  PRE-FLIGHT MANDATORY, short workflows only (budget), night shift; record each property's
  outcome and report blocked/unexercised properties; violations -> `runes` -> Foundry PoC
  skeleton -> Step 5.5 referee
- **Notes**: its own findings have NO independent refutation stage - that is openaudit's job here.
  Never run its audit-naive / first-audit workflows (superseded by Category B).

### Pipeline 12: Referee (Step 5.5 - runs AFTER each pipeline batch)
- **Type**: fresh adversarial agent per batch; refutation-only mandate
- **Jobs**: re-litigate every "Dropped candidates" entry (return candidates whose blocking citation
  fails); apply FP-PREVENTION patterns FP-1..FP-10 before accepting any dismissal; verdict every
  candidate CONFIRMED/BLOCKED/LEAD (LEADs become Category C properties); diff coverage matrices
  against kb/functions.csv and re-queue unaccounted functions; escalation rule: cross-category
  disagreement keeps the higher severity until a PoC settles it. ALSO merges + audits the
  kb/kritt.md ledger (`templates/kb_kritt_merge.py --check`: zero UNANSWERED rows; every tier-S
  pipeline answered every S row; role-gate REFUTED rows need the 3-part bypass; any
  ROUTINE-OPERATION row refuted on 'only privileged callers' = automatic overturn) and applies
  the composed ranker when re-grading. Loss/reachability discipline (who loses, repeatability,
  supported configs, limited-key scope, benign external ops) and the rejected-candidate second
  look (default-config, policy enforcement, forced trigger/replay, small-repeatable) are in
  SKILL 5.5 steps 4c/4d. Two sight-lines (SKILL 5.5): the ledger-grader SEES the
  finder's citations; the §8 execution skeptic runs BLIND to the finder on `confirmed-*` rows,
  upholding or marking `disputed` (ladder: suspected -> confirmed-executable ->
  confirmed-differential -> reproduced). Resume-safe via task-registry.json (subagent-protocol).

## Non-Solidity Pipelines (skip for EVM audits)

| Pipeline | Language | When to use |
|----------|----------|-------------|
| `frankcastle-safe-solana` | Rust (Solana Anchor) | Solana program audits only |
| `membrane-core` | Rust (CosmWasm) | CosmWasm protocol reference only |

## Important: Library and Extension Coverage

When auditing a contract, do NOT limit analysis to just the main contract file.
The audit MUST cover:

1. **All libraries** imported by the contract (SafeTransferLib, EnumerableSet, etc.)
2. **All inherited contracts** in the mixin/diamond hierarchy
3. **Extension contracts** that are called via delegatecall or staticcall from fallback functions
4. **External contracts** at addresses stored in state (governance, extension registries, routers, hooks, etc.)

For libraries and inherited contracts, include them in the source code scope for all pipelines.
For extension/external contracts, download their source code separately (using Sourcify/Etherscan)
and note in the report which external contracts were and were not analyzed.
