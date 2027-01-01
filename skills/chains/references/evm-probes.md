# EVM Advanced Probes (chain-agnostic)

Use for **every EVM/Solidity/Vyper target** in addition to the normal OpenAudit
pipelines. These probes turn five high-signal review disciplines into explicit
coverage rows so they are not lost between tools and contracts.

**Source basis:** adapted for OpenAudit from
[zerocoolailabs/zeroskills](https://github.com/zerocoolailabs/zeroskills) —
`slot-sleuth`, `symmetry-sniper`, `test-terminator`, `univ4-hook-harbinger`,
`vyper-vanguard` (no license metadata; adapted with attribution per operator
direction). Rewritten to fit OpenAudit's evidence and referee rules.

**Safety:** static/read-only. To validate a probe, run only existing or new tests on a
local fork/throwaway workspace; never edit target source, never broadcast, never
request keys or seed phrases.

## Mandatory coverage table

Emit this table in the pipeline report. Each row verdict is `found`, `clear`, or
`n/a` with evidence/reason. Mark applicability gates explicitly; a failed gate is
`n/a` with the gate reason, not a silent skip.

| ID | Probe | Applicability gate | Verdict | Evidence |
|---|---|---|---|---|
| EP-1 | Storage & upgrade slot safety | state-mutating logic + storage-risk signal | | |
| EP-2 | Paired-operation symmetry | paired ops or single-vs-batch variants | | |
| EP-3 | Test-suite intelligence | tests/fuzz/invariant suite present | | |
| EP-4 | Uniswap v4 hook / custom accounting | IHooks/BaseHook/unlock callback/nonzero PoolKey.hooks | | |
| EP-5 | Vyper semantics | `.vy`/`.vyi`/Vyper artifacts or primitives | | |

Only report issues with a reachable attacker path and concrete value, authority,
accounting, solvency, or liveness impact. All candidates still go through the
referee and PoC gate.

---

## EP-1: Storage and upgrade slot safety (`slot-sleuth`)

**Applicability (both required):**
1. state-mutating logic intended to persist balances, shares, positions, roles,
   configuration, totals, escrow mappings, or records; and
2. at least one storage-risk signal: struct/array/mapping writes, inline assembly
   `sstore`/`sload`, manual `bytes32` slots / `StorageSlot`, or proxy/upgrade/
   diamond/delegatecall architecture.

**Checks:**
1. **Storage inventory and writers.** Map persistent variables and every writer:
   external/public mutators, reachable internal helpers, privileged/admin/upgrade
   paths, manual slot operations. Anchor every finding to a specific variable + write.
2. **Lost writes / memory-vs-storage confusion.** Look for a storage-backed struct,
   mapping element, or array entry copied into a memory/value temporary, mutated,
   and never written back. Report only if all paths fail to persist, and surrounding
   logic expects persistence (function name, emitted event, later read, accounting/
   permission dependency). Exclude `view`/`pure`, intentional copy-return helpers,
   genuine storage references, and write-back through helpers on every path.
3. **Attacker-influenced slot writes.** Untrusted input reaches the final slot/key of
   a write through assembly, custom slot math, mapping key construction, or
   delegatecall modules/registries without strict validation/allowlist/provenance.
   Report if it can corrupt owner/config/balances/implementation/governance state.
   Exclude fixed constants in standard patterns and tightly validated keys.
4. **Upgrade layout collisions.** Proxy/upgrade/diamond architecture with inheritance
   layouts lacking gaps, hand-rolled slot constants inconsistent with EIP-1967, or
   facets/modules declaring overlapping state without a shared storage struct.
   Report a concrete demonstrable collision as a finding; a credible upgrade-only
   collision is an upgrade-safety risk (still candidate, clearly labeled).
5. **Other storage semantics.** Deleting mapping/struct entries while leaving index
   arrays/totals/role flags inconsistent; bit-packing/bitmap logic leaving stale bits;
   uninitialized storage reads used for auth or accounting.

---

## EP-2: Paired-operation symmetry (`symmetry-sniper`)

**Applicability:** obvious inverse/mirror operations (deposit/withdraw, mint/burn,
stake/unstake, add/remove, open/close) or single-vs-batch/multicall variants over
the same state/assets. Establish intended symmetry from naming, docs, events,
interfaces, or tests before calling a difference a bug.

**Checks:**
1. **Map pairs.** Include router/wrapper functions vs the core functions they call.
2. **State and value diff.** Compare storage updates, asset movements, fees/burns/
   escrow, boundary cases (zero, max, partial fill, cancellation). Report when the
   pair fails to conserve or invert the tracked quantity (shares, totalAssets,
   balances, debt) with attacker gain, fund leakage, locked funds, or accounting drift.
3. **Authorization parity.** A guard (role, ownership, allowlist, pause, limit) on
   one side missing on its counterpart, permitting unauthorized exit/withdraw/burn/
   close. Exclude documented-safe differences with no attacker reach.
4. **Rounding, fees, round-trips.** Rounding direction per side and fee application
   over a full cycle; report profitable round-trips, fee skips, or repeated
   attacker-favorable drift.
5. **Batch vs single parity.** Per-item validation/access control, per-item vs
   per-batch limits, and failure handling (atomic vs partial). Report when the batch
   path skips a check and an attacker can exploit it or cause griefing/accounting drift.

---

## EP-3: Test-suite intelligence (`test-terminator`)

Treat tests as claims to verify against production, **not** as proof of safety.
Only report production-reachable impact; missing coverage alone is not a finding.

**Checks:**
1. **Extract invariants encoded by tests.** Assertions, expected reverts, invariant
   properties, postconditions (balances, supply, solvency, authorization, prices,
   transitions, withdrawal safety). Trace each claim to the production guard; report
   a reachable production path that violates it with concrete impact.
2. **Fixtures and mocks as assumptions.** Roles/liquidity/balances/timestamps/trusted
   dependencies forced by setup; stubs assuming behavior real dependencies do not
   guarantee. Report when an attacker reaches the function without those preconditions.
3. **Missing/one-sided coverage.** Public/external value-bearing paths with no tests or
   only happy-path tests; sequences stopping before final state (deposit without full
   withdraw, queue without execution/cancel, creation without closure, loss without
   recovery). Report only when the uncovered path has a reachable vulnerability.
4. **Filtered or avoided inputs.** Inspect `assume`, `bound`, custom guards, skipped/
   commented tests, TODO/flaky workarounds, seeded minimum balances, fixture-chosen
   thresholds. For each excluded class, check production reachability and behavior;
   report harmful reachable behavior.
5. **Name-vs-proof mismatch.** Tests named "full", "all", "final", "zero",
   "unauthorized", "reverts" that stop short of the claimed condition. Treat as a lead;
   report only if production violates the promised behavior through a reachable path.
6. **Cross-suite assumption conflicts.** Same state exercised by unit/integration/
   invariant/e2e suites with incompatible assumptions; trace across contracts,
   services, keepers, routers, settlement. Report when it breaks a production flow,
   corrupts shared state, or makes a required operation fail.

---

## EP-4: Uniswap v4 hooks and custom accounting (`univ4-hook-harbinger`)

**Applicability:** `IHooks`, `BaseHook`, `IUnlockCallback`, nonzero `PoolKey.hooks`,
swap/liquidity/donate/initialize callbacks, `BeforeSwapDelta`/`BalanceDelta`/return-
delta flags/custom accounting/dynamic fees, hook-owned liquidity/vaults/receipt
tokens/range orders/JIT penalties/anti-MEV state. Otherwise `n/a`.

**Checks:**
1. **Permission bits and deployed identity.** Decode all 14 permission bits from the
   deployed hook address and compare with implemented callbacks, `getHookPermissions()`,
   constructor checks, deployment inputs/tests, runtime bytecode. Trace privileged
   paths changing implementation/routers/pool domains/pricing dependencies/fees/exit
   behavior; verify upgrade preservation of layout and address-bit invariants. Check:
   callbacks implemented without bits; encoded callbacks missing/unexpectedly
   reachable; return-delta flags without parent flag; proxy address bits diverging
   from behavior after upgrade; unreproducible CREATE2 inputs; callback selector/ABI
   tuple length/type/order/field mismatch. Report only when it disables security
   logic, enables unintended behavior, corrupts callbacks, or breaks swaps/LP/exit.
2. **Authentic PoolManager; forged context.** Every hook entrypoint and unlock
   callback authenticates canonical PoolManager or an explicitly trusted dispatcher.
   Validate complete intended `PoolKey`/`PoolId`; treat callback `sender` as an
   operator/router unless proven economic user; treat `hookData` as untrusted and
   bind every security-relevant domain element (chain, hook, PoolId, operation,
   direction, amount, limits, payer, recipient, nonce, deadline) when it authorizes
   or prices. Test trusted router via another route/pool; hostile pools (fake or
   reversed currencies, alternate fees/tick spacing, protocol-issued receipt/LP
   tokens); fee-on-transfer, rebasing, callback-enabled, pausable, freezable,
   blacklistable, unusual-decimal tokens where accounting claims support.
3. **Pool isolation and lifecycle.** Partition shared state by complete economic
   domain (PoolId, owner/operator, ticks, salt, market, vault, epoch, order identity).
   Exercise intended router, direct PoolManager, minimal attacker unlocker, hook-
   initiated PoolManager calls. Test `noSelfCall` (self-calls skip callbacks), zero-
   liquidity modifications, fee-only collection, `donate` as independent accounting
   ingress, partial/full removal, range changes, pause/emergency exit, repeated/
   attacker-controlled initialization, uncleared transient/pending state. Report
   alternate lifecycle paths that skip auth/accounting, reset age/penalty, capture
   fees, contaminate pools, replay init, or block withdrawal.
4. **Deltas, custom accounting, settlement.** Review all four swap quadrants (exact
   input/output x zero-for-one/one-for-zero; specified currency differs by quadrant).
   Trace `amountSpecified`, `BeforeSwapDelta`, native swap delta, after-swap delta,
   hook delta, caller delta, final balances: sign direction, token ordering, int128
   truncation, signed-to-unsigned casts, return-delta permissions, exact-output fills,
   slippage after hook adjustments. Track transient deltas per address and currency;
   never accept a cross-account/cross-currency sum as settlement proof. If
   `beforeSwap` offsets native swap to no-op, treat hook as complete AMM and verify
   conservation/liquidity/pricing/fees/slippage/exact-output/rounding. Trace every
   unlock branch through `settle`, `settleFor`, `take`, ERC-6909 claims, native,
   `clear`; test direct transfers/donations before settlement; reject absolute-balance
   accounting allowing another pool's assets to satisfy this operation.
5. **Dynamic fees, JIT penalties, time state.** Separate dynamic-fee marker, stored LP
   fee, per-swap override; verify initialization, override flags, bounds, persistent
   update authority. For every oracle/price input verify source, units, decimals,
   freshness, observation window, manipulation resistance, invalid values, sequencer
   liveness/cross-chain finality; test stale/reverted/delayed/out-of-order updates.
   Test fee update -> victim swap -> restore; old position + minimal add + immediate
   removal; fee-only collection then penalty-sensitive removal; penalty donation then
   collection by another account; price manipulation -> first-block/epoch checkpoint
   -> value action -> restore; direction changes/multiple swaps in one tx; exact-output
   at extreme fees. Verify post-swap values are not written across elapsed intervals;
   first update must not freeze manipulable spot as trusted checkpoint.
6. **Math, shared custody, callback liveness.** Trace units/rounding through all
   conversion paths: zero/max inputs, `type(int256).min`, zero denominators, cast
   bounds, mixed decimals/fixed point, discontinuities, monotonicity, invertibility,
   cumulative drift. Test non-aligned/min/max ticks, exact boundary crossings, empty
   ranges, single-wei liquidity, first deposits, donations, repeated minimum
   withdrawals, deposit-withdraw round-trips; bound loops over ticks/orders/epochs/
   positions. Never treat whole token balance as one pool's reserves (vault yield,
   rebases, fees, ERC-6909 claims, recursive pools). Trace external calls during
   callbacks: cross-pool/cross-operation reentrancy with live pending context,
   read-only observation of incomplete accounting, overwritten pending context,
   malformed/ignored external returns, selective reverts, ERC-20/777/721/1155 and
   flash-loan callbacks, worst-case gas growth. Classify dependencies: safety checks
   fail closed; optional rewards/cleanup/integrations must not block safe exit; stale
   pricing must not silently fall back.

---

## EP-5: Vyper language and accounting semantics (`vyper-vanguard`)

**Applicability:** `.vy`/`.vyi`/Vyper artifacts, JSON ABI imported into Vyper, Vyper
build/deploy configs, or primitives `raw_call`, `@raw_return`, `send`,
`create_from_blueprint`, `raw_create`, `convert`, `slice`, `concat`, `extract32`,
`unsafe_*`, `sqrt`, modules, interfaces. Otherwise `n/a`.

Record compiler version, EVM version, and build flags; only report version-dependent
behavior with a concrete exploit path. Do not center the review on historical
compiler CVEs.

**Checks:**
1. **Raw calls, raw returns, proxy-like forwarding.** `revert_on_failure=False` with
   ignored/premature `success`; insufficient/unchecked `max_outsize` before decoding/
   trusting returndata; user-controlled target/calldata/value/gas/delegate/static
   mode; accounting assuming value moved when call mode cannot move it; returndata
   used for auth/pricing/amounts/recipients/routing/settlement. Treat `@raw_return`
   as proxy-like: mixed ABI/raw return paths, raw bytes to ABI-expecting callers,
   user-controlled delegatecall targets, storage mutation through forwarded calldata.
   Report only caller-controlled paths trusting wrong target/return/success/storage.
2. **Factories, blueprints, child identity.** `create_from_blueprint`, `raw_create`,
   `create_copy_of`, `create_minimal_proxy_to`, `salt`, `raw_args`, `code_offset`:
   user-controlled blueprint/initcode/target/salt/value without allowlist/codehash;
   trusting address before runtime code/initialization verified; `revert_on_failure=
   False` treating failed deploy/zero address as real; directly callable blueprints
   with constructor/init side effects; children inheriting stale unsafe assumptions.
3. **Reentrancy and observation windows.** Modern Vyper enables a global lock when
   nonreentrancy is on, but `#pragma nonreentrancy on` is file-scoped and `@reentrant`
   opts functions/getters back out. Public getters matter when consumed by contracts/
   keepers/oracles. For each external interaction: what accounting is incomplete; can
   callback/default function/token hook/proxy/second function observe or mutate it;
   can read-only observation affect pricing/oracle/settlement/liquidation/keeper;
   are imported module/exported functions outside the assumed lock policy. Historical
   keyed-lock compiler branches only if the pinned compiler is old.
4. **Modules, interfaces, ABI drift.** Module state without `initializes`/dependency
   init order; `uses:` deferring init; `exports:` exposing module functions bypassing
   top-level auth/accounting/hooks/nonreentrancy; imported files lacking assumed
   pragma/settings. `.vyi`/inline/JSON ABI: mutability mismatch (`view` target that
   mutates/reverts under STATICCALL), too-small/unchecked dynamic return bounds,
   `default_return_value` hiding missing ERC20 returns where failure must be explicit,
   default-argument interfaces missing implied selectors, `skip_contract_check` on
   EOAs/destroyed/undeployed CREATE2 addresses. Report only if it feeds value,
   authority, accounting, routing, or initialization.
5. **Bytes, conversion, side effects.** Caller-controlled bytes/signatures/IDs/routing/
   keys/returndata through `slice`, `concat`, `extract32`, ABI decode, `Bytes[N]`
   equality. For `convert`: bytes/address padding rotation, bytes-to-signed-int sign
   extension, decimal truncation, signed division rounding toward zero, signed/unsigned
   boundaries, narrowed types in shares/indices/fees/flags. Flag side-effectful
   expressions inside builtins/operators/logs/augmented assignments/creation args where
   a read and mutation touch the same state; split temporaries.
6. **Math, solvers, shares, sequencing.** Iterative solvers (Newton, binary search,
   fixed-point, invariant/rate updates): missing cap/convergence/input-domain checks,
   convergence to wrong root/branch feeding price/shares, truncation collapsing small-
   balance terms, attacker-favorable rounding across repeated cycles, dust/empty-pool/
   first-depositor share inflation, zero-amount calls mutating timestamps/checkpoints/
   rates/claims/events/cooldowns, derived state not invalidated with primary state
   (supply, rates, normalizers, invariant D, reserves, debt indexes), `multicall`
   sequencing of individually harmless functions. Review `unsafe_add/sub/mul/div`,
   `pow_mod256`, hand-written formulas with operand provenance and value impact.
