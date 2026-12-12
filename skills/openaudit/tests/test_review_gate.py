import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
GATE = ROOT / "skills" / "openaudit" / "templates" / "review_gate.py"

spec = importlib.util.spec_from_file_location("review_gate", GATE)
review_gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(review_gate)


def candidate(**overrides):
    base = {
        "title": "",
        "summary": "",
        "trigger": "",
        "input_example": "",
        "vuln_type": "",
        "file": "src/Foo.sol",
        "sev": "Medium",
    }
    base.update(overrides)
    return base


class QualityGateTests(unittest.TestCase):
    def test_decoding_bug_is_not_generic_hygiene(self):
        c = candidate(
            summary=(
                "decodeWellData's second zero-check tests decimal0 again instead of decimal1, "
                "so decimal1=0 is not defaulted; getScaledReserves then corrupts invariant D, "
                "LP supply and all pricing for that Well."
            ),
            vuln_type="decimal-scaling-wrong-zero-default",
        )
        self.assertEqual(review_gate.check_quality(c), [])

    def test_symptom_only_zero_return_is_held(self):
        c = candidate(
            summary=(
                "calcReserveAtRatioSwap has no return or revert after its loop; on "
                "non-convergence it returns 0, corrupting capped reserves and pump output."
            ),
            vuln_type="unchecked-nonconvergence-silent-zero-return",
        )
        reasons = review_gate.check_quality(c, poc_backed=True)
        self.assertTrue(any("symptom-only" in r for r in reasons), reasons)

    def test_symptom_with_value_loss_passes(self):
        c = candidate(
            summary=(
                "The loop has no return or revert and returns zero, letting an attacker "
                "drain funds from the victim well."
            ),
        )
        self.assertEqual(review_gate.check_quality(c, poc_backed=True), [])

    def test_holder_burn_griefing_is_not_admin_config(self):
        c = candidate(
            summary=(
                "A current owner can burn a token acquired from another address; burn calls "
                "Airdrop.subUserAmount(initialOwners[tokenId], ...), so the original minter "
                "loses their airdrop allocation."
            ),
            vuln_type="griefing-airdrop-allocation",
        )
        self.assertEqual(review_gate.check_quality(c), [])

    def test_only_owner_admin_action_stays_held(self):
        c = candidate(
            summary="Only the owner can pause deposits until the fix is deployed.",
            vuln_type="privileged-pause",
        )
        reasons = review_gate.check_quality(c)
        self.assertTrue(any("admin-config" in r for r in reasons), reasons)

    def test_missing_pause_capability_is_not_admin_config(self):
        c = candidate(
            summary=(
                "None of the six contracts exposes pause()/unpause(); the admin cannot "
                "pause live mint/trade/nuke flows, so there is no emergency stop."
            ),
            vuln_type="pause-inaccessible",
        )
        self.assertEqual(review_gate.check_quality(c), [])

    def test_fee_on_transfer_stays_held(self):
        c = candidate(
            summary="Fee-on-transfer token breaks SafeERC20 accounting in the vault.",
            vuln_type="fee-on-transfer",
        )
        reasons = review_gate.check_quality(c, poc_backed=True)
        self.assertTrue(any("generic-hygiene" in r for r in reasons), reasons)

    def test_confirmed_poc_with_drain_overrides_generic_hold(self):
        c = candidate(
            summary="Fee-on-transfer token is accepted, then an attacker drains the vault.",
            vuln_type="fee-on-transfer",
        )
        self.assertEqual(review_gate.check_quality(c, poc_backed=True), [])

    def test_poc_backed_requires_poc_status(self):
        self.assertFalse(review_gate.is_poc_backed("confirmed-differential", "none"))
        self.assertTrue(review_gate.is_poc_backed("confirmed", "written"))


class HarmGateTests(unittest.TestCase):
    def test_missing_harm_is_flagged(self):
        self.assertTrue(review_gate.check_harm(candidate()))

    def test_mechanism_only_harm_is_flagged(self):
        c = candidate(harm="The state is corrupted and the guard is missing.")
        reasons = review_gate.check_harm(c)
        self.assertTrue(any("mechanism-only" in r for r in reasons), reasons)

    def test_who_loses_what_harm_passes(self):
        c = candidate(
            harm="LPs lose their deposited funds when the attacker drains the vault."
        )
        self.assertEqual(review_gate.check_harm(c), [])

    def test_role_specific_victims_pass_harm_check(self):
        cases = [
            "Token owner loses the NFT and its full nuke claim; the operator receives the ETH.",
            "Users cannot batch-mint at all; the function is permanently impaired.",
            "All holders: an extra child NFT is minted, inflating supply and diluting claims.",
            "The boundary minter overpays 0.245 ETH for a new-generation token.",
            "Nukers are underpaid because age truncation drops up to a day of accrual.",
            "Users cannot pause an active exploit; the protocol has no emergency stop.",
        ]
        for harm in cases:
            self.assertEqual(review_gate.check_harm(candidate(harm=harm)), [], harm)

    def test_evidence_requires_harm_only_for_confirmed_poc(self):
        base = candidate(
            line="42", trigger="deposit -> withdraw -> drain", input_example="1e18",
            status="confirmed-differential", verdict="CONFIRMED",
            row={"poc_status": "passing"},
        )
        missing = review_gate.check_evidence(base)
        self.assertTrue(any("harm statement" in m for m in missing), missing)

        base["harm"] = "LPs lose their deposited funds when the attacker drains the vault."
        self.assertFalse(any("harm" in m for m in review_gate.check_evidence(base)))

        unconfirmed = candidate(
            line="42", trigger="deposit -> withdraw", input_example="1e18",
            status="suspected", verdict="LEAD", row={"poc_status": "none"},
        )
        self.assertFalse(any("harm" in m for m in review_gate.check_evidence(unconfirmed)))


class MechanismMatchTests(unittest.TestCase):
    def test_same_mechanism_anchor_matches(self):
        c = candidate(
            summary="upgradeTo lets anyone replace the implementation",
            file="src/WellUpgradeable.sol",
            vuln_type="unrestricted-upgrade",
        )
        known = "WellUpgradeable.upgradeTo has no owner check; anyone can replace the implementation."
        self.assertTrue(review_gate.mechanism_match(c, known))

    def test_topic_only_does_not_match(self):
        c = candidate(
            summary="upgradeTo lets anyone replace the implementation",
            file="src/WellUpgradeable.sol",
            vuln_type="unrestricted-upgrade",
        )
        known = "withdraw accounting mismatch in the vault share price."
        self.assertFalse(review_gate.mechanism_match(c, known))


class DosExceptionTests(unittest.TestCase):
    def test_persistent_core_lifecycle_dos_is_not_held(self):
        c = candidate(
            summary=(
                "An unprivileged attacker can permanently brick withdrawals because the "
                "loop has no revert and returns zero when it fails."
            ),
            vuln_type="symptom-only-zero-return",
        )
        self.assertEqual(review_gate.check_quality(c), [])
        self.assertTrue(review_gate.is_dos_exception(c))

    def test_admin_only_dos_is_not_the_exception(self):
        c = candidate(
            summary="Only the admin can pause withdrawals, permanently locking user funds.",
            vuln_type="admin-pause",
        )
        self.assertFalse(review_gate.is_dos_exception(c))


class ImpactOnlyCriticalTests(unittest.TestCase):
    def test_only_critical_program_rejects_high(self):
        ruleset = "Accepted severities: Critical only."
        ok, reasons = review_gate.check_impact(candidate(sev="High"), ruleset)
        self.assertFalse(ok)
        self.assertTrue(any("only Critical" in r for r in reasons), reasons)

    def test_only_critical_program_accepts_critical(self):
        ruleset = "Accepted severities: Critical only."
        ok, reasons = review_gate.check_impact(candidate(sev="Critical"), ruleset)
        self.assertTrue(ok, reasons)

    def test_mixed_severity_language_is_not_only_critical(self):
        ruleset = "Only Critical and High findings are accepted."
        ok, reasons = review_gate.check_impact(candidate(sev="High"), ruleset)
        self.assertTrue(ok, reasons)


if __name__ == "__main__":
    unittest.main()
