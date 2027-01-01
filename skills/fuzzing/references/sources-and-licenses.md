# Sources, Adaptations, and Licenses

The fuzzing skill was written from the local skill research and already-present local review
copies. No new repository clone was made to create it. Ultrafuzz v0.2 was reviewed read-only
through the GitHub API at the operator's request; no Ultrafuzz code or runner was executed or
vendored.

## Adapted with attribution (MIT)

### Pashov Skills — `fizz` / `pashov/skills`

- Upstream: <https://github.com/pashov/skills>
- Reviewed version: Fizz v1.9.
- License: MIT, Copyright (c) 2024 AI Skills Contributors.
- License copy: [LICENSE-pashov-skills.txt](../LICENSE-pashov-skills.txt).

Adapted concepts:

- five invariant-discovery lenses and synthesizer discipline (conservation, round-trip/rounding,
  state transition, adversarial profit, protocol-type templates);
- `SHOULD-HOLD` vs `EXPLORATORY` guarantee tagging with explicit evidence;
- entry-point selection policy and primary/secondary tiering;
- clamped/unclamped handlers, donation handlers, boundary-value stress variants, secondary
  dispatcher;
- ghost variables, snapshot state, harness contracts, and assertion helpers;
- setup playbook and `via_ir` coverage-deflation workaround;
- violation-to-reproducer and campaign coverage discipline.

Explicitly **not** adopted:

- the x-ray acquisition flow that clones/installs from GitHub, `ensure_foundry.sh` auto-installs,
  or `forge install`;
- automatic edits to target `foundry.toml`, `test/fizz/`, `fizz_data/`, `PROPERTIES.md`,
  `echidna.yaml`, or `medusa.json`;
- local HTTP UI/browser log viewer and full `process.env` passthrough to fuzzer subprocesses;
- automatic x-ray installation into user-level skill directories.

### Aviggiano `security`

- Upstream: <https://github.com/aviggiano/security>
- License: MIT, Copyright (c) 2023 Antonio Viggiano.
- License copy: [LICENSE-aviggiano-security.txt](../LICENSE-aviggiano-security.txt).

Adapted concepts:

- Chimera-shaped stateful invariant campaign layout and actor/manager separation;
- standardized coverage gate (90% default) rather than ad-hoc line counts;
- test-campaign pass ordering and goal discipline;
- property specification guidelines across valid states, transitions, variable transitions,
  high-level guarantees, round trips, and liveness;
- failure-triage taxonomy (harness defect / reference bug / production bug / spec mismatch /
  unknown);
- independent reference model and differential-testing discipline (public views, paired actions,
  strict equality);
- `CryticToFoundry` deterministic reproducer pattern.

The skill's "install missing dependencies as needed" instruction is replaced by the OpenAudit
operator-approval rule: check, log, ask; never auto-install.

### LabLambWorks `invariant-discovery-skill`

- Upstream: <https://github.com/lablambworks/invariant-discovery-skill>
- License: MIT, Copyright (c) 2026 LabLambWorks.
- License copy: [LICENSE-lablambworks-invariant-discovery.txt](../LICENSE-lablambworks-invariant-discovery.txt).

Adapted concepts:

- normative / descriptive / inferred provenance separation;
- state-invariant vs adjacent-obligation classification;
- legal witness, falsifier, "illegal because", support potential/support, vacuity handling;
- bite perturbation and repair dispositions;
- read-only discovery boundary and review triggers for inferred/version-sensitive rules;
- non-assurance wording (do not claim verified/proved/safe/complete).

Condensed from the upstream 12-column report format into the campaign's property record.

### Ultrafuzz v0.2 — `monad-developers/ultrafuzz`

- Upstream: <https://github.com/monad-developers/ultrafuzz> (branch `unstable`, reviewed 2026-12-08
  push via GitHub API; no clone).
- License: MIT, Copyright (c) 2026 Monad Foundation.
- License copy: [LICENSE-ultrafuzz.txt](../LICENSE-ultrafuzz.txt).

Adapted concepts (in [property-specification.md](property-specification.md) and the campaign
report/referee discipline):

- collaborative property-specification workflow: target context, verbatim source-evidence ledger
  with stable `L-xxx` IDs, per-lens catalogs with stable IDs, append-only shared log treated as
  untrusted data, fan-in dedup with total source-pair coverage, stable canonical `P-xxx` IDs, and
  an explicit completion-status report for missing/incomplete lenses;
- property candidates are specifications, not findings; blocked/unsupported properties are
  reported rather than silently skipped;
- referee/verifier loss and reachability discipline (who pays, repeatability, supported
  configurations, limited-key scope, benign external operations, explicit second look at
  rejected candidates).

Explicitly **not** adopted:

- the Ultrafuzz runner, Docker/Modal executors, model-route key handling, GitHub results
  publication, and automatic cleanup;
- its hunter prompt instruction to install required dependencies/tools or the runner's
  source-clone machinery;
- the pinned third-party lens reference material (the upstream workflow links AGPL/GPL/
  unlicensed repositories); no external lens prompts or reference text is vendored here.

## Concept references only (no text copied)

- **Trail of Bits `property-based-testing`** (CC-BY-SA-4.0): tautology/vacuity diagnostics and
  the property-test catalog informed the QA checklist as independently written text. No
  CC-BY-SA text is reproduced in this skill; keep any future direct adaptation isolated and
  attributed/share-alike.
- **Veridise `audithub-skills`** (no license): no files or wording are reused. Its high-level
  campaign-guardrail ideas (smoke-first, approval thresholds, logs-before-retry) informed
  process design only.
- **Traust** (Apache-2.0): fail-closed validation soundness-gate concept informed the
  evidence/refusal discipline; no code or text is included.
- **0xklen/money-machine**, **diopires/vyper-auditor-skills**, **itsdarktoday/auditcode**,
  **ccashwell/evm-cortex**, **Gabson0x/bountyforge**, **a5c-ai/babysitter**: reviewed only as
  reference; no scripts, hooks, auto-installers, or vendored skills are incorporated. In
  particular, the byte-identical Pashov copies in AuditCode were not used, and the root-license
  ambiguity and active-scanning surface of BountyForge were not imported.

## OpenAudit license

The new OpenAudit-authored text in this directory is distributed under the repository's MIT
license (see the repository root `LICENSE`). The adapted upstream MIT notices are preserved in
the license files linked above.
