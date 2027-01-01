# NEAR Contract Profile

Use for NEAR smart contracts: Rust with `near-sdk` / `near-sdk-rs`, WASM contract
crates, cross-contract callbacks, FT/NFT standards, NEAR Intents integrations.

**Source basis:** **near/agent-skills** (`near-contract-audit`,
`near-smart-contracts`; repo Apache-2.0, `near-smart-contracts` frontmatter MIT;
reference/adaptation). The audit skill is thin; its detector table and the
development skill's callback/storage/upgrade notes are expanded below.

**Safety:** read-only review; no keys, seed phrases, devnet account/keychain
creation, deployments, or state-changing calls. The upstream dev skill uses
`curl | sh` installers and devnet CLI actions — **do not run them**. Local `cargo
test`/sandbox only with approved toolchain; no installs without operator approval.

## Coverage table (emit rows with found/clear/n/a + evidence)

| Severity | Check | Details |
|---|---|---|
| High | Non-private callback | Cross-contract callbacks must be `#[private]` (or equivalent `predecessor_account_id == env::current_account_id()` check); missing allows anyone to invoke callback with forged results |
| High | Reentrancy | Cross-contract calls before state updates/checks; callback can re-enter public methods; check CEI ordering, guard state, escrow/withdrawal ordering |
| High | Native integer JSON interface | Near SDK serde/JSON integer behavior: u64/i64 etc. serialized as strings vs JSON numbers across JS/SDK callers; malformed/overflow integers, signed/unsigned mismatches, `serde_json` edge cases in args/returns |
| High | Unsaved collection changes | Mutations to `LookupMap`/`IterableMap`/`UnorderedMap`/`TreeMap`/nested collections that are not written back (`storage_write`) — common with `.get()` returning owned values or nested map/vector mutation |
| High | Owner/access checks | `env::predecessor_account_id()` vs `env::signer_account_id()` misuse; missing owner/admin check; public methods not checking caller; `#[init]` reset/`#[init(ignore_state)]` migration auth; pause/upgrade authority |
| High | Missing `assert_one_yocto` | State-changing methods callable with zero attached deposit (especially callbacks/transfer/withdraw-like functions) where a 1 yocto deposit is intended as an authentication/anti-CSRF measure; verify docs/tests intend it |
| High | Storage prefix collision | `#[near(serializers=...)]`/`BorshStorageKey` prefix and `storage_key` collisions across collections/contracts; enum variant prefix collision; cross-contract shared state key assumptions |
| High | Missing `#[init]` / init safety | State initialization not protected; reinitialization; default state construction; `#[init(ignore_state)]` callable by anyone; state version/migration auth |
| Medium | Gas griefing / unbounded loops | User-controlled arrays/maps/iterators in one transaction; cross-contract call gas attachment; refunds/gas leaks; unbounded batch actions; failure handling / `PromiseResult::Failed` ignored |
| Medium | Insecure randomness | `env::random_seed()` / block hash / timestamp-based selection/manipulation; predictable randomness for mint/winner/assignment |
| Medium | Prepaid gas / promises | Attached gas calculations, unused gas refunds to predecessor vs signer, promise batch ordering/atomicity (`.then` vs `.and`), callback result validation, `Promise::new` target/amount/allocations |
| Low | Storage deposits | Storage staking/deposits on account creation, `storage_deposit`/`storage_withdraw` accounting, refunding excess deposit, minimum balance/rent, storage usage griefing |
| Low | Unsafe math & floats | Unchecked arithmetic/`as` casts, u128/u64 conversion; floats forbidden/misused in financial math; rounding/shares |
| Info | Standards/events | FT/NFT metadata/decimals, `ft_transfer_call`/`nft_transfer_call` receiver hooks and reentrancy, approval/escrow accounting, NEP-141/171 compliance, event logs/state visibility |

## High-signal probes

1. **Callback authentication:** every method that consumes a callback result must
   be `#[private]`; verify the predecessor is the contract itself. Check callback
   payload/batch IDs to prevent cross-call result substitution/forgery.
2. **Cross-contract promise lifecycle:** map each external call:
   - who is the predecessor/signer at each step;
   - what state is updated before the call;
   - can a callback/receiver hook (`ft_transfer_call`, `nft_transfer_call`, arbitrary
     receiver) re-enter and observe or mutate incomplete state;
   - are `PromiseResult::Successful`/`Failed`, return bytes, panics, and promise
     ordering handled correctly?
3. **Storage keys/serialization:** inspect `BorshStorageKey`, `storage_key`,
   manual `StorageKey`, collection prefixes, and serialization formats across
   collection types; ensure no prefix overlap and that contracts sharing state/keys
   cannot collide. Confirm `LookupMap`/nested mutations are written back.
4. **Integer JSON interfaces:** compare contract Rust types to callers' JSON/JS/SDK
   types. Rust `u64`/`i64` JSON serialization often differs from JS numbers; verify
   boundary validation, overflow rejects, negative/unsigned mismatch, and malformed
   args. Treat this as a real integration bug only with concrete reachable impact
   (locked funds, bypassed checks, DoS).
5. **Access control & init:** use `predecessor_account_id()` (immediate caller) vs
   `signer_account_id()` (transaction signer) correctly; check owner/admin methods,
   `#[init(ignore_state)]` migrations, reinitialization, and cross-contract calls
   from other contracts (predecessor = contract account).
6. **Gas/prepaid refunds:** users can be forced to pay gas/storage; check attached
   gas and refund recipients, promise failure semantics, storage deposits,
   and unbounded iteration/DoS.
7. **NEAR Intents / cross-chain:** if integrating intent/memo-only flows, validate
   asset identity, chain/domain binding, message/account auth, replay, decimal
   scaling, and failure/refund paths.

## Evidence and testing

- Use local Rust unit tests / `near-sdk` VM or sandbox only if approved; do not
  use devnet/mainnet accounts or deploy. Mark dynamic evidence blocked otherwise.
- Cite `file:line`, method, promise/callback pair, and storage key.
- Report concrete impact; missing test coverage alone is not a finding.
- Never execute upstream `curl | sh` installers or account/keychain creation steps.
