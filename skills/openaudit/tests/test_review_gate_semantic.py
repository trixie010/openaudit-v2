import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
GATE = ROOT / "skills" / "openaudit" / "templates" / "review_gate.py"

FIELDS = [
    "id", "source_pipeline", "severity_claim", "vulnerability_type", "file", "line",
    "summary", "harm", "malicious_actor", "trigger_flow", "malicious_input_example",
    "exploitable", "status", "tracking", "dup_signature", "program_minimum",
    "evidence_boundary", "submission_advice", "dup_risk", "poc_status",
    "referee_verdict", "corpus_context",
]


def candidate(cid, **overrides):
    base = {
        "id": cid,
        "source_pipeline": "test",
        "severity_claim": "Medium",
        "vulnerability_type": "share-inflation",
        "file": "src/Vault.sol",
        "line": "10",
        "summary": "Late depositors receive fewer shares because the first depositor rounds supply to zero.",
        "harm": "Late depositors lose their funds when the attacker drains the vault.",
        "malicious_actor": "attacker",
        "trigger_flow": "deposit -> donate -> withdraw",
        "malicious_input_example": "1 wei deposit",
        "exploitable": "true",
        "status": "lead",
        "tracking": "open",
        "dup_signature": "sig:" + cid,
        "program_minimum": "met",
        "evidence_boundary": "local-run",
        "submission_advice": "review",
        "dup_risk": "low",
        "poc_status": "none",
        "referee_verdict": "LEAD",
        "corpus_context": "",
    }
    base.update(overrides)
    return base


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)


class SemanticDupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.base = self.root / "out" / "demo"
        self.base.mkdir(parents=True)
        self.judge = self.root / "judge.py"
        self.judge.write_text(
            "import json, sys, pathlib\n"
            "p = json.load(sys.stdin)\n"
            "body = (p.get('truth') or {}).get('body', '')\n"
            "match = 'DONATION' in body.upper()\n"
            "pathlib.Path(sys.argv[1]).write_text('called')\n"
            "print(json.dumps({'match': match, 'reason': 'same donation root cause' if match else 'different bug'}))\n",
            encoding="utf-8",
        )
        self.marker = self.root / "judge-called"
        self.prior = self.base / "prior-audits"
        self.prior.mkdir()
        (self.prior / "prior.md").write_text(
            "# Audit finding\n\n"
            "A zero-supply DONATION attack against Vault.sol lets an early depositor "
            "capture assets belonging to later depositors when share rounding occurs.\n",
            encoding="utf-8",
        )

    def tearDown(self):
        self.tmp.cleanup()

    def run_gate(self, *extra):
        return subprocess.run(
            [
                sys.executable, str(GATE),
                "--candidates", str(self.base / "candidates.csv"),
                "--prior-audits", str(self.prior),
                "--corpus-db", str(self.root / "missing.db"),
                "--memory-db", "",
                "--semantic-judge-cmd", f"{sys.executable} {self.judge} {self.marker}",
                *extra,
            ],
            capture_output=True, text=True,
        )

    def test_semantic_second_pass_catches_paraphrased_prior_finding(self):
        write_csv(self.base / "candidates.csv", [candidate("C-001")])
        result = self.run_gate()
        self.assertEqual(result.returncode, 0, result.stderr)
        reviews = [json.loads(line) for line in
                   (self.base / "review" / "review.jsonl").read_text().splitlines() if line]
        self.assertEqual(reviews[0]["verdict"], "duplicate")
        self.assertTrue(any("semantic prior audit" in r for r in reviews[0]["reasons"]), reviews[0]["reasons"])
        self.assertTrue(self.marker.exists())

    def test_semantic_judge_false_does_not_mark_duplicate(self):
        (self.prior / "prior.md").write_text(
            "# Audit finding\n\n"
            "An unrelated accounting mismatch in Vault.sol changes a display value.\n",
            encoding="utf-8",
        )
        write_csv(self.base / "candidates.csv", [candidate("C-001")])
        result = self.run_gate()
        self.assertEqual(result.returncode, 0, result.stderr)
        reviews = [json.loads(line) for line in
                   (self.base / "review" / "review.jsonl").read_text().splitlines() if line]
        self.assertNotEqual(reviews[0]["verdict"], "duplicate")
        self.assertTrue(self.marker.exists())

    def test_no_domain_overlap_skips_judge(self):
        write_csv(self.base / "candidates.csv", [
            candidate("C-001", vulnerability_type="oracle-stale-price", file="src/Oracle.sol",
                      summary="Stale oracle price is trusted without checking updatedAt.")
        ])
        (self.prior / "prior.md").write_text(
            "# Audit finding\n\nA zero-supply DONATION attack against Vault.sol.\n",
            encoding="utf-8",
        )
        result = self.run_gate()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.marker.exists())

    def test_semantic_judge_error_falls_back_to_lexical(self):
        self.judge.write_text(
            "import sys, pathlib\npathlib.Path(sys.argv[1]).write_text('called')\n"
            "sys.stderr.write('provider quota exceeded')\nsys.exit(2)\n",
            encoding="utf-8",
        )
        write_csv(self.base / "candidates.csv", [candidate("C-001")])
        result = self.run_gate()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("semantic judge unavailable", result.stderr)
        reviews = [json.loads(line) for line in
                   (self.base / "review" / "review.jsonl").read_text().splitlines() if line]
        self.assertNotEqual(reviews[0]["verdict"], "duplicate")
        self.assertTrue(self.marker.exists())


class NoveltyQueueTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.base = self.root / "out" / "demo"
        self.base.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def run_gate(self, *extra):
        return subprocess.run(
            [
                sys.executable, str(GATE),
                "--candidates", str(self.base / "candidates.csv"),
                "--prior-audits", str(self.base / "no-prior"),
                "--corpus-db", str(self.root / "missing.db"),
                "--memory-db", "",
                *extra,
            ],
            capture_output=True, text=True,
        )

    def test_sort_by_novelty_puts_empty_corpus_confirmed_first(self):
        write_csv(self.base / "candidates.csv", [
            candidate("A-001", severity_claim="High", dup_signature="sig:a",
                      status="confirmed-differential", referee_verdict="CONFIRMED",
                      corpus_context="KnownDonation (test, High)"),
            candidate("B-001", severity_claim="Medium", dup_signature="sig:b",
                      status="confirmed-differential", referee_verdict="CONFIRMED",
                      corpus_context=""),
        ])
        result = self.run_gate("--sort-by-novelty")
        self.assertEqual(result.returncode, 0, result.stderr)
        queue = json.loads((self.base / "review" / "poc_queue.json").read_text())
        self.assertEqual([row["id"] for row in queue], ["B-001", "A-001"])

        result = self.run_gate()
        self.assertEqual(result.returncode, 0, result.stderr)
        queue = json.loads((self.base / "review" / "poc_queue.json").read_text())
        self.assertEqual([row["id"] for row in queue], ["A-001", "B-001"])

    def test_novelty_priority_requires_confirmed_and_empty_context(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("review_gate", GATE)
        gate = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gate)
        self.assertEqual(gate.novelty_priority({
            "corpus_context": "", "referee_verdict": "CONFIRMED"}), 0)
        self.assertEqual(gate.novelty_priority({
            "corpus_context": "hit", "referee_verdict": "CONFIRMED"}), 1)
        self.assertEqual(gate.novelty_priority({
            "corpus_context": "", "referee_verdict": "LEAD"}), 1)


if __name__ == "__main__":
    unittest.main()
