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
