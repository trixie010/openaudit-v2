import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
LINT = ROOT / "skills" / "openaudit" / "templates" / "dismissal_lint.py"

spec = importlib.util.spec_from_file_location("dismissal_lint", LINT)
dismissal_lint = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dismissal_lint)

SOURCE = """pragma solidity ^0.8.0;
import "./X.sol";

contract Foo {
    // comment only
    uint256 x;

    function guarded() external {
        uint256 y = 1;
    }

    function other() external {
        uint256 z = 2;
    }
}
"""


def row(**overrides):
    base = {
        "gt_id": "M-01",
        "severity": "Medium",
        "title": "example",
        "claimed_refutation": "the path is blocked",
        "anchor": "contracts/Foo.sol:9",
        "verdict": "valid",
    }
    base.update(overrides)
    return base


class AnchorContentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "contracts").mkdir()
        self.source = self.root / "contracts" / "Foo.sol"
        self.source.write_text(SOURCE, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def warnings(self, **overrides):
        return dismissal_lint.anchor_content_warnings(row(**overrides), self.root)

    def test_comment_only_anchor_warns(self):
        warnings = self.warnings(anchor="contracts/Foo.sol:5")
        self.assertTrue(any("comment" in w or "blank" in w for w in warnings), warnings)

    def test_pragma_or_import_anchor_warns(self):
        for line in (1, 2):
            with self.subTest(line=line):
                warnings = self.warnings(anchor=f"contracts/Foo.sol:{line}")
                self.assertTrue(any("pragma/import" in w for w in warnings), warnings)

    def test_anchor_in_different_function_than_named_warns(self):
        warnings = self.warnings(
            claimed_refutation="guarded() is protected by the modifier",
            anchor="contracts/Foo.sol:13",
        )
        self.assertTrue(
            any("inside other" in w and "guarded" in w for w in warnings), warnings
        )

    def test_anchor_in_named_function_is_clean(self):
        warnings = self.warnings(
            claimed_refutation="guarded() is protected by the modifier",
            anchor="contracts/Foo.sol:9",
        )
        self.assertEqual(warnings, [])

    def test_state_variable_anchor_outside_named_function_warns(self):
        warnings = self.warnings(
            claimed_refutation="guarded() is protected by the modifier",
            anchor="contracts/Foo.sol:6",
        )
        self.assertTrue(any("outside named function" in w for w in warnings), warnings)

    def test_content_warnings_are_advisory_but_strict_flag_fails(self):
        ledger = self.root / "ledger.csv"
        ledger.write_text(
            "gt_id,severity,title,claimed_refutation,anchor,verdict\n"
            'M-01,Medium,"example","the path is blocked","contracts/Foo.sol:5",valid\n',
            encoding="utf-8",
        )
        ok = subprocess.run(
            [sys.executable, str(LINT), str(ledger), "--target-root", str(self.root)],
            capture_output=True, text=True,
        )
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        self.assertIn("WARN M-01:", ok.stderr)
        self.assertIn("comment", ok.stderr)

        strict = subprocess.run(
            [sys.executable, str(LINT), str(ledger), "--target-root", str(self.root),
             "--strict-anchors"],
            capture_output=True, text=True,
        )
        self.assertEqual(strict.returncode, 1, strict.stdout + strict.stderr)
        self.assertIn("WARN M-01:", strict.stderr)


if __name__ == "__main__":
    unittest.main()
