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


if __name__ == "__main__":
    unittest.main()
