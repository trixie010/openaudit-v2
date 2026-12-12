#!/usr/bin/env python3
"""Regression tests for the evalctl two-stage recovery funnel."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "skills" / "eval-harness" / "scripts"))
import evalctl  # noqa: E402

FIXTURE = ROOT / "skills" / "eval-harness" / "tests" / "fixtures" / "traitforge-funnel.csv"


def args(workdir, ledger, out=None):
    return SimpleNamespace(slug="synthetic", workdir=str(workdir), ledger=str(ledger), out=out)


class FunnelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.wd = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_traitforge_fixture_splits_surface_and_promotion(self):
        rc = evalctl.cmd_funnel(args(self.wd, FIXTURE))
        self.assertEqual(rc, 0)
        data = json.loads((self.wd / "funnel.json").read_text())
        self.assertEqual(data["total"], 15)
        self.assertEqual(data["surfaced"], 12)
        self.assertEqual(data["promoted_raw"], 0)
        self.assertEqual(data["promoted"], 12)
        self.assertEqual(data["poc"], 12)
        self.assertAlmostEqual(data["surface_rate"], 12 / 15)
        self.assertEqual(data["promotion_rate_raw"], 0.0)
        self.assertEqual(data["promotion_rate"], 1.0)
        self.assertEqual(data["poc_rate"], 1.0)
        self.assertEqual(data["end_to_end_rate"], 12 / 15)
        self.assertEqual(data["by_severity"]["Medium"]["surfaced"], 11)
        self.assertEqual(data["by_severity"]["Medium"]["total"], 14)

    def write(self, text):
        p = self.wd / "ledger.csv"
        p.write_text(text)
        return p

    def test_promotion_without_anchor_is_rejected(self):
        p = self.write(
            "gt_id,severity,surfaced,promoted_raw,promoted,poc,anchor\n"
            "M-01,Medium,1,0,1,0,\n"
        )
        self.assertEqual(evalctl.cmd_funnel(args(self.wd, p)), 1)

    def test_promotion_without_surface_is_rejected(self):
        p = self.write(
            "gt_id,severity,surfaced,promoted_raw,promoted,poc,anchor\n"
            "M-01,Medium,0,0,1,0,contracts/Foo.sol:1\n"
        )
        self.assertEqual(evalctl.cmd_funnel(args(self.wd, p)), 1)

    def test_poc_without_promotion_is_rejected(self):
        p = self.write(
            "gt_id,severity,surfaced,promoted_raw,promoted,poc,anchor\n"
            "M-01,Medium,1,0,0,1,contracts/Foo.sol:1\n"
        )
        self.assertEqual(evalctl.cmd_funnel(args(self.wd, p)), 1)

    def test_missing_column_is_rejected(self):
        p = self.write(
            "gt_id,severity,surfaced,promoted_raw,promoted,poc\n"
            "M-01,Medium,1,0,1,0\n"
        )
        self.assertEqual(evalctl.cmd_funnel(args(self.wd, p)), 1)

    def test_empty_ledger_is_rejected(self):
        p = self.write("gt_id,severity,surfaced,promoted_raw,promoted,poc,anchor\n")
        self.assertEqual(evalctl.cmd_funnel(args(self.wd, p)), 1)


if __name__ == "__main__":
    unittest.main()
