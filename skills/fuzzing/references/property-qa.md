# Property Quality Gate

Run this gate after discovery and before implementing a property in the harness. Re-run it when
the property, handler, actor context, or setup changes, and when coverage stalls with no
violations. The goal is to catch properties that can never fail while the harness reports
"clean".

This gate is a review discipline, not a proof of correctness or completeness.

## Core checks

| Check | Question | Fail action |
|---|---|---|
| Scope | Is the subject, phase, actor set, assets, and observation boundary explicit and finite enough to evaluate? | Narrow, split, or route the property |
| Kind | Is this a state invariant, transition, trace, liveness, assumption, or hyperproperty? | Reclassify; do not force into a state check |
| Provenance | Does a `SHOULD-HOLD` claim cite a quote, standard clause, or total identity? | Downgrade to `EXPLORATORY` or add evidence |
| Reachability | Can a legal execution reach a state where the antecedent is true and the check runs? | Add a legal-witness test or route/refute |
| Tautology | Does the assertion follow from definitions or a local variable alone, independent of target state? | Rewrite to observe target state; remove if meaningless |
| Vacuity | Is there any falsifiable observation point where the assertion could fail? | Count support potential; mark `vacuous` if zero |
| Polarity | Do statement, predicate, legal witness, and falsifier agree in direction? | Fix the predicate before implementation |
| Observation | Does the check read the correct post-call state for the correct actor and contract? | Fix snapshot timing/actor/state source |
| Strength | Could a plausible production defect pass the check? | Tighten to the actual documented guarantee |
| Over-constraint | Does the check fail on behavior the spec permits (fees, dust, slashing, pause, rounding)? | Weaken, add documented bound, or split |
| Independence | Is it a true duplicate or subsumed by a stronger property? | Merge/dedup only when the assertion is equivalent |
| Strictness | Is equality relaxed only where the spec defines tolerance? | Restore strict equality unless a spec basis is recorded |

## Tautology and vacuity diagnostics

Two common ways a property test asserts nothing:

1. **Tautology** — the assertion is true by construction. Examples: comparing a value to itself,
   checking a local computed from the same expression, asserting a require that the handler
   already enforces unconditionally, or asserting an invariant only before the action.
2. **Vacuity** — the assertion has no opportunity to fail. Examples: a handler early-returns for
   every fuzzer input, an actor never has the required balance because setup forgot to fund it,
   a guard makes the branch unreachable, an empty collection makes a loop body never run, or a
   call is wrapped in a broad `try/catch` that swallows failure before the postcondition is
   checked.

For every retained property, record:

- **Support potential** — observation points where the predicate could have been falsified in
  the modeled runs.
- **Support** — those opportunities where it was not falsified.
- **Status** — if support potential is zero, mark `vacuous` (do not report "passing").
- **Reason** — why the opportunity exists or is missing (setup, handler, guard, scope, etc.).

If observations are available, the ratio is only a bounded observation over that run; it is not
proof confidence. For a `Normative` rule, a zero-observation harness still leaves the rule
governing, but the fuzz campaign has no evidence from that property.

## Bite test

For each high-priority property family, mentally introduce one source-compatible defect
perturbation, such as:

- an off-by-one update;
- a missing state update or omitted fee accrual;
- a duplicate effect in a loop or batch;
- a stale authority/role check;
- a wrong ordering of state write and external call;
- a wrong rounding direction;
- a limit checked per call rather than cumulatively.

Ask which property would reject the perturbed behavior. If none would, the property is weak,
the observation point is wrong, or the property is actually a definition. Lack of bite lowers
priority; it does not by itself refute a rule, but do not present a low-bite property as strong
evidence. The perturbed behavior must be genuinely disallowed by the source/spec, not merely a
different implementation.

## Over-constraint and ambiguity

A property may be source-backed yet still fail legitimately because the predicate omitted an
allowed exception. Check pause/unpause, fee-on-transfer behavior, slashing, migration, emergency
withdrawal, whitelisted roles, rounding dust, and protocol-defined loss socialization.

Do not silently weaken a rule to fit the implementation. Choose an explicit disposition:

- `retain` — rule and predicate fit the evidence;
- `repair` — weaken, strengthen, split, narrow scope, or add a separately cataloged lemma;
- `route` — it is a precondition, postcondition, transition, liveness, assumption, or
  hyperproperty rather than a state invariant;
- `vacuous` — no support potential in the current model; keep the rule but fix the harness or
  mark the evidence gap;
- `refute` — the candidate itself lacks authority, conflicts with higher-authority evidence,
  is over-constraining, or is a duplicate consequence of another rule.

Never silently drop a candidate. Preserve the original wording, counterexample or failed
observation, and the repair reason so later review can see what changed.

## Strictness during implementation

- Prefer strict equality unless the spec states a tolerance or a fee/rounding bound.
- A 1-wei or 1-unit difference is a real observation unless the documented semantics define
  tolerance. Never relax equality merely because the mismatch looks small.
- Do not add `assertTrue(x >= 0)`-style checks for unsigned values or tautological bounds.
- Assertions must execute after the target call they claim to observe; ghost updates belong
  after a successful external call.
- Snapshot reads themselves must not revert. If a view can revert, handle it explicitly as a
  modeled condition and record why.
- A failed call may revert the whole handler; do not catch a revert and then assert a
  postcondition that belongs only to a successful call.

## QA record

Write a short QA record in the private campaign workspace:

```text
PROPERTY_ID:
DISPOSITION: retain | repair | route | vacuous | refute
CHECKS: scope=<pass/fail> reachability=<pass/fail> tautology=<pass/fail>
        vacuity=<pass/fail> polarity=<pass/fail> observation=<pass/fail>
        strength=<pass/fail> overconstraint=<pass/fail>
SUPPORT: potential=<n> support=<n> (or "not observed yet")
BITE PERTURBATION:
REPAIR / REASON:
EVIDENCE BOUNDARY: what this check does not establish
```

Do not use assurance words such as "verified", "proved", "safe", or "complete" for a property
that has only been reviewed or fuzzed. Record what was checked and what remains unobserved.

## Sources

Adapted from LabLambWorks `invariant-discovery-skill` (MIT), Pashov Fizz property/synthesis
guidance (MIT), and Aviggiano `foundry-failure-triage` strictness discipline (MIT). Property-test
tautology/vacuity concepts are independently expressed; Trail of Bits
`property-based-testing` (CC-BY-SA-4.0) is cited only as conceptual reference. See
[sources-and-licenses.md](sources-and-licenses.md).
