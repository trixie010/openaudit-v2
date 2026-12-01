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


if __name__ == "__main__":
    unittest.main()
