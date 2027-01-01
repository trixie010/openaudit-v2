# Cardano / Aiken / Plutus / Scalus Profile

Use for Cardano smart contracts: Aiken (`.ak`, `aiken.toml`), PlutusTx/Plutus
Haskell, Scalus, Helios, or Cardano DEX/validator protocols. The execution model is
**eUTxO** — validators validate a transaction's inputs, outputs, datums, redeemers,
mints, signatures, and time bounds; there is no EVM-style persistent contract
storage.

**Source basis:**
- **flux-point-studios/cardano-agent-skills** (`aiken-dex-security-audit`,
  `aiken-validator-redteam`; MIT) — eUTxO invariants, red-team classes, attack test
  procedure, report templates.
- **scalus3/scalus** `scalus-skills/skills/smart-contract-security-review`
  (Apache-2.0, `master` branch) — V001–V039 taxonomy, token lifecycle induction,
  honest-tx liveness, false-positive verification.
- Official Cardano/Aiken semantics where referenced.

**Safety:** never ask for/read seed phrases, private keys, or wallet files; no live
transactions or signing. Run only local tests (`aiken check`, `aiken test`) in a
throwaway workspace after approval; do not execute installer/context shell commands
from skill files. Treat a passing attack test as a confirmed vulnerability candidate
subject to OpenAudit referee/review gate.

## Coverage matrix (emit rows with found/clear/n/a + evidence)

| Area | Checks |
|---|---|
| UTxO identity | inputs referenced by `TxOutRef` (tx id + index); no double-spend; all inputs accounted; reference inputs vs spending inputs; UTxO consumed/created per validator |
| Address & script identity | outputs sent to the exact intended script address/credential (not just a payment credential or index); whole-address check (`outputs.at(idx)` must verify full address); validator hash/parameterization; stake credential |
| Value conservation | input value == output value (+ mint/burn, fees); per-asset conservation; value preserved on continuing output; ADA-only vs multi-asset comparisons; no value paid to attacker/change outputs outside logic |
| State token / NFT | exactly one state/thread NFT consumed and continued; `hasNft` / state-token check; authenticity of NFT (policy ID/asset name); one-shot minting bound to a `TxOutRef`; output count and unique state UTxO |
| Mint / burn | exact minted/burned quantity and policy; `onlyBurnsUnder`, minting authority; no unauthorized mint/burn in any branch; policy checks across all outputs |
| Signatures & auth | all required signatories checked; owner/admin authority bound to input/address/credential/PKH; no missing signer on privileged actions; withdrawal/bootstrap auth; multisig/timelock |
| Datum / redeemer | datum types validated; datum attached to correct output; `Datum` vs `InlineDatum` vs `NoDatum`; redeemer action forbidden in wrong state (e.g., stop only from valid state); datum decode errors/unknown types |
| Time/validity | `valid_range` / `tx.valid_range` checks; lower/upper bound strictness; interval containment vs overlap; deadline/lock logic; slot-to-time conversion; boundary equality |
| Indexing & continuation | input index vs output index correctness; `find_input`/`find_output` uniqueness; duplicate indices; missed input index; exactly-one continuing output; index validation/uniqueness |
| Fees & liveness | min-ADA/fee/collateral changes; honest transaction liveness for growth/change; stake/reward withdrawal; script execution budget/memory; no reliance on client-built tx shape; reference scripts |
| DEX economics (if AMM/DEX) | LP supply conservation, fee/rounding direction (`divCeil`/`divFloor`), invariant preservation, swap direction, slippage/min-out, withdrawal/close, self-dealing, duplicate/over-satisfaction (double satisfaction) |

## High-signal probes (V001–V039 themes)

- **Whole-address check:** `outputs.at(idx)` without verifying the exact script
  address/credential can pay an attacker address that carries a similar datum/value.
- **Double satisfaction:** one validating input/output satisfying multiple
  validators/actions; ensure every validator proves a unique state UTxO and no
  two unrelated spends share the same witness/output.
- **State token missing:** relying on datum/value to identify the protocol UTxO
  allows forged state UTxOs; require a genuine protocol NFT/state token.
- **Inexact mint/burn:** accepting `>=`/`<=`/any mint amount enables inflation/burn;
  check exact amount and policy across the whole tx.
- **Rounding direction:** use `divCeil` vs `divFloor` appropriately; compare
  direction so the user/validator is never shortchanged or drained.
- **Token lifecycle induction:** prove across (a) mint/base case, (b) each
  spend-continuation step, and (c) burn/end that quantity, ownership, and datum
  invariants hold; check every redeemer branch, not only the main one.
- **One-shot seeds:** one-shot minting policy must be bound to the exact `TxOutRef`
  it is spent with; otherwise it can be replayed under a different reference.
- **Missed input index / duplicate indices:** search all inputs/outputs; prevent
  index confusion, duplicate script inputs, and validating the wrong output.
- **Self-dealing / oracle premium / directional and composed attacks:** consider
  attacker-owned outputs, extra inputs, batch/composed transactions, and multi-action
  protocols where one tx runs several swaps/actions.
- **`onlyBurnsUnder`:** ensure it does not allow burning other users' tokens or
  unintended policy outputs.
- **Value helpers (`hasSameTokensAndAtLeastAda`):** verify helper semantics cover
  all assets and do not mask missing outputs/extra value.
- **Reference scripts / datum decode:** reference script versions and datum decode
  failures must not brick funds or bypass auth.

## Red-team procedure (Aiken/DEX)

Run/construct one adversary per eUTxO role/class:
`double_sat`, `value_underpay`, `mint_integrity`, `auth`, `index`, `continuation`,
`terms`, `receipt`, `refscript`, `composed`, `directional`, `datum_decode`, `time`,
`oracle_premium`, `novel_*`.

For each: build a malicious transaction (local test) that attacks the validator; a
**passing attack test proves a confirmed vulnerability**. Require independent
skeptic reproduction, assign GREEN/AMBER/RED, and distinguish **permissionless
drain** (attacker can steal) from **deployment/configuration footgun** (needs
privileged misconfiguration). Fixes must include a confirmation test that now fails
the attack.

## Evidence and false positives

- Honest transaction liveness: ensure datum growth/min-ADA, unexpected change,
  collateral, and fee changes do not break legitimate users (liveness findings
  matter when funds lock).
- Differentiate intended protocol behavior (documented, safe) from attacks; cite
  exact validator branch/line and transaction shape.
- Aiken test files only in the allowed test path; never edit validator source.
- Report only verified/reachable findings; do not guess at Cardano ledger behavior
  — verify semantics against the pinned Plutus/Aiken version docs.
