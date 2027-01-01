# Cosmos SDK / IBC / CosmWasm Profile

Use for Cosmos SDK modules (`x/*` Go packages, `go.mod` with `cosmos-sdk`), IBC
integrations, Cosmos EVM modules, and CosmWasm contracts (Rust with `cosmwasm_std`).

**Source basis:**
- **Trail of Bits `cosmos-vulnerability-scanner`** (`trailofbits/skills`,
  CC BY-SA 4.0) — consensus-first workflow, 25 core/state/advanced + 16 IBC + 10
  Cosmos-EVM + 3 CosmWasm pattern families, coverage/rationalization rules.
- **0x-shashi/web3-audit-skills `cosmos-scanner`** (MIT) — pattern table.
- **unboundcompute/security-agent-skills** (MIT) — authorization/source-sink gates.
- **The-Membrane/membrane-core** (`deps/membrane-core`) — CosmWasm reference (not
  a replacement for chain review).

**Safety:** read-only/source review; no node RPC state-changing calls, no chain
transactions, no key/mnemonic access, no installs (`CodeQL`, linters) without
approval. Tests/compilation only in a throwaway workspace with approved toolchain.

## First principles (from the Trail of Bits scanner)

1. **Consensus path is king.** A bug matters for chain halt/fund loss only if
   reachable from consensus-critical execution: `BeginBlock`, `EndBlock`,
   `FinalizeBlock`, `PrepareProposal`/`ProcessProposal` (if in scope), `msg_server`
   handlers, `AnteHandler`, keepers called from them. CLI/query/test code is not a
   finding unless reachable from consensus.
2. **State divergence = chain halt.** Any non-determinism producing different state
   roots across validators is highest severity (affects all validators at once).
3. **Check versions.** Cosmos SDK has breaking changes: v0.47 removed `GetSigners`,
   v0.50 added ABCI 2.0, v0.53 deprecated `ValidateBasic`. Read `go.mod` before
   applying a pattern.
4. **Avoid false positives:** a map iteration in CLI code is not a consensus bug; a
   panic in a query handler does not halt the chain; verify execution context.
5. **Cross-module interactions hide the worst bugs:** IBC reentrancy, EVM/Cosmos
   state desync, authz escalation, bank/module-account accounting.

## Coverage table (emit every applicable group; found/clear/n/a + evidence)

Counts below are the pattern families covered by the reference scanner. For each
row, state concrete evidence or `n/a` reason; do not omit groups.

| Group | Pattern count | Core checks |
|---|---:|---|
| Core consensus | 8 applicable (§1-9, legacy excluded) | non-determinism (map iteration/ordering, floats, time/`time.Now`, randomness, goroutines/shared caches); ABCI lifecycle/panic/InitGenesis; signer extraction/mismatch (`GetSigners` changes, fee payer, authz); input validation (`ValidateBasic` deprecation, nil/empty/denom/address/coin); msg_server state/error handling; AnteHandler bypass (fees/sequence/mempool); legacy/deprecated modules |
| State/module bookkeeping | 13 (§11-23) | module/bank accounting and supply invariants; coin send/escrow/mint/burn; pagination/unbounded iteration; event emission/order/leak; tx replay; governance/params; arithmetic overflow/rounding; encoding/decoding; storage prefix/key collisions; consensus validation; circuit breaker bypass; crypto verification; deprecated module migrations |
| Advanced | 4 (§24-27) | storage-key correctness, consensus validation/upgrade ordering, circuit breaker correctness, cryptographic verification |
| IBC (if IBC enabled) | 16 | client/consensus-state validation; connection/channel handshake state; packet sender/port/channel authorization; timeouts and ordered/unordered channel semantics; acknowledgement success/failure paths; packet data validation (denom path, receiver, amount); client update/misbehaviour; proof/commitment verification; IBC token mint/burn/escrow conservation and inflation; callbacks/reentrancy; channel upgrade; cross-chain accounting |
| Cosmos EVM (if EVM module/precompiles) | 10 | EVM↔Cosmos state desync; precompile state rollback/auth; address mapping; bank vs EVM balances; gas/fee/ante handling; nonce; CREATE/CREATE2/delegatecall; event/log consistency; block context |
| CosmWasm (if `cosmwasm_std`) | 3 (+ general Rust) | `info.sender`/funds authorization; `reply`/submessage order/failure handling; migrate/instantiate auth and versioning; state migrations; query vs execute trust; iterator invalidation; Uint128 overflow; contract balance assumptions; admin/sudo updates |

Then list concrete `found` candidates with `file:line`, consensus reachability path,
and program-impact.

## High-signal probes

### Consensus and module code
- **Non-determinism:** iterate Go maps whose order affects state writes/events/
  errors; use `time.Now`, unseeded/predictable randomness, floats in consensus math,
  goroutines/shared mutable state, pointer-address ordering, platform-dependent
  encoding. Check `BeginBlock`/`EndBlock`/`FinalizeBlock` and keepers invoked there.
- **Signer/authorization:** `msg.GetSigners()` vs `msg.GetSigner()` after v0.47; use
  of `authz` grants (expiry, msg type, nested grants), fee payer vs signer, `ante`
  decorators ordering, signature verification, account abstraction/custom
  authenticators, `x/group`/multisig policy execution.
- **Validation:** `ValidateBasic` removed/deprecated in v0.53 — msg_server/keeper must
  still validate addresses, amounts, denoms, pool IDs, ranges, nil pointers, and
  duplicate/empty fields. Check nil interface/pointer panics in consensus paths.
- **Bank/accounting:** module account permissions, mint/burn authority, `SendCoins`
  vs direct `SetBalance`, supply invariant, escrow/vault balances, fee collection,
  negative/zero coins, rounding/dust, coin denom validation, blocked addresses.
- **Iteration/pagination:** unbounded loops over all accounts/validators/records in
  msg_server/EndBlock (DoS/gas); iterator mutation while iterating; pagination
  key/limit validation; `IterateAll*` in consensus path.
- **Panics/DoS:** `Must*`/`panic`/nil deref/index/slice/division by zero reachable
  from msg_server/ABCI; `EndBlock` expensive work; unbounded events/logs; gas
  metering bypass.
- **Upgrades/migrations:** store version/key migrations, consensus version bump,
  re-running migration, partial failure, old/new module state consistency.
- **Governance/authz/circuit breaker:** governance proposals can be malicious; check
  param changes, module authority, authz grant escalation, circuit breaker bypass
  paths.
- **Crypto:** custom verification, signature malleability, hash truncation,
  domain separation, key derivation, random beacon, threshold/MultiSig validation.

### IBC
- Validate packet `source_port`/`source_channel`/`destination_*` against expected
  channels; authenticate sender; bound packet data size and receiver/denom/amount;
  check timeout height/timestamp/revision; order semantics for ordered channels;
  ack error vs success and state rollback; async ack/callback reentrancy;
  client/consensus-state validation and misbehaviour; connection/channel handshake
  state machine; ICS-20 denom trace path validation and escrow/mint conservation;
  ICS-27 interchain accounts auth/sponsor; channel upgrade negotiation. Check for
  IBC token inflation (minted without matching escrow/burn) and double-spend across
  failure paths. Any chain can open a channel — never trust the counterparty.
- If ICA/CCV/Hooks/light-client code is present, include its module-specific
  authorization and packet validation.

### Cosmos EVM
- **State desync:** precompile state changes and rollback semantics (reverts must
  roll back both EVM and Cosmos state); bank keeper vs EVM balance view; authz/
  module account operations; `AnteHandler` and EVM tx handling; fee/gas conversion;
  nonce handling; address mapping (Bech32 vs hex); CREATE/CREATE2 collisions;
  delegatecall/precompile auth; events/logs; block context (`block.number`,
  timestamps); `x/evm` params and chain config.
- Treat EVM contract audits with the normal EVM profiles plus this cross-module
  bridge.

### CosmWasm
- **Authorization:** `info.sender` vs `env.contract.address`; admin/sudo; instantiate
  once and migrate authorization/version checks; funds sent with execute vs
  `BankMsg::Send`; reply/submessage IDs, ordering, failure handling, atomicity;
  `wasm_execute` target/selector/empty contract addresses; callback trust.
- **State:** `Uint128` overflow/checked math, decimals/units, shares/supply; storage
  key collisions/prefixes; `range`/iterator invalidation while mutating; unbounded
  iteration/query DoS; query vs execute state assumptions; `cw-storage-plus`
  migration layouts; contract balance assumptions (donations, fee-on-transfer).
- CosmWasm-only audits still follow the ToB 3-pattern CosmWasm coverage plus
  general Rust/smart-contract checks; do not apply SDK-module consensus rules to a
  pure contract without stating why.

## Rationalizations to reject

- "`ValidateBasic` catches this" — deprecated/facultative since v0.53; check
  msg_server/keeper validation.
- "Behind governance, so safe" — proposals can be malicious.
- "The IBC counterparty is trusted" — any chain can open a channel.
- "Panic can't happen, input is validated" — trace the full call chain.
- "Rounding error is only a few tokens" — compounds across loops/time.
- "The EVM precompile handles rollback" — verify rollback/state sync manually.

## Evidence and reporting

- Coverage table with per-group verdicts and counts; missing groups are gaps.
- For every finding, cite consensus reachability (call chain from ABCI/msg_server/
  Ante/keeper) and state-impact class (fund loss, chain halt, state divergence, DoS).
- Local `go test`/unit tests only, on a copy; no live chain transactions or node
  state changes. Mark dynamic evidence boundary honestly.
