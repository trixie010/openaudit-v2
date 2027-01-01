# Invariant and Property Discovery

Use this reference to turn the knowledge base and public target requirements into testable
security properties. Do not treat it as a proof procedure, and do not claim that a candidate
property has been verified or that the system is safe.

## Inputs and boundaries

Read only what the run permits for blind discovery:

- `kb/invariants.md`, `kb/dependency-map.md`, `kb/functions.csv`, and `kb/access-control.md`;
- in-scope source and NatSpec;
- public program scope/requirements and any chain profile that applies;
- existing in-scope test fixtures and public interfaces needed to understand behavior.

Do not read excluded source, known-issues lists, prior audits, handoff files, or another
pipeline's unsubmitted candidates during discovery. If a path is marked forbidden by the run
context, stop before opening it.

## Provenance and guarantee

Keep provenance and guarantee separate. Provenance says where the claim came from; guarantee
says whether the protocol actually promises it.

| Provenance | Meaning | Allowed evidence |
|---|---|---|
| `Normative` | An authoritative requirement says this must hold | Exact quote + file/section, named standard clause, or exact total accounting identity |
| `Descriptive` | Code, tests, or observed behavior appears to do this | `file:line` or test name; does not by itself make the behavior a requirement |
| `Inferred` | A plausible security property reasoned from context or DeFi practice | State the reasoning and what authority is missing |

`SHOULD-HOLD` requires citable evidence: a normative quote, a claimed standard's MUST clause, or
a closed-form identity that is total and has no unmodelled mint/burn path. If evidence is
missing or ambiguous, use `EXPLORATORY` (the default). A high-priority guess is still
exploratory. An inferred property must carry a concrete review trigger.

A `SHOULD-HOLD` violation is a high-signal lead, not an automatic finding: the harness, setup,
and target code still need verification, and deduplication still happens at promotion time.

## Separate kinds before encoding

For every candidate, choose one kind:

- **State invariant** — predicate `P(s)` over reachable states from the declared initial state.
- **Initial condition** — applies only to admissible starting states.
- **Precondition / allowance** — input or caller requirement before an action.
- **Postcondition / transition constraint** — relation `P(s, s')` across one action.
- **Trace/history property** — depends on a sequence of calls, not only the current state.
- **Liveness** — eventually some action succeeds when its premises hold; needs a fairness or
  progress premise and cannot be established by a finite state check alone.
- **Environment assumption** — condition on oracle, token, chain, or external actor behavior.
- **Definition / derived observable** — a helper expression; not a requirement by itself.
- **Hyperproperty / differential relation** — compares paired executions, executions with
  renamed actors, or production vs an independent reference model.

Do not force a transition, replay, approval, liveness, or differential rule into a state
invariant row. Encode it as the right harness check and name its premises. A useful property
may require no new state invariant at all.

## Five discovery lenses

Run each lens separately, then merge only true duplicates. For each lens, record the candidate
id, scope, observation point, provenance, and guarantee.

### 1. Conservation and accounting

For every aggregate, ask what individual components must equal it.

- Sum of per-actor balances/shares/positions equals the tracked whole.
- Internal tracked assets/debt/revenue equal external token balances or custody where the
  protocol promises that relationship.
- Cross-variable identities hold (for example supply, reserves, debt, fees, rewards, and
  locked amounts) after every operation that can change one side.
- Per-entity aggregation equals a global aggregate.
- Fees/rewards are either credited or retained by a documented recipient, not silently lost or
  double-counted.
- Rounding dust has a declared owner and cannot be repeatedly harvested.

Mark conservation identities `SHOULD-HOLD` only when the identity accounts for all relevant
paths and the docs/code make it total. Otherwise record the missing exception as an assumption
and mark the property `EXPLORATORY`.

### 2. Round-trip, conversion, and rounding

For every paired operation and every conversion/preview function:

- Forward then reverse must not leave the actor with more value than they started with.
- Reverse then forward must not create shares/units or reduce protocol obligations.
- Repeated cycles (including dust cycles) must not accumulate profit.
- `preview*`/quote values must bound or match actual execution as specified.
- Rounding direction must favor the protocol unless a spec states otherwise.
- Zero, sub-unit, boundary, and full-balance conversions must not mint value for free.
- A round trip with a legitimate fee should not be asserted as exactly zero; encode the
  documented fee bound instead.

Do not assume `<=` or `>=` from intuition alone; write the direction in the predicate and
check it against the legal witness and falsifier.

### 3. State transitions, entity counts, and monotonicity

For each state-changing action:

- Positive postconditions: what must change.
- Negative postconditions: what must not change for unrelated actors/entities.
- Entity counts: creation/deletion matches the operation.
- Paired-operation symmetry: reversing an operation restores state or leaves value with the
  protocol.
- Monotonic variables: fee indices, reward indices, nonces, and counters move only in allowed
  directions, under documented exceptions (slashing, loss socialization, reset, migration).
- State-machine transitions: only listed enum/flag transitions are reachable from each state.
- Flag/data synchronization: a status flag agrees with the balance/count it represents.
- Pause/emergency modes preserve the documented invariants for entry and exit paths.

For a property about a specific mode or flag, name the triggering state in the statement and
the observation point. If a legal path can change the variable from outside the action, list
that path as an open defeater.

### 4. Adversarial profit, liveness, and boundaries

Think like an attacker who can choose action order, actors, amounts, and timing.

- **Withdrawal liveness** — an actor with a valid claim who follows documented steps can
  withdraw/exit; a denial of service is a finding candidate.
- **Liquidation/repayment liveness** — a valid unhealthy position can be liquidated; a valid
  healthy path can repay/close.
- **Critical-function liveness** — documented normal actions succeed when their legitimate
  preconditions hold.
- **No free profit** — an actor cannot end a sequence with more value than they started with,
  excluding documented yield, rebates, or incentives.
- **First-depositor/share inflation** — a reasonable deposit must mint nonzero shares even
  after direct donations or dust deposits.
- **Same-transaction/flash-liquidity attacks** — check whether transient capital or a
  callback sequence breaks an accounting invariant; model only what the target actually
  permits.
- **Access control** — non-authorized callers cannot take privileged actions or change another
  actor's position without the required approval.
- **Self-destructive state** — an actor cannot make their own position uncloseable unless the
  spec allows it.
- **Boundary stress** — near-zero/sub-unit truncation, full-balance/full-supply operations,
  narrow-type truncation, and cumulative limits that pass per-call but fail in aggregate.

A property that only checks that a revert occurs is weaker than a property checking the
documented state transition. Prefer properties that remain meaningful when a call succeeds.

### 5. Protocol-type specialist templates

Classify the protocol (it can have multiple types) and adapt only templates that fit the
actual scope:

- **Vault/yield (ERC-4626-like):** share price consistency, total assets vs liabilities,
  no share inflation, `max*` functions do not cause unexpected reverts, conversion round trips
  do not create value, zero-state behavior, fee/donation accounting.
- **Lending/borrowing:** solvency, debt backed by collateral, index monotonicity, liquidation
  reduces debt, repay-full clears debt, utilization bounded, user cannot borrow beyond allowed
  limit at the modeled oracle state.
- **AMM/DEX/order book:** pool invariant non-decreasing (or documented fee adjustment), swaps
  do not change LP supply, liquidity mint/burn proportionality, reserves bound outputs, price
  ordering/priority rules, settlement and cancellation liveness.
- **Staking/locking:** lock/unlock accounting, reward index monotonicity where specified,
  reward conservation across claimants, early-exit penalty routing, no reward claim without
  stake, lock-time boundary behavior.
- **Token:** supply changes match mint/burn paths, allowance accounting, transfer/transferFrom
  symmetry, decimals/scaling, callback/reentrancy state changes, zero/fee-on-transfer/rebasing
  behavior only when the target claims to support it.
- **Governance:** quorum/threshold snapshots, vote weight conservation, double-vote prevention,
  proposal lifecycle transitions, timelock delay, cancellation/execution exclusivity.
- **Queue/auction/epoch:** FIFO/priority ordering, no duplicate inclusion, epoch rollover,
  settlement idempotence, unclaimed-fund recovery.
- **Bridge/cross-chain:** message nonce/replay, escrow conservation, finality/confirmation
  assumptions, cancellation/refund accounting, chain-specific runtime assumptions.
- **Escrow/dispute/market:** collateral conservation, outcome settlement exclusivity, fee
  distribution, refund/claim liveness, resolution finality, no double settlement.

Templates are prompts, not findings. Adapt names, units, rounding, fees, and legitimate
exceptions from the target's actual spec. If a template does not fit, record why rather than
forcing it into the property queue.

## Constructing candidates

For each promising property:

1. **Frame the scope.** Name the exact contract, actors, assets, reachable state space,
   observation point (after which call/boundary), and any phase/flag guard.
2. **Write the predicate.** Prefer precise tool-neutral logic over vague words such as
   "valid", "consistent", or "correct". Define symbols and units.
3. **State the harm.** Complete: "A state violating this rule is illegal because ...".
4. **Provide a legal witness.** Give a reachable example that exercises the rule and satisfies
   it. A property that is only true because its antecedent never occurs is not ready.
5. **Provide a falsifier.** Give a minimal violating state/sequence or a kind-specific
   challenge (stalled liveness prefix, paired execution, environment violation).
6. **Check polarity.** Substitute the witness and falsifier literally. For `A is necessary for
   B`, the predicate is `B implies A`; for `A is sufficient for B`, it is `A implies B`.
7. **Split overfit clauses.** A long conjunction mixes obligations and weakens diagnosis; split
   into independently challengeable rows unless the spec defines a single joint guarantee.
8. **Use source-mined constants.** Constants, thresholds, enum values, and limits must come from
   the source/spec; do not invent "interesting" bounds.
9. **Record provenance and review trigger.** Inferred or version-sensitive properties must say
   what evidence would confirm or invalidate them.

If two formulations are plausible because the spec is ambiguous, preserve both, mark the
ambiguity, and send them to property QA rather than choosing silently.

## Output inventory

Use a compact table plus notes. Every row must be one property, not a bundle of different kinds.

| ID | Statement | Scope / observation point | Kind | Provenance + source | Guarantee | Legal witness | Falsifier | Priority | Review trigger |
|---|---|---|---|---|---|---|---|---|---|

Also record:

- **Boundary:** contracts/files/actors and state space considered.
- **Not reviewed:** excluded paths, missing spec sections, and deliberate omissions.
- **Assumptions:** global premises (oracle, token behavior, environment); assumptions do not
  replace per-row assumptions.
- **Next input:** one missing source or decision, if any.

Never describe the inventory as exhaustive or "all invariants found". It is a bounded,
source-based candidate set for the harness and referee.

## Anti-patterns

- A property that restates an implementation line or an internal local variable.
- A property whose assertion can never fail because the handler returns early or its
  antecedent is unreachable.
- A property that checks a cached value or a call return instead of the target state.
- A broad `try/catch` or unchecked call that swallows a failed target call.
- A property that encodes a code bug as the expected behavior, or treats descriptive behavior
  as normative authority.
- A liveness or differential claim mislabeled as a state invariant.
- A tolerance added solely to make a failure disappear.
- Copying source snippets or target-specific details into a public artifact.

## Sources

Adapted and condensed from Pashov Skills `fizz` invariant-discovery agents and property
references (MIT), Aviggiano `security` property guidelines (MIT), and LabLambWorks
`invariant-discovery-skill` (MIT). See [sources-and-licenses.md](sources-and-licenses.md).
