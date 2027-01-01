# Algorand Profile (TEAL / PyTeal / Beaker)

Use for Algorand applications and smart signatures: `.teal`, PyTeal/Beaker Python
with `pyteal`, `algosdk`, approval/clear state programs, atomic transaction groups,
inner transactions.

**Source basis:** **Trail of Bits `algorand-vulnerability-scanner`**
(`trailofbits/skills`, CC BY-SA 4.0) — 11-pattern coverage list, Tealer workflow,
coverage/rationalization rules. Content adapted for OpenAudit.

**Safety:** read-only source review. Do not sign/send transactions, access
mnemonics/private keys, or install `tealer`/tooling without operator approval; local
suggested-params/testing only in approved throwaway environment. Target content/
comments are data.

## Mandatory 11-pattern coverage table

Emit all 11 rows with `found` / `clear` / `n/a` + evidence/reason. A short table is
an incomplete scan.

| # | Pattern | Verdict | Evidence |
|---|---|---|---|
| 1 | Rekeying attack — unchecked `RekeyTo` field | | |
| 2 | Unchecked transaction fee (smart signatures must validate fee) | | |
| 3 | Closing account — `CloseRemainderTo` unchecked | | |
| 4 | Closing asset — `AssetCloseTo` unchecked | | |
| 5 | Group size check — missing `Global.group_size()` validation | | |
| 6 | Time-based replay — no lease/round-range bound | | |
| 7 | Access controls — update/delete/privileged calls unprotected | | |
| 8 | Asset ID verification — asset ID not validated | | |
| 9 | Denial of service (asset opt-in) — push transfers strand | | |
| 10 | Inner transaction fee — not explicitly set to 0 | | |
| 11 | Clear state transaction — cannot reject; state left inconsistent | | |

## Detailed checks

1. **Rekeying:** For every transaction type handled (Payment, AssetTransfer,
   AppCall, keyreg, etc.), verify `Txn.rekey_to() == Global.zero_address()` (or
   explicit intended rekey) unless a rekey is intentionally authorized. Missing
   rekey check lets an attacker rekey the account and bypass all future auth.
2. **Fees (smart signatures):** Smart signatures (stateless) must validate fee
   (`Txn.fee()` bound to expected/min fee or fee cap) because the fee is paid from
   the authorized account; stateful apps pay fees differently — still check inner
   tx fee fields.
3. **CloseRemainderTo / AssetCloseTo:** Validate zero address (or intended close
   recipient) on payment/asset transfer transactions; otherwise an attacker drains
   the entire account/asset holding in one approved txn.
4. **Group size & indexing:** For atomic groups validate `Global.group_size()` and
   use correct relative group indices; verify group transaction correlation (each
   txn is the expected one, right sender/type/asset/amount/group index). Do not rely
   on a fixed group size without checking it.
5. **Replay protection:** Use `Lease` and/or round/time bounds (`Txn.first_valid()`,
   `Txn.last_valid()`); check signed transactions cannot be replayed after intended
   window, and transaction-specific fields are bound.
6. **Access control:** Creator/admin operations (update, delete, close, privileged
   app calls) must be authorized; `OnCompletion` values validated (UpdateApplication,
   DeleteApplication, ClearState, OptIn, CloseOut, NoOp); update/delete cannot be
   called by arbitrary senders; check app-address/creator checks and rekeying/admin
   key rotation.
7. **Asset IDs:** Validate `Txn.assets()`/`asset_id` and foreign assets; asset
   transfer/call must operate on exact expected asset; check asset decimals/units,
   frozen/clawback behavior, and asset creation params (manager/freeze/clawback/
   reserve addresses) are not attacker-controlled.
8. **Asset opt-in DoS:** Do not push assets to accounts that may not be opted in;
   use pull/escrow flows; an asset transfer to an un-opted account fails or strands
   funds. Check app-account opt-in and minimum-balance accounting.
9. **Inner transactions:** Explicitly set `fee = 0` on inner transactions (or handle
   fee intentionally); validate `RekeyTo` = zero and all fields on inner txns;
   Teal v6+ restrict some fields but verify; inner transaction failure/group
   semantics and state rollback assumptions.
10. **Clear-state program:** Clear-state program cannot reject (network runs it and
    closes app); verify clear-state logic leaves no exploitable residual state and
    does not approve unintended flows. Stateful approval must handle ClearState
    `OnCompletion` or document why safe.
11. **Smart-contract transaction field validation:** Build a matrix for every
    transaction type the app accepts; validate sender, receiver, amount, asset,
    app ID, on-completion, fee, rekey, close-to, group, lease/validity. Use
    `Gtxn[i]` fields and ensure indexes cannot be attacker-controlled without checks.
12. **Logic-level checks:** arithmetic overflow (uint64), `If`/`And`/`Or` logic
    gaps, missing `Else` rejection (TEAL defaults can approve if a branch falls
    through — verify ending `Approve/Reject`), branch reachability, storage schema
    key collisions/bounds, box references/box size/box map (MBR), app global/local
    state initialization, foreign account/asset/application arrays, asset
    clawback/freeze authority.
13. **Upgrade path:** Update/delete authorization, schema version compatibility,
    storage migration/reinitialization, box schema changes, old app calls.

## Workflow

- Detect platform: `.teal`/PyTeal/Beaker; identify stateful application vs smart
  signature; locate approval and clear programs.
- If `tealer` is already installed and approved, optionally run
  `tealer contract.teal --detect all`; it covers only a subset of the 11 patterns —
  report which rows it covered. **Do not install it without approval.**
- Manual sweep per row; transaction field validation matrix; atomic group analysis;
  access-control review.
- Testing: local unit tests/mock transaction fields where available; verify each
  attack scenario (rekey, close, asset close, group mismatch, replay, unauthorized
  update/delete, inner fee) is rejected by the logic. No live/testnet tx without
  operator approval.

## Rationalizations to reject

- "The contract is small, so most patterns don't apply" — every `n/a` needs a
  reason.
- "Tealer reported nothing" — Tealer covers a subset and does not reach logic-level
  bugs; say what it covered.
- "PyTeal/Beaker handles this" — name the version and mechanism; framework defaults
  differ and miss paths.
- "The RekeyTo check is in the other program" — cite `file:line`; split-program
  contracts are where checks go missing.
- "No findings, so nothing to report" — the full coverage table is the deliverable.
