# Starknet / Cairo Profile

Use for Cairo targets: `.cairo` files, `Scarb.toml`, Starknet contracts, L1-L2
bridges, account abstraction, `snforge` projects.

**Source basis:**
- **Trail of Bits `cairo-vulnerability-scanner`** (`trailofbits/skills`,
  CC BY-SA 4.0) — 6-pattern coverage list, coverage-table and rationalization rules.
- **keep-starknet-strange/starknet-agentic** `cairo-auditor` + `cairo-testing` +
  `account-abstraction` (MIT repo; frontmatter MIT/Apache-2.0) — vulnerability
  database, semgrep-style rules, testing modes, AA checks.
- **0x-shashi/web3-audit-skills** cairo-scanner (MIT) — secondary pattern list.
- **unboundcompute/security-agent-skills** (MIT) — signature/replay/access-control
  gates.

**Safety:** the upstream `cairo-auditor` examples read `PRIVATE_KEY` and call
state-changing methods (`invoke`, `execute`, `waitForTransaction`). **Do not copy or
run those examples.** This profile is read-only/fork-only: no signing keys, no live
transactions, no mainnet calls. Use `snforge test`/unit tests locally; no tool
install (Caracal etc.) without operator approval.

## Mandatory Trail of Bits 6-pattern coverage table

Emit all 6 rows with `found` / `clear` / `n/a` + evidence/reason.

| # | Pattern | Verdict | Evidence |
|---|---|---|---|
| 1 | `felt252` arithmetic overflow/underflow (wraps in field; use `u128`/`u256`/checked) | | |
| 2 | L1→L2 address conversion not validated against `STARKNET_FIELD_PRIME` | | |
| 3 | L1→L2 message failure has no cancellation path (stranded funds) | | |
| 4 | Overconstrained L1↔L2 interaction (couples state and blocks progress) | | |
| 5 | Signature replay (missing nonce, nonce reuse, or domain separator missing chain/contract) | | |
| 6 | Unchecked `from_address` in `#[l1_handler]` (any L1 contract can drive it) | | |

## Extended Cairo/Starknet checks

1. **Access control & initialization.** Missing/comment-outed guards, unprotected
   initializer/reinitializer, constructor-vs-init ordering, owner/admin transfer
   without two-step, privileged functions callable via `#[external(v2)]`/component
   exports, `get_caller_address()` vs `get_contract_address()` mistakes, account
   self-calls/session keys. Check syscall `call_contract_syscall` fallback/selector
   handling (e.g., `__default__`/`__execute__` dispatch) and unvalidated selectors.
2. **Upgrades.** Immediate upgrade without timelock/guardian; unvalidated class hash;
   storage layout compatibility across upgrades; old/new class version reachability;
   `replace_class_syscall` authorization; upgrade function callable by arbitrary
   caller; initialization of new storage slots; migration reentrancy.
3. **L1↔L2 messaging.** In `#[l1_handler]`: validate `from_address` against the
   authorized L1 contract (nonzero, exact stored address), never allow any L1
   contract; validate message payload/order/address ranges; L1 side must validate L2
   address < STARKNET_FIELD_PRIME and handle L1→L2 messaging failure/cancellation;
   L2→L1 send_message_to_l1 authorization and replay; symmetric validation on both
   sides; check overconstrained interactions that can trap funds.
4. **Arithmetic & precision.** `felt252` arithmetic wrapping (balances/amounts/
   supply must use sized/checked types); signed division/rounding; decimal scaling;
   fee bounds; share/pool exchange rate; overflow in `u128`/`u256` casts; Cairo 1
   native overflow checks for sized ints vs `felt252` distinction.
5. **Signature/account abstraction.** Nonce tracking, increment-after-use, domain
   separator includes chain ID and contract address, EIP-712-like struct hash,
   `is_valid_signature` vs `__validate__` semantics, session-key policy validation/
   expiry/revocation, multisig threshold/replay, account self-call/execute path,
   paymaster/fee-token handling, staged/outside-execution rules.
6. **Storage/state trust.** Stale cached reads/writes, unchecked external call
   return/status, unvalidated class hash, storage address collisions, component
   storage sharing hazards, events/offchain assumptions, precision loss, oracle
   freshness/manipulation, fee bounds, reentrancy via external calls/components.
7. **Denial of service.** Unbounded loops over storage/arrays/maps, expensive
   `felt252`/hash operations on attacker input, Cairo compute/gas limits, panic on
   malformed input, short string/ByteArray length handling.

## Testing and evidence

- Use `snforge` unit/integration/fuzz/fork tests and `scarb` build only in a throwaway
  workspace; no target edits. Test modes: unit, integration, fuzz, fork, regression.
- Negative tests for `from_address`, nonce replay, wrong chain/contract domain,
  unauthorized upgrade/init, overflow boundaries, malformed payloads.
- Do not run upstream `cairo-auditor` scripts that may invoke live RPC/transactions;
  if scripts are used, read and sandbox them first (local static analysis only).
- Optional Caracal scan (`caracal detect src/`) requires a Cargo install — approval
  first. A clean Caracal run covers only a subset of the 6/7 patterns; report which.
- PoC evidence boundary: Starknet fork test (`snforge --fork-url`) if available; no
  mainnet live tx. Cite ABI/selector/class hash and storage addresses.

## Rationalizations to reject

- "Cairo 1 checks overflow, so arithmetic is safe" — name the types; `felt252` does
  not behave like sized integers.
- "The L1 side validates that" — cite the L1 contract line; unverified `from_address`
  is the canonical bridge bug.
- "Caracal reported nothing" — it covers a subset and not logic-level issues.
- "It's behind governance/admin" — trace the real authorization; admin/governance
  can be compromised or misconfigured.
- "Small contract, patterns don't apply" — every `n/a` needs a one-clause reason.
