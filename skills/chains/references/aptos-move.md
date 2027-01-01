# Aptos Move Profile

Use for Aptos Move packages: `.move` + `Move.toml` with `AptosFramework`/`aptos`
dependencies, Aptos SDK/account-abstraction integrations.

**Source basis:** **aptos-labs/aptos-agent-skills**
`skills/move/security-audit/SKILL.md` (MIT), **unboundcompute/security-agent-skills**
`auditing-move-resource-ownership` (MIT), and generic Move semantics; **Mysten Sui**
profile checks for shared Move abilities/conservation where applicable.

**Safety:** read-only review; no key/seed access, publishing, signing, or live
transactions; local tests only with approved toolchain. Aptos `aptos-core` is not a
skill source (mixed licensing and no `SKILL.md`); use the official agent-skills repo.

## Coverage table (emit all rows)

| # | Area | Checks |
|---|---|---|
| 1 | Access control | `signer` address checks; `object::owner()`/owner capability; admin/role resources; `global_invariant`/friend visibility; privileged entry functions; account abstraction/paymaster/session key authorization and replay |
| 2 | Input validation | zero/max bounds, vector/string length, enum range, coin/asset metadata/decimals, object existence/type, signer != zero address, `Table`/`SmartTable` keys, unbounded loops/gas DoS |
| 3 | Object safety | `Object<T>` ownership, transfer/ownership checks, object deletion, `ConstructorRef`/`DeleteRef`/`TransferRef`/`ExtendRef` custody, object account capability leakage; linear capability types |
| 4 | Resource/reference safety | `move_from`/`borrow_global`/`borrow_global_mut`/`exists`: preserve resource invariants; move/borrow rules; `acquire`/dynamic field; reentrancy via external module calls/friend functions; resource leaks/duplication; abilities (`store`, `key`, `drop`, `copy`) misuse; `drop`/`store` on fungible assets or claims |
| 5 | Arithmetic | checked arithmetic (`u64`/`u128`/`u256`), overflow/underflow, casts/truncation, decimal scaling, fee/interest rounding, share conservation |
| 6 | Generics & phantom types | caller-chosen type arguments, `phantom` type parameter trust, witness/type-based authority, generic coin/asset confusion, `Coin<T>` vs `FungibleAsset` units |
| 7 | Testing & invariants | unit tests for negative cases, abort codes, invariant/conservation tests, adversarial sequences; fuzzing where supported |
| 8 | Lifecycle & upgrade | package publish/upgrade policy, `init_module` one-time assumptions, reinitialization, migration/versioned resources, stale/orphaned resources after upgrade, epoch/vesting/timestamp boundaries |
| 9 | Modular accounting | global storage key isolation (address+type), duplicate resource creation/overwrite via `move_to`, cross-module access assumptions, oracle/freshness, fee/pause/admin controls |

## High-signal checks

- **Resource conservation:** build an asset ledger per coin/fungible asset:
  minted == burned + balances + reserves + pending + fees. Check `mint`, `burn`,
  `extract`, `merge`, `join`, `split`, `deposit`, `withdraw` paths preserve supply and
  units.
- **`move_to` collisions:** a function that `move_to`'s a resource at a caller-chosen
  address must ensure no existing resource of that type is overwritten/aborted in a
  way that bricks state; `borrow_global` assumes prior creation.
- **Object refs:** `ExtendRef`/`TransferRef`/`DeleteRef`/`ConstructorRef` are
  linear authority. Check they are stored/destroyed safely, not exposed in public
  functions, and that `object::owner()` is checked where required.
- **Account abstraction:** authenticate the actual signer (not a supplied address),
  validate session-key policies/expiry, nonce/domain separation (chain ID, module
  address, function, sequence number), replay protection, fee-payer/paymaster
  authorization, and fallback/`abort` handling.
- **Generics/witnesses:** a public generic function where the caller supplies the
  type parameter is caller-controlled authority; require developer-fixed types or
  witness with provenance checks.
- **Init/upgrade:** `init_module` runs once at publish; check no public
  reinitialization path, functions callable before init, and versioned state
  migrations that leave stale resources reachable.
- **Timestamps/epochs:** `timestamp::now_seconds()`/`now_microseconds()` and epoch
  boundaries; test boundary equality and stale/overflow values.

## Evidence and PoC

- Use Move unit tests (negative/abort cases) and invariant/conservation tests where
  the toolchain is available; otherwise mark dynamic evidence blocked.
- Cite exact `file:line`, module address/name, function, and resource type.
- Report only concrete reachable impact (fund loss, lock, unauthorized state change,
  broken accounting, DoS). Missing test coverage alone is not a finding.
