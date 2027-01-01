# Tron / TVM Profile

Use for Tron smart contracts (Solidity compiled for TVM), TRC-10/TRC-20/TRC-721
tokens, Tron system/account permission flows, resource/fee-delegation integrations.

**Source basis:** official TRON developer docs (account activation, resources),
**cryptoskill `skills/chains/tron` and `tron-contract-analysis`** (AGPL-3.0
aggregator; reference facts adapted with attribution per operator direction), and
**tronlink/tronlink-skills** (MIT; developer integration reference only, not an audit
skill).

**Safety:** read-only; no private keys/mnemonics, no transaction signing/broadcast,
no wallet/fee-delegation live calls. TronGrid/MCP tools and browser automation
require explicit approval; use read-only API queries only. Do not run dependency
install scripts from skill repos.

## Chain facts to verify at pinned block

- **Account/address format:** Base58Check addresses begin with `T`, are 34
  characters and **case-sensitive**; hex form begins with `0x41`. Validate base58
  decode/checksum and the 21-byte prefix; do not treat a Tron address as an EVM
  20-byte address without conversion (and vice versa).
- **TVM:** Solidity contracts compile with Tron's TVM compiler; gas is paid in
  **energy** and **bandwidth** resources, not a single EVM gas token. There are
  TVM-specific opcode/precompile/address semantics and token standards (TRC-10
  built-in, TRC-20/TRC-721 contracts). Verify the exact compiler version and TVM
  differences for the target. Do not assume Ethereum gas/refund/opcode semantics.
- **Accounts:** an account must be **activated** to exist on-chain. Standard
  activation: transfer TRX/TRC-10 or `wallet/createaccount`; on mainnet sender pays
  1 TRX creation fee; standard activation cannot use free bandwidth, and if staked/
  delegated bandwidth is insufficient it burns an extra 0.1 TRX. Contract activation:
  a smart contract transferring TRX/TRC-10 to an unactivated address activates it
  automatically without the 1 TRX creation fee (the extra 0.1 TRX does not apply).
- **Resources:** bandwidth (for bytes; free/daily allowance and staked bandwidth) and
  energy (for TVM execution; obtained by staking TRX, delegating, or burning TRX).
  Staking has a ~24h? resource regeneration cycle and unfreezing takes **14 days**;
  verify exact current parameters. TRC-20 USDT transfers commonly need ~65k energy
  (verify live estimate; can vary with recipient state and contract code).
- **Block production:** ~3-second blocks, 27 Super Representatives (DPoS);
  transaction validity uses a reference block/TAPOS window; check replay protection
  and expiry assumptions.
- **Contract risk indicators (TronGrid/explorer):** no verified ABI/source,
  unlimited mint, pause/blacklist/selfdestruct, upgradeable proxy, admin without
  timelock, hidden owner, high `consume_user_resource_percent`, fee-limit patterns,
  unverified external calls.

## Coverage table (emit rows with found/clear/n/a + evidence)

| Area | Checks |
|---|---|
| Address & chain identity | Base58Check/hex address conversion correctness, network/chain binding in signatures/permits, domain separation, no EVM chain-ID confusion, zero/null address handling |
| Account activation | Paths sending TRX/TRC-10/TRC-20 to unactivated addresses: activation fee/extra burn accounting, failure handling, griefing/stuck funds, contract activation vs standard activation differences |
| Bandwidth/energy & fees | Energy/bandwidth estimation and accounting; `consume_user_resource_percent`; fee-limit and fee-delegation provider authorization/abuse; resource delegation (energy/bandwidth) accounting, expiry, revocation, forced delegation; burn vs stake cost and user reimbursement; DoS via energy-heavy loops / out-of-energy state reverts |
| TRC-20/TRC-10/TRC-721 | `transfer`/`transferFrom`/`approve`/`permit` semantics; decimals/units; allowance race/double-spend; fee-on-transfer/rebasing/freezing/blacklist; mint/burn authority and supply caps; paused/blacklisted accounts; TRC-10 vs TRC-20 confusion; event/return-value deviations (missing return bool); `increaseAllowance`/`decreaseAllowance` |
| Access control & permissions | Contract `owner`/witness/active permission model; multi-sig permission updates; `updatePermission`/owner transfer; privileged contract functions; proxy admin/upgrade authority; timelocks; pause/unpause |
| TVM/EVM differences | TVM-specific opcode/precompile/address semantics (e.g., `address`/`ecrecover`/hash/precompile behavior), `tx.origin` usage, `selfdestruct` semantics, CREATE/CREATE2 address derivation, `block.number`/timestamp, gas/energy opcode cost, compiler version bugs, unsupported EVM opcodes, token decimals (TRC-10 uses precision field) |
| Replay & signatures | TAPOS/reference-block validity, signed message/off-chain permit nonce/domain, cross-chain replay, transaction malleability, ecrecover of Tron-prefixed messages vs raw hashes |
| System/contract callbacks | Calls to built-in/system contracts, fee delegation, resource delegation, oracle/price integrations, external call return values and failures |
| Source evidence | Verified ABI/source (TronScan/TronGrid) at pinned block; bytecode/source match; unverified/decompiled boundary; constructor args/owner/permissions |

## High-signal probes

- **Fee delegation abuse:** if a dApp/relayer pays energy/bandwidth for users,
  validate the delegated transaction's contract/method/amount/recipient; otherwise
  attackers drain the payer's resources or execute unexpected calls. Check replay/
  expiry and resource delegation revocation.
- **Account activation accounting:** transferring tokens to an unactivated address
  can silently burn/charge activation fees or fail; check whether protocol accounting
  assumes a successful transfer and who pays the activation cost. Contract-triggered
  activation differs from standard activation.
- **Resource griefing / DoS:** loops over user-controlled storage/arrays consuming
  energy; failed out-of-energy tx reverts but may consume resources; check pull vs
  push and unbounded iterations.
- **Permission model:** Tron accounts have owner/active/witness permissions with
  threshold/weighted keys; audit `updatePermission`/multi-sig flows, default
  permissions, and whether a single key can change contract ownership/upgrade.
- **Token deviations:** TRC-20 tokens are not guaranteed to return bool; use safe
  transfer wrappers; check `transferFrom` allowance decrement, self-transfer,
  zero-amount, blacklist/freeze, unlimited approval and permit replay.
- **Address conversion:** `bytes32`/`address`/base58 conversions in cross-chain
  bridges and signature schemes must bind the `0x41` prefix; verify round-trip and
  invalid-address rejection.

## Evidence and testing

- Use TronGrid/TronScan read-only API queries (if network allowed) to confirm
  verified source, ABI, contract permissions, resource usage, and `estimateEnergy`.
  Never send a transaction or sign.
- Local tests with Tron-specific tooling only after approval (e.g., TronBox/Tron
  dev node — log in `requirements.md`); otherwise static review and mark dynamic
  evidence blocked. Do not present an Ethereum-fork test as TVM-equivalent.
- Cite `file:line`, TVM compiler version, and observed resource/permission facts.
- Report only concrete reachable impact; missing tests/coverage alone is not a finding.
