# Stellar / Soroban Profile

Use for Soroban smart contracts: Rust with `soroban_sdk`, `Cargo.toml`/`*.rs`
targeting Stellar, `stellar contract` tooling, Stellar asset/trustline integrations,
cross-chain Stellar contracts.

**Source basis:** **stellar/stellar-dev-skill** `skills/stellar-smart-contracts`
(especially `security.md`) and `skills/stellar-cross-chain` (Apache-2.0); official
Stellar docs. Protocol versions and APIs move — verify against the pinned Stellar
protocol/CLI/SDK version and live docs rather than trusting dates.

**Safety:** read-only; no signing keys/seed phrases, no mainnet transactions or
publishing; local `cargo test` with Soroban testutils / local sandbox only. Do not
run `curl | sh` installers from setup guides. Never treat TTL/rent or offchain checks
as security unless enforced onchain.

## Coverage table (emit all rows with found/clear/n/a + evidence)

| Area | Checks |
|---|---|
| Auth | every sensitive function calls `require_auth`/`require_auth_for_args` on the right address; **missing outer `require_auth`** enabling auth replay via pre-signed auth trees; sub-invocations/auth trees; `require_auth_for_args` argument binding; auth on admin/upgrade/initialize/mint/burn/transfer/withdraw; no auth on read-only? |
| Initialization | `__constructor` vs separate `initialize`: reinitialization, front-running initialization, missing initializer call, initialized flag/state, upgrade migration |
| Arbitrary calls | untrusted contract addresses in `invoke_contract`/token calls; allowlists/code checks; token interface confusion; return-value validation; reentrancy across contract calls; sub-invocation depth/state |
| Arithmetic | checked `i128`/`u128`/`u64` math, signed `i128` edge cases, overflow/underflow, casts/truncation, decimals/stroops, rounding direction, fee/slippage bounds, share/asset conservation |
| Storage & keys | `#[contracttype]` storage key collisions (enum/struct/data keys), instance vs persistent vs temporary storage semantics, storage key authorization/domain separation, stale/archived data |
| TTL / archival | persistent/temporary TTL extension, archived-entry behavior, TTL must **not** be relied on for security (expiry can be extended by anyone or lead to data loss/locked funds); check restoration paths |
| External calls | untrusted return values (missing `Result` checks, malformed bytes), selective reverts, reentrancy/state consistency, cross-contract auth forwarding, token behavior (fee-on-transfer, non-standard assets, trustline/issuer/asset code validation) |
| Resource/fees | resource exhaustion/fee griefing, unbounded loops/collections, large `Vec`/`Map` writes, attacker-funded TTL/rent attacks, transaction size/footprint |
| Custom accounts | `__check_auth` payload/context/policy validation, CAP-71 delegates, signature schemes, replay/nonce/domain separation, malicious auth entries, admin recovery |
| Errors/encoding | malformed/short byte slices causing traps vs typed errors, `Bytes`/`String`/`Symbol` validation, panic paths, `unwrap`/`expect`/indexing, event/offchain assumptions |

## High-signal probes

1. **Auth replay via pre-signed auth trees.** `require_auth` can be satisfied by
   pre-signed authorization entries created for another call path. Check that the
   **outer** function still enforces the intended authorization and argument binding;
   do not assume an inner `require_auth` is enough when a caller can pre-sign a tree
   that reaches it through a different entry point.
2. **Initialization vs constructor.** `__constructor` runs atomically at deploy; a
   public `initialize` can be called later or re-called if not guarded. Check
   initialized state, upgrade migration resets, and initializer auth.
3. **Arbitrary contract calls.** Any `invoke_contract` target from user/storage input
   needs allowlist/type checks; validate return values and handle failures. Check
   token calls (Stellar Asset Contract vs custom token) for issuer/asset/trustline
   validation and non-standard return behavior.
4. **Storage key collisions.** `#[contracttype]` keys of different logical domains
   must not serialize to the same ledger key; check enum variant/data-key hashing,
   storage vs instance storage collisions, and unlock/migration logic.
5. **TTL is not security.** Anyone can extend/restore entries, entries can archive,
   and rent/fees affect liveness. Do not accept TTL state as an auth or invariant
   guarantee; ensure archival doesn't strand funds or corrupt accounting.
6. **Signed math & units.** Stellar amounts are integer stroops; cross-chain USDC
   CCTP V2 uses 7 decimals on Stellar vs 6 on other chains — verify scaling and
   rounding. Check negative `i128` handling, fee/slippage checks (check-then-act).
7. **Custom account auth (`__check_auth`).** Verify payload/context binding to
   signer/contract/network, policy checks, replay protection, delegate (`CAP-71`)
   authority scope, admin recovery, and failure semantics.

## Cross-chain Stellar integations

If target integrates CCTP V2 (Stellar USDC 7 decimals vs 6 elsewhere — source/dest
scaling), Axelar GMP, LayerZero OApp/OFT, trustlines/assets, or NEAR Intents
(memo-only flows): verify message domain/chain binding, replay, mint/burn auth,
decimal conversion, trustline/issuer validation, failure/refund paths, and
testnet-first assumptions. Verify current protocol/SDK versions live.

## Evidence and testing

- Prefer Soroban testutils unit/integration tests in a throwaway workspace; test
  negative auth (missing signer, wrong args, replayed auth entry), reinit, storage
  key collision, overflow boundaries, malformed input, archived/TTL states.
- Optional `stellar contract` CLI / testnet usage requires operator approval; never
  on mainnet. Cite file:line, contract function, auth invocation, and storage key.
- Report concrete reachable impact; no finding for missing tests or documentation
  alone.

## Rationalizations to reject

- "`require_auth` is called inside the token helper, so it's safe" — pre-signed auth
  trees can bypass unless the outer path enforces authorization for the intended args.
- "TTL expiry protects the state" — TTL is not access control.
- "The client validates the asset/issuer" — onchain only.
- "Soroban SDK handles overflow/return checks" — name the exact type/result handling.
- "It works on testnet" — version/asset/decimals/protocol differences; verify live.
