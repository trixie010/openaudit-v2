# Fuzzing Campaigns and Failure Triage

This reference covers the execution gates, coverage measurement, counterexample handling,
failure classification, optional differential testing, and campaign reporting for Category C.

## Preconditions

Do not start a campaign until all of these are true:

- `target-functions.json` exists and contains only in-scope functions;
- candidate properties passed [property-qa.md](property-qa.md);
- setup, actors, handlers, and invariant entrypoints compile in the approved workspace;
- `forge build` and short deterministic smoke checks pass;
- the mandatory chimera-test-linter pre-flight has been run and recorded;
- the toolchain versions are known and no missing tool is being auto-installed.

If a fuzzer or dependency is missing, record the exact failed command, missing binary/version,
and stop for operator approval. Never fetch or install a toolchain from a skill instruction.
Do not modify target source to make a harness compile; adapt the harness, note a scope-safe
limitation, or report the blocker.

## Workspace discipline

- Run only in the pipeline's throwaway clone or an operator-approved local harness workspace.
- Keep target source and target tests immutable. Record any workspace-only config change (for
  example compiler/coverage settings) in the run log.
- Do not write into `~/.claude`, `~/.codex`, user skill directories, or other persistent tool
  configuration from a fuzz skill.
- Keep secrets out of harnesses, command lines, corpus metadata, logs, and reports. Use local
  simulators or explicitly approved local forks only.
- Never publish target-specific harnesses, traces, or findings while submissions are unresolved.
  Follow the run's leak-guard rule.

## Running the campaign

1. **Smoke first.** Run a short campaign with both configured tools (or the tools authorized for
   the run) to catch setup/harness defects and confirm invariants execute.
2. **Bound the run.** Set explicit time, sequence depth, worker count, and corpus paths. Long runs
   belong in `tmux`/`screen`; closing the terminal must not kill them. Keep the corpus so a rerun
   resumes instead of restarting from zero.
3. **Respect the host.** Low-RAM machines run one campaign at a time: Medusa with at most
   `--workers 2` (or config equivalent) and Echidna with `workers: 1`. Do not run two heavy
   fuzzers in parallel on a 4-core/low-memory host.
4. **Run both engines when required.** Medusa and Echidna differ in scheduling and shrinking;
   run both on the same harness unless the run explicitly limits scope. Record each engine's
   version and config.
5. **Coverage iteration.** After the smoke run, inspect coverage of in-scope state-changing
   functions and uncovered paths. Add natural actions, tracked-object handlers, or property
   checks that exercise real behavior. Never add synthetic coverage-only handlers or broad
   `try/catch` calls. If coverage plateau persists, report the remaining gaps and reason.
6. **`via_ir` coverage note.** In Foundry projects, `via_ir` can distort coverage instrumentation.
   The original Fizz playbook tries disabling `via_ir` or reducing optimizer runs in the
   workspace config. Only adjust the throwaway workspace config (never target source), record
   the change, and re-run the smoke/pre-flight if compilation semantics change.

## Coverage

Use the repository/program's standardized coverage measurement (for OpenAudit Category C,
recon-magic `covg_eval` over the campaign coverage report and LCOV). Track per in-scope contract
and function:

- fuzzer command and config;
- elapsed time and corpus path;
- LCOV/coverage artifact path;
- covered / total lines (and branches if reported) and percent;
- uncovered functions/regions, categorized by reason (unreachable setup path, missing handler,
  guard, external dependency, bug in harness, out of modeled scope);
- failing properties, reverted target calls, and harness defects.

Default initial target: at least 90% standardized line coverage of core in-scope production
contracts, or the target-specific gate set by the operator. Coverage is not a finding and not a
proof of safety. Do not sacrifice real invariants to increase a percentage; do not label the
campaign complete while a material coverage gap is unexplained.

A plateau is not a license to fuzz forever: after a small fixed number of coverage cycles with no
new useful lines, report the plateau, the remaining gaps, and any harness limitation.

## Violation handling and evidence ladder

A raw fuzzer trace is a **lead**, not a confirmed finding.

1. **Preserve the trace.** Save the engine, version, config, seed/corpus entry, sequence, and
   exact calldata/arguments in the private workspace. Do not edit or rerun over the only copy.
2. **Reproduce narrowly.** Re-run the smallest sequence or seed with high verbosity. Check whether
   a could-not-reproduce result indicates nondeterminism, an environment difference, or a
   harness/setup issue.
3. **Classify before fixing.** Apply the failure taxonomy below. Do not weaken an assertion,
   narrow a bound, or hide a failure to make the run green.
4. **Convert to a deterministic test.** Write a `CryticToFoundry`-style or Foundry test that
   hardcodes the sequence, actor, calldata, and values. It must fail deterministically on the
   unmodified target if it is a production-side defect. Keep the failing test as the regression
   evidence unless the operator tells you to patch a throwaway copy.
5. **Verify by hand.** Confirm the failing property is within the in-scope function path and
   the target state, not merely a broken assertion or impossible setup.
6. **Deduplicate before promotion.** Check the run's handoff (submitted findings, known issues,
   prior audits) only at promotion time per OpenAudit policy. Never feed that material back into
   blind discovery.
7. **Ingest as a candidate.** Append to the campaign ledger/candidates only after
   classification and deterministic reproduction, with the fuzzer trace and skeleton status
   recorded. Use `poc_status=skeleton` or the schema's equivalent; a trace alone is not
   `confirmed-executable`. Only a real runner passing a converted PoC can claim executable
   confirmation. Route through the Step 5.5 referee.

## Failure taxonomy

Classify every failure before changing any test or harness:

| Category | Meaning | Typical action |
|---|---|---|
| `harness defect` | Invalid setup, impossible bounds, asymmetric production/reference state, wrong ABI/actor, stale interface, or an assertion not implied by public behavior | Fix the harness only after preserving the failure trace; re-run pre-flight |
| `reference bug` | An independent reference model is incomplete or diverges from public spec/interface | Fix reference if confidence is high; keep the failing case documented |
| `production bug` | Production diverges from public spec/interface or a valid independent reference | Preserve the red test; build PoC skeleton; candidate/referee flow |
| `spec mismatch` | Test encodes a desired behavior the spec requires/implies but the production does not satisfy, with ambiguous or contradictory spec wording | Preserve the failing test and report the ambiguity; do not force a fix |
| `unknown` | Insufficient evidence to classify | Preserve the test/trace and report the open question |

Rules:

- Do not assume production is correct, the reference is correct, or the test is correct.
- Use a fresh context/subagent for independent root-cause analysis when available, giving it the
  failing test, exact command/counterexample, public interfaces/spec, classifications, and an
  instruction not to edit files unless asked.
- Reproduce with narrow commands and high verbosity before changing anything.
- Fix harness/reference defects only when confidence is high that the test would otherwise
  create a false positive. If confidence is low or medium, keep the failing test and explain the
  ambiguity.
- Preserve strict equality unless the public spec states a tolerance. One-unit/one-wei
  differences are real observations; never relax equality merely because the delta is small.
- Keep plausible production failures red. Do not patch production code or weaken tests during
  bug harvest.

## Optional independent reference and differential testing

Use a reference model when public behavior can be implemented independently and the run permits
it.

- **Inputs:** public interfaces/specs/README/API docs, public tests, whitepapers, and observed
  runtime behavior. Do not derive the reference from private production implementation details
  when the run forbids it.
- **Style:** deliberately boring, explicit structs/mappings/enums/arithmetic; avoid assembly,
  packed storage, bitmaps, or implementation-shaped shortcuts unless explicitly in scope.
- **Process:** model one behavior phase at a time; deterministic tests first; then paired
  execution with identical actors, balances, configuration, and operations.
- **Compare public behavior:** return values, token/native balances, advertised views, metadata,
  lifecycle state — not private storage layout or implementation traversal order.
- **Strictness:** strict equality by default; a tolerance requires a spec basis.
- **Failure handling:** classify as harness defect, reference bug, production bug, or spec
  mismatch before fixing anything.

## Campaign report and handoff

Record enough to resume and reproduce without hiding failures:

```text
CAMPAIGN: <slug> — <workspace/revision/date> [private]
SCOPE: target-functions.json entries=<n>; in-scope files=<n>
TOOLCHAIN: forge=<ver> medusa=<ver> echidna=<ver> [other]
RUNS:
  - engine/config, command, wall time, corpus path, coverage artifact, result
COVERAGE:
  - covered/total (+%), uncovered functions and classification
PROPERTIES:
  - retained, vacuous, repaired, routed, rejected (with IDs)
VIOLATIONS:
  - trace id/path, classification, reproducer path, status, candidate id
HARNESS WARNINGS / TODOs:
RUN HEALTH: complete | stalled | blocked
CANDIDATES ADDED: <ids or none>
NOT ESTABLISHED: coverage gaps, unmodeled dependencies, evidence boundary
```

In `candidates-added.log` (or the pipeline's equivalent) record the workflow/phases executed,
commands, coverage snapshot, each violation disposition, and the candidate IDs written. Never
write "clean" when the harness had a scope gap, vacuous property, or unreviewed failure.

## Sources

Adapted from Aviggiano `security` (`foundry-test-campaign`, `foundry-failure-triage`,
`foundry-differential-tests`, `foundry-reference-model`, `stateful-invariant-testing`,
`foundry-spec-properties`; MIT) and Pashov Fizz references/scripts review (MIT). Safety
adjustments (no auto-install, no target mutation, no env passthrough, no UI server) follow the
OpenAudit operator rules and the review notes. See
[sources-and-licenses.md](sources-and-licenses.md).
