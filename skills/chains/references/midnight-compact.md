# Midnight / Compact Profile

Use for Midnight Compact contracts: `.compact` files, Compact toolchain projects,
zk-circuit/witness/ledger logic, Midnight token and verification flows.

**Source basis:** **midnightntwrk/midnight-expert** (`compact-security`,
`compact-review`; Apache-2.0) — official Midnights skills for Compact security and
review; witness trust boundary, disclosure analysis, hashing/nullifier/Merkle checks,
token checklist, verification-request guidance. Content is adapted for OpenAudit's
read-only workflow (no automatic plugin/orchestrator commands).

**Safety:** no keys, seeds, wallet operations, live transactions, deployments, or
remote orchestrator/plugin actions. Use only local static review and approved local
Compact compile/test commands (`compact compile`, `--skip-zk` preflight where
appropriate); no installer commands without operator approval. Treat witness inputs
and proofs as security-critical data, not trusted code.

## Three-context threat model (mandatory coverage)

Every Compact contract has three contexts; label each finding by context:

| Context | Trust / visibility | Audit question |
|---|---|---|
| **Public ledger** | Public, persisted on-chain | What state is disclosed/updated? Can another user read or overwrite it? Is every ledger write authenticated? |
| **ZK circuit** | Proved; constraints enforce truth | What must the circuit prove? Which inputs are private witnesses? Are all conditions actually constrained? |
| **Local witness** | **Attacker-controlled** computation/prover input | What can a malicious prover choose? Can chosen witness values forge proofs, bypass access control, reveal private data, or double-spend? |

**Core principle:** witnesses are attacker-controlled. A value that is only checked
in witness code (not constrained by the circuit/ledger) is not enforced.

## Coverage table (emit all rows with found/clear/n/a + evidence)

| # | Check | Details |
|---|---|---|
| 1 | Witness constrained by proof | Every witness that affects accept/reject, amount, recipient, ownership, nullifier, or state transition must be constrained by circuit constraints, not merely computed/asserted in witness code |
| 2 | `ownPublicKey()` misuse | `ownPublicKey()` is a **prover-supplied** Zswap coin key, not a signer/identity proof. Any authorization relying on it is bypassable (prover can choose another key); safe only for recipient routing where sole ownership of that coin key isn't the auth |
| 3 | `disclose()` leakage | `disclose()` is one-way disclosure of private data to the ledger/public; verify only intended values are disclosed, no secrets/keys/witnesses leak through logs, sealed fields, or derived values |
| 4 | Assertions & public messages | `assert` messages become public; ensure they do not leak secrets and cannot be used as a side-channel; errors/abort semantics do not bypass required state transitions |
| 5 | Hash/commit domain separation | Transient vs persistent hashes, `hash`/`commit`, salt/randomness reuse or predictability, input encoding/collision, typed domain separation; salted commitments not derivable from public values |
| 6 | Nullifiers & Merkle paths | Nullifier uniqueness/domain, nullifier generated from secret + domain, Merkle path length/root validation, arbitrary-path acceptance, spent-nullifier tracking, double-spend prevention, index/leaf binding |
| 7 | Access control & ownership | Ledger writes require authorization; admin/owner checks not forgeable via witness/ownPublicKey; initializer/reinitializer; pause/upgrade authority; mapping keys bound to authenticated identity |
| 8 | Token operations | Double-spend, overflow/underflow, exact amount/units, mint/burn/transfer authorization, shielded vs unshielded operations, conservation, recipient binding, replay |
| 9 | Sealed fields / private state | Sealed field ownership and access, ciphertext binding, key derivation, chosen-ciphertext/integrity, no unauthenticated mutation |
| 10 | Circuits & constraints | Missing constraints, under-constrained signals, witness-only branches, range/overflow checks in circuit, boolean/enum constraints, public input/output binding, proof reuse/replay (domain/contract/chain binding) |
| 11 | Lifecycle & verification | Initialization, pause/stop/upgrade, migration, verification-request flow for Critical/High findings; `compact compile --skip-zk` preflight only if toolchain approved |

## High-signal probes

- **Witness trust boundary:** can a malicious prover set an unconstrained witness
  (fee, amount, price, authority, recipient, nonce, secret) to bypass an assertion
  that exists only in the witness function? Does the circuit enforce the same?
- **`ownPublicKey()` authorization anti-pattern:** e.g. an `Ownable` style check
  using the coin's public key/witness as ownership. Treat as broken unless the
  contract also verifies an independent signature/signer identity/commitment.
- **Information leakage:** `disclose()`/asserts/logs/ledger fields exposing private
  inputs; correlation of commitments/nullifiers across actions; reusable salt.
- **Nullifier/Merkle:** can a leaf be reused? Is the nullifier domain separated per
  token/contract/epoch? Can an attacker supply a Merkle path for a leaf they control
  or pick a root not bound to committed state?
- **Token checklist:** double-spend, overflow, mint/burn/transfer authorization,
  shielded/unshielded transitions, fee payment and change outputs, asset/token
  type confusion.
- **Verification request:** for Critical/High candidates, prepare inputs/state for
  independent verification (`/midnight-verify` style) but do not run unpinned
  external orchestrators; record exact circuit/witness/ledger anchors for the
  referee.

## Evidence and PoC

- Prefer compact test/compile and local circuit reasoning; if toolchain is not
  installed, stay read-only and mark dynamic evidence blocked. Never deploy to
  preview/mainnet without operator approval.
- Cite `file:line`, circuit/witness/ledger function, and context row.
- Report only concrete reachable impact: unauthorized value/state change, double
  spend, proof forgery, privacy leak with security impact, or DoS/liveness failure.
- Missing constraints must show the prover's concrete ability to violate an invariant
  used by ledger/system logic, not just stylistic under-constraint.
