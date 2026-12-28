import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
LINT = ROOT / "skills" / "openaudit" / "templates" / "dismissal_lint.py"
FIXTURE = ROOT / "skills" / "openaudit" / "tests" / "fixtures" / "traitforge-dismissals.csv"

spec = importlib.util.spec_from_file_location("dismissal_lint", LINT)
dismissal_lint = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dismissal_lint)


def row(**overrides):
    base = {
        "gt_id": "M-01",
        "severity": "Medium",
        "title": "example",
        "claimed_refutation": "the call is guarded by onlyOwner",
        "anchor": "contracts/Foo.sol:42",
        "verdict": "valid",
    }
    base.update(overrides)
    return base


class DismissalLintTests(unittest.TestCase):
    def test_anchored_valid_dismissal_passes(self):
        self.assertEqual(dismissal_lint.validate_row(row()), [])

    def test_valid_dismissal_without_anchor_is_rejected(self):
        errs = dismissal_lint.validate_row(row(anchor=""))
        self.assertTrue(any("anchor" in e for e in errs), errs)

    def test_valid_dismissal_with_non_solidity_anchor_is_rejected(self):
        errs = dismissal_lint.validate_row(row(anchor="README.md:10"))
        self.assertTrue(any("sol:line" in e for e in errs), errs)

    def test_every_forbidden_reason_rejects_a_valid_row(self):
        for phrase in dismissal_lint.FORBIDDEN:
            with self.subTest(phrase=phrase):
                errs = dismissal_lint.validate_row(
                    row(claimed_refutation=f"cleared because {phrase}")
                )
                self.assertTrue(any("forbidden" in e for e in errs), (phrase, errs))

    def test_promote_and_hold_open_may_use_forbidden_reasons(self):
        for verdict in ("promote", "hold-open"):
            with self.subTest(verdict=verdict):
                errs = dismissal_lint.validate_row(
                    row(
                        verdict=verdict,
                        claimed_refutation="no on-chain consumer; deploy script; no AMM",
                        anchor="",
                    )
                )
                self.assertEqual(errs, [])

    def test_unknown_verdict_is_rejected(self):
        errs = dismissal_lint.validate_row(row(verdict="clean"))
        self.assertTrue(any("verdict" in e for e in errs), errs)

    def test_finding_id_alias_is_accepted(self):
        candidate = row()
        candidate.pop("gt_id")
        candidate["finding_id"] = "F-01"
        self.assertEqual(dismissal_lint.validate_row(candidate), [])

    def test_missing_id_is_rejected(self):
        candidate = row()
        candidate.pop("gt_id")
        errs = dismissal_lint.validate_row(candidate)
        self.assertTrue(any("finding_id/gt_id" in e for e in errs), errs)

    def test_target_root_anchor_must_exist_and_be_in_range(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "contracts").mkdir()
            (root / "contracts" / "Foo.sol").write_text(
                "contract Foo {\n  uint256 x;\n}\n", encoding="utf-8"
            )
            good = row(anchor="contracts/Foo.sol:2")
            self.assertEqual(dismissal_lint.validate_row(good, target_root=root), [])
            good_range = row(anchor="contracts/Foo.sol:1-3")
            self.assertEqual(
                dismissal_lint.validate_row(good_range, target_root=root), []
            )

            missing = row(anchor="contracts/Missing.sol:2")
            errs = dismissal_lint.validate_row(missing, target_root=root)
            self.assertTrue(any("not found" in e for e in errs), errs)

            out_of_range = row(anchor="contracts/Foo.sol:99")
            errs = dismissal_lint.validate_row(out_of_range, target_root=root)
            self.assertTrue(any("out of range" in e for e in errs), errs)

            range_out_of_range = row(anchor="contracts/Foo.sol:2-99")
            errs = dismissal_lint.validate_row(range_out_of_range, target_root=root)
            self.assertTrue(any("end line out of range" in e for e in errs), errs)

            reversed_range = row(anchor="contracts/Foo.sol:3-2")
            errs = dismissal_lint.validate_row(reversed_range, target_root=root)
            self.assertTrue(any("reversed" in e for e in errs), errs)

            escaping = row(anchor="../outside.sol:1")
            errs = dismissal_lint.validate_row(escaping, target_root=root)
            self.assertTrue(any("escapes target root" in e for e in errs), errs)

    def test_traitforge_fixture_is_fully_triaged(self):
        counts, violations = dismissal_lint.lint(FIXTURE)
        self.assertEqual(violations, [])
        self.assertEqual(counts["promote"], 11)
        self.assertEqual(counts["hold-open"], 1)
        self.assertEqual(counts["valid"], 0)
        self.assertEqual(sum(counts.values()), 12)

    def test_cli_exit_codes(self):
        ok = subprocess.run(
            [sys.executable, str(LINT), str(FIXTURE)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(ok.returncode, 0, ok.stderr)

        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False) as fh:
            fh.write(
                "gt_id,severity,title,claimed_refutation,anchor,verdict\n"
                'M-99,Medium,"unanchored","no on-chain consumer","",valid\n'
            )
            bad = fh.name
        try:
            out = subprocess.run(
                [sys.executable, str(LINT), bad],
                capture_output=True,
                text=True,
            )
            self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
        finally:
            Path(bad).unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
