# Harness Patterns and Setup

This reference covers entry-point selection, harness structure, handlers, ghosts/snapshots, and
setup. The pipeline's throwaway-workspace, scope, pre-flight, and candidate-ingest rules remain
authoritative.

## Entry-point selection

Start from `fuzzing/target-functions.json` (derived from in-scope rows in `functions.csv`). Never
add a handler for a function outside that list. Keep a mapping from every selected target
function to the handler that reaches it; a function with no handler needs a recorded reason.

### Prefer by default

- core user flows: deposit, withdraw, mint, redeem, borrow, repay, stake, unstake, swap,
  claim, settle, cancel, liquidate, place/cancel order;
- recurring permissioned flows: harvest, rollover, notify/reward, rebalance, settle, keeper
  actions;
- edge actions that can break accounting, mode transitions, or fund safety.

### Exclude by default

- `view` and `pure` functions (check them as properties or canaries, not stateful entrypoints);
- one-time migrations/bootstrap functions unless the run explicitly targets deployment;
- internal plumbing exposed as `external` only for contract-to-contract calls;
- routine parameter setters that only tune configuration without meaningful state-machine
  pressure.

### Include carefully

Keep a permissioned/configuration action when it changes fee routing, caps, oracle state,
collateral rules, pause/shutdown mode, roles, or sequencing against user flows. Classify primary
functions (frequent direct handlers) and secondary functions (less frequent; grouped into a
dispatcher). Ask: would a real actor call this directly; does it unlock an important state
transition; would omitting it miss a lifecycle edge; is it better exercised indirectly?

### Scope map example

```text
target function (file:line)          handler(s)                 tier
Vault.deposit(uint256)               vault_deposit,             primary
                                     vault_deposit_clamped,
                                     vault_deposit_smallAmount
Vault.setFee(uint256)                vault_secondary(selector)  secondary
```

## Harness structure

Use the run's Chimera/recon-magic layout or the repository's established equivalent. A standard
Chimera-shaped campaign separates:

- **Setup** — deploy contracts, configure dependencies, create/fund actors, grant roles, set
  approvals, seed initial state.
- **TargetFunctions / handlers** — expose natural protocol actions with actor selection.
- **Properties** — assertions/invariants and property entrypoints; assertion-mode helpers such
  as `t`, `eq`, `gte`, `lte` by local convention.
- **BeforeAfter / snapshots** — track state needed for delta properties.
- **CryticTester / fuzzer entrypoint** — the contract Medusa/Echidna calls.
- **CryticToFoundry / deterministic reproducer** — hardcoded failing sequence for Foundry
  regression.

For an existing project that already has invariants/recon harnesses, extend the local pattern
rather than creating a parallel incompatible layout. Do not import another harness wholesale
without reading and adapting it to the scope gate.

### Separation rules

- Deploy and configure in setup, not inside random handlers, unless a minimal prerequisite must
  be performed to make one action reachable. Document any such shortcut.
- Keep actors and assets explicit. Let the fuzzer choose actor, amount, order, and timing through
  manager helpers instead of scripting a fixed story.
- Do not use broad `try/catch` to force artificial coverage or hide a failing target call. Let
  expected reverts occur naturally.
- Do not build "surface", "sweep", or "coverage" handlers whose only purpose is to execute
  lines or force require/revert branches.
- Save shortcuts (combining actions) for behavior that is intrinsically atomic or difficult to
  discover, such as approve-then-deposit, quote-then-execute, permit-then-transfer, or a forced
  liquidation scenario. Name the shortcut and document why it is atomic.

## Handler patterns

Handlers commonly have two layers. Both are public fuzzer entrypoints.

### Unclamped layer

- Thin wrapper around the real target call with unrestricted parameters.
- Applies the correct caller context/role modifier (users use the actor helper; admin/keeper
  actions use the matching role).
- Forwards to a narrow internal helper or directly calls the target; keep protocol semantics
  visible.
- Performs state updates for ghosts/snapshots and specific checks after the target call
  succeeds. A revert rolls those updates back naturally.
- Do not restrict caller identity merely because parameters are unrestricted.

### Clamped layer

- Bounds and prepares high-signal inputs, maps arbitrary addresses to known actors, selects
  valid ids from tracked state, sets required approvals, and then forwards to the unclamped
  handler.
- Prefer semantic bounds over arbitrary caps: token balance, allowance, owned shares, current
  valid id, source constant, or deadline.
- Do not duplicate the protocol call inline if forwarding to the unclamped layer is practical.
- If the correct bound is unclear, keep it loose and leave a targeted `// TODO: tighten bound`
  in the private workspace; never guess a value that changes the tested protocol.
- Do not pre-check every success condition; invalid states and reverts are part of fuzzing.

### Actor context

When an external call or helper precedes the targeted call, place the actor prank/context
immediately before the target call, or use the framework's actor helper consistently. The
mandatory pre-flight linter checks this specifically: a `vm.prank(_getActor())` placed before an
earlier external call can be consumed by the wrong call, so the target runs as the wrong actor.
Avoid prank leaks; stop/restore the context after the target call if using low-level prank
calls directly in setup/shortcuts.

Admin handlers must use the real admin/role context, not the generic user actor. For a user
action that pulls tokens, set approval from the same actor that calls the target.

### Donation handlers

If the protocol manages native or ERC20 value, include donation entrypoints where relevant:

- `<Contract>_donateETH` — sends arbitrary native value into the protocol;
- `<Contract>_donateERC20` — transfers arbitrary ERC20 amount (optionally token choice) to the
  protocol.

Donations expose first-depositor, share-price, accounting, and fee-on-transfer assumptions.
Use the protocol's actual token set where possible; keep mocks explicit.

### Boundary-value stress variants

For each clamped handler, add stress variants only where the code path has the relevant pattern.
Read the target path; do not add all variants mechanically.

1. **Near-zero / sub-unit** — paths with division, `mulDiv`, decimal scaling, or conversion.
   Drive values toward and below the divisor so truncation to zero is testable.
2. **Full amount / max state** — operations that can consume the entire balance, debt, supply,
   or available liquidity. Use the current on-chain/view amount, not a hardcoded large number.
3. **Narrow-type boundary** — storage or casts using `uint8`/`uint80`/`uint96`/`uint128`/
   `uint160` or packed fields. Push accumulation toward the type boundary through the real
   accumulation path; derive it from the type maximum or documented cap.
4. **Cumulative bypass** — per-call limits that may not track cumulative totals over repeated
   calls or actors. Track the aggregate in a ghost and assert the documented cap.

### Secondary-tier dispatcher

Give secondary functions one public dispatcher with a small selector so they are called less
frequently without being excluded:

```solidity
function vault_secondary(uint8 selector, uint256 arg0, address arg1) public {
    selector = uint8(selector % 3);
    if (selector == 0) _vault_setPaused(arg0 > 0);
    else if (selector == 1) _vault_setFee(arg0);
    else _vault_setAdmin(arg1);
}
```

Keep the per-function unclamped variants internal when dispatched; make the dispatcher payable
if any wrapped function forwards value. Preserve correct actor context for each branch.

### Tracked objects

Track created positions, orders, markets, epochs, or vaults as they are created, then select
from that tracked set for cancel/decrease/close/liquidate handlers. Arbitrary ids mostly cause
trivial reverts; tracked ids exercise lifecycle edges. Add a small array or manager helper rather
than scanning unbounded state in a loop.

## Ghost variables and snapshots

### Ghosts

Use ghosts only for state needed by an actual property:

- cumulative deposits/withdrawals/mints/burns/fees;
- counts of active actors/positions/orders;
- monotonic extrema or last-change timestamps;
- cumulative amounts for a per-call-vs-aggregate limit.

Declare them in the shared base/struct, initialize deterministically, and update them only after
the corresponding target call succeeds. Put updates in the unclamped handler so clamped and
direct calls share the same accounting. Do not add speculative ghosts "just in case"; they add
noise and gas.

### Snapshots

Use snapshots for delta properties (value paid vs received, shares minted, debt reduced, reward
paid). Capture only required fields before the call, then after a successful call, then evaluate
the specific property. Snapshot reads must not revert; handle view functions that can revert
explicitly. Avoid snapshotting every handler when no delta property consumes it.

### Harness contracts

Prefer public getters and interfaces. Create a minimal harness inheriting the target only when a
property genuinely needs private/internal state not exposed otherwise. Keep it ABI-compatible so
handlers still use the real contract surface. Do not wrap away access control, state updates, or
modifiers in the harness.

## Setup playbook

### Source priority

Look for existing setup logic before writing deployment code:

1. in-scope integration tests;
2. base test fixtures;
3. deployment scripts;
4. helper contracts used by tests;
5. constructor/initialize signatures in source.

Reuse in-protocol dependencies where practical. Use mocks only for genuinely external or missing
infrastructure (external tokens, oracle, complex third-party contracts). Prefer a local mock
that matches the relevant public behavior and document any differences.

### Required setup wiring

- deployment order and constructor arguments;
- proxy deployment, initialization calldata, and admin separation when upgradeable;
- registry/service-locator wiring;
- role grants/ownership transfer and scoped roles;
- seed balances, token approvals, and funding for actors;
- market/pool/strategy/oracle configuration needed for handlers to reach meaningful state;
- initialization calls and required delay/epoch setup.

### Upgradeable contracts

Detect upgradeability from `_disableInitializers`, `initializer`/`reinitializer`, or proxy
patterns. Deploy implementation, proxy, and initialization through the project's own proxy
pattern. Use a dedicated proxy admin that never calls implementation functions directly. Do not
assume a plain constructor is enough when initialization controls ownership or roles.

### Signature-dependent entrypoints

If selected functions require signed orders, permits, quotes, or price updates, put a known
test-only private key constant in the setup harness, register the corresponding address as an
approved signer, and construct signatures with `vm.sign`. Never use a real key or environment
secret. If the signature/router layer is too costly and the target exposes the underlying
manager, target the manager directly and record the boundary/tradeoff.

### TODO rule

Leave `// TODO` only when:

- the dependency is truly external and the correct mock/fork source is target-specific;
- a constructor/business value cannot be inferred safely from source/tests/docs;
- a privileged operational decision requires operator input.

Each TODO says what is missing and why a safe default is unavailable. A TODO is not a license to
skip a target function silently.

## Mandatory pre-flight

Before any long fuzzer run:

1. Compile in the throwaway workspace (`forge build` or the target toolchain's build).
2. Run short Foundry/unit smoke checks for the setup and handlers.
3. Run the chimera-test-linter checklist from
   `deps/recon-magic-framework/prompts/agent/chimera-test-linter.md` over the generated harness,
   as required by `fuzzing-pipeline.md`.
4. Verify actor context, target call placement, role modifiers, clamped/unclamped wiring,
   ghost/snapshot ordering, scope coverage, and deterministic reproducer entries.
5. Record the pre-flight result and any unresolved harness warning. A harness with a known
   actor-context or scope defect does not enter a long campaign.

## Sources

Adapted and condensed from Pashov Skills `fizz` (`references/selection-policy.md`,
`handler-patterns.md`, `setup-playbook.md`, `property-generation.md`, and handler templates;
MIT) and Aviggiano `security` (`stateful-invariant-testing`, `foundry-deploy-fixtures`, MIT). See
[sources-and-licenses.md](sources-and-licenses.md).
