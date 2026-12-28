#!/usr/bin/env python3
"""Regression tests for evalctl score matching (top-k judge + reviewed overrides)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "skills" / "eval-harness" / "scripts"))
import evalctl  # noqa: E402


FAKE_JUDGE = """#!/usr/bin/env python3
import json, sys
p = json.load(sys.stdin)
tid = p["truth"].get("id")
print(json.dumps({"match": tid == "G-02", "reason": "fake:" + tid}))
"""


def produced(pid, text, severity="High", submitted=True):
    return {
        "id": pid, "severity": severity, "title": text, "summary": text,
        "text": text, "file": "C.sol", "line": "1", "status": "confirmed-differential",
        "referee_verdict": "CONFIRMED", "submission_advice": "submit",
        "poc_status": "passing", "read_confirmed": True, "poc_backed": True,
        "submitted": submitted,
    }


class ScoreMatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.wd = Path(self.tmp.name)
        (self.wd / "_answer_key").mkdir()
        gt = [
            {"id": "G-01", "severity": "High", "title": "alpha beta gamma",
             "body": "alpha beta gamma delta"},
            {"id": "G-02", "severity": "High", "title": "epsilon zeta eta",
             "body": "epsilon zeta eta theta"},
        ]
        (self.wd / "_answer_key" / "ground_truth.jsonl").write_text(
            "\n".join(json.dumps(g) for g in gt) + "\n")
        self.judge = self.wd / "judge.py"
        self.judge.write_text(FAKE_JUDGE)
        self.judge.chmod(0o755)

    def tearDown(self):
        self.tmp.cleanup()

    def run_score(self, produced_rows, **kw):
        (self.wd / "produced.jsonl").write_text(
            "\n".join(json.dumps(p) for p in produced_rows) + "\n")
        args = SimpleNamespace(
            slug="synthetic", workdir=str(self.wd), threshold=0.99,
            judge_floor=0.0, topk=5,
            judge_cmd=f"{sys.executable} {self.judge}", overrides=None,
        )
        for k, v in kw.items():
            setattr(args, k, v)
        self.assertEqual(evalctl.cmd_score(args), 0)
        return json.loads((self.wd / "score.json").read_text())

    def test_topk_judge_matches_below_best_cosine(self):
        # G-01 is the best cosine but the judge rejects it; G-02 is the true match.
        score = self.run_score([produced("P-1", "alpha beta gamma")])
        self.assertEqual([m["gt_id"] for m in score["matches"]], ["G-02"])
        self.assertEqual(score["matches"][0]["via"], "judge")
        self.assertEqual(score["matched_gt_all"], 1)

    def test_manual_override_wins_over_best_cosine(self):
        (self.wd / "match-overrides.json").write_text(json.dumps({
            "P-1": {"gt_id": "G-01", "reason": "reviewed"},
        }))
        score = self.run_score([produced("P-1", "alpha beta gamma")])
        self.assertEqual([m["gt_id"] for m in score["matches"]], ["G-01"])
        self.assertEqual(score["matches"][0]["via"], "manual")
        self.assertEqual(score["overrides_used"], 1)

    def test_no_judge_keeps_threshold_floor(self):
        score = self.run_score([produced("P-1", "alpha beta gamma")],
                               judge_cmd=None)
        self.assertEqual(score["matches"], [])
        self.assertEqual(score["false_positives"], 1)

    def test_score_records_discovery_pipeline_roster(self):
        row = produced("P-1", "epsilon zeta eta")
        row["source_pipeline"] = "corpus"
        score = self.run_score([row])
        self.assertEqual(score["pipelines"], {"corpus": 1})

    def test_score_records_matched_and_missed_roots(self):
        score = self.run_score([produced("P-1", "epsilon zeta eta")])
        self.assertEqual(score["matched_gt_ids"], ["G-02"])
        self.assertEqual(score["missed_gt_ids"], ["G-01"])
        self.assertEqual(score["missed_gt"][0]["id"], "G-01")

    def test_artifact_checks_pass_with_triggers_reports_and_anchored_ledger(self):
        old_out = evalctl.DEFAULT_OUT
        evalctl.DEFAULT_OUT = self.wd / "out"
        self.addCleanup(setattr, evalctl, "DEFAULT_OUT", old_out)
        reports = evalctl.DEFAULT_OUT / "synthetic" / "reports"
        reports.mkdir(parents=True)
        (reports / "cross-cutting.md").write_text(
            "- **8.6:** run\n"
            "- **8.7:** waived - no coupled accounting state\n"
            "- **8.8:** run\n"
        )
        (reports / "accounting-first.md").write_text("rows\n")
        (reports / "economic-game-theory.md").write_text("rows\n")
        target = self.wd / "target" / "contracts"
        target.mkdir(parents=True)
        (target / "Foo.sol").write_text("contract Foo {\n  uint256 x;\n}\n")
        (reports / "dismissal-ledger.csv").write_text(
            "finding_id,severity,title,claimed_refutation,anchor,verdict\n"
            "F-01,Low,blocked,checked at boundary,contracts/Foo.sol:2,valid\n"
        )
        score = self.run_score([produced("P-1", "epsilon zeta eta")])
        self.assertEqual(score["artifact_warnings"], [])

    def test_artifact_checks_warn_on_missing_trigger_report_and_bad_ledger(self):
        old_out = evalctl.DEFAULT_OUT
        evalctl.DEFAULT_OUT = self.wd / "out"
        self.addCleanup(setattr, evalctl, "DEFAULT_OUT", old_out)
        reports = evalctl.DEFAULT_OUT / "synthetic" / "reports"
        reports.mkdir(parents=True)
        (reports / "cross-cutting.md").write_text(
            "8.6: waived -\n8.7: run\n"
        )
        (reports / "dismissal-ledger.csv").write_text(
            "finding_id,severity,title,claimed_refutation,anchor,verdict\n"
            "F-01,Low,blocked,no on-chain consumer,contracts/Missing.sol:2,valid\n"
        )
        score = self.run_score([produced("P-1", "epsilon zeta eta")])
        warns = " | ".join(score["artifact_warnings"])
        self.assertIn("8.6 waived without a reason", warns)
        self.assertIn("8.7 triggered (run) but reports/state-inconsistency.md is missing", warns)
        self.assertIn("8.8 trigger attestation missing", warns)
        self.assertIn("dismissal ledger lint failed", warns)

    def test_misses_writes_unmatched_roots(self):
        self.run_score([produced("P-1", "epsilon zeta eta")])
        args = SimpleNamespace(slug="synthetic", workdir=str(self.wd),
                               out=None, floor=0.10)
        self.assertEqual(evalctl.cmd_misses(args), 0)
        text = (self.wd / "missed-roots.md").read_text()
        self.assertIn("G-01", text)
        self.assertIn("no near row", text)
        self.assertNotIn("| G-02 |", text)

    def test_regress_fails_on_root_swap_with_flat_recall(self):
        base = {
            "slug": "synthetic", "recall_all": 0.5, "recall_confirmed": 0.5,
            "recall_high": 1.0, "false_positives": 0,
            "false_positives_read_confirmed": 0, "submit_overclaims": 0,
            "duplicates": 0, "precision_submitted": 0.5,
            "matched_gt_ids": ["G-01"],
        }
        current = dict(base, matched_gt_ids=["G-02"])
        (self.wd / "score.json").write_text(json.dumps(current))
        (self.wd / "baseline.json").write_text(json.dumps(base))
        args = SimpleNamespace(slug="synthetic", workdir=str(self.wd),
                               baseline=None, max_recall_drop=0.02)
        self.assertEqual(evalctl.cmd_regress(args), 1)


if __name__ == "__main__":
    unittest.main()
