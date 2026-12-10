import csv
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
FASTLANE = ROOT / "skills" / "openaudit" / "scripts" / "fastlane.py"

FIELDS = [
    "id", "source_pipeline", "severity_claim", "vulnerability_type", "file", "line",
    "summary", "harm", "malicious_actor", "trigger_flow", "malicious_input_example",
    "exploitable", "status", "tracking", "dup_signature", "program_minimum",
    "evidence_boundary", "submission_advice", "dup_risk", "poc_status",
    "referee_verdict", "corpus_context",
]


def row(cid, **overrides):
    base = {
        "id": cid,
        "source_pipeline": "disclosed-findings-corpus",
        "severity_claim": "High",
        "vulnerability_type": "state-machine.cap-bypass",
        "file": "src/Foo.sol",
        "line": "10",
        "summary": "summary",
        "dup_signature": "cluster:" + cid,
        "tracking": "open",
        "status": "lead",
        "poc_status": "none",
    }
    base.update(overrides)
    return base


def write_csv(path, rows, fields=FIELDS):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for item in rows:
            writer.writerow({key: item.get(key, "") for key in fields})


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


class FastlaneTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.base = self.root / "out" / "t"
        self.base.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def run_fastlane(self, *args):
        return subprocess.run(
            [sys.executable, str(FASTLANE), "--slug", "t", *args],
            cwd=self.root,
            capture_output=True,
            text=True,
        )

    def ledger(self):
        return {item["id"]: item for item in read_csv(self.base / "submission_ledger.csv")}

    def test_corpus_phase_claims_only_corpus_rows(self):
        write_csv(self.base / "candidates.corpus-a.csv", [
            row("C-001"),
            row("PASH-01", source_pipeline="pashov", dup_signature="cluster:pash"),
        ])
        result = self.run_fastlane("--phase", "corpus")
        self.assertEqual(result.returncode, 0, result.stderr)
        ledger = self.ledger()
        self.assertEqual(sorted(ledger), ["C-001"])
        self.assertEqual(ledger["C-001"]["ledger_status"], "claimed")
        self.assertTrue((self.base / "fastlane" / "C-001.task.md").exists())

    def test_duplicate_root_is_skipped_not_claimed(self):
        write_csv(self.base / "candidates.corpus-a.csv", [
            row("C-001", dup_signature="cluster:same"),
            row("C-002", dup_signature="cluster:same"),
        ])
        result = self.run_fastlane("--phase", "corpus")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sorted(self.ledger()), ["C-001"])
        self.assertIn("duplicate skipped: C-002 -> C-001", result.stderr)

    def test_poc_backed_row_is_ready_and_needs_no_task(self):
        write_csv(self.base / "candidates.corpus-a.csv", [
            row("C-003", status="confirmed-differential", poc_status="written"),
        ])
        result = self.run_fastlane("--phase", "corpus")
        self.assertEqual(result.returncode, 0, result.stderr)
        entry = self.ledger()["C-003"]
        self.assertEqual(entry["ledger_status"], "poc-ready")
        self.assertIn("PoC-backed", entry["notes"])
        self.assertFalse((self.base / "fastlane" / "C-003.task.md").exists())

    def test_blocked_and_dropped_rows_never_enter_the_ledger(self):
        write_csv(self.base / "candidates.corpus-a.csv", [
            row("C-004", tracking="ignored"),
            row("C-005", submission_advice="drop"),
            row("C-006", referee_verdict="BLOCKED"),
        ])
        result = self.run_fastlane("--phase", "corpus")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.ledger(), {})

    def test_mark_submitted_records_timestamp_and_reference(self):
        write_csv(self.base / "candidates.corpus-a.csv", [row("C-001")])
        self.assertEqual(self.run_fastlane("--phase", "corpus").returncode, 0)
        result = self.run_fastlane(
            "--mark", "C-001=submitted",
            "--reference", "https://bugs.example/1",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        entry = self.ledger()["C-001"]
        self.assertEqual(entry["ledger_status"], "submitted")
        self.assertEqual(entry["reference"], "https://bugs.example/1")
        self.assertTrue(entry["submitted_at"])

    def test_merge_corpus_shards_dedups_by_root(self):
        write_csv(self.base / "candidates.corpus-a.csv", [
            row("C-001", dup_signature="cluster:same"),
        ])
        write_csv(self.base / "candidates.corpus-b.csv", [
            row("C-002", dup_signature="cluster:same"),
            row("C-003", dup_signature="cluster:other"),
        ])
        result = self.run_fastlane("--phase", "corpus", "--merge")
        self.assertEqual(result.returncode, 0, result.stderr)
        merged = read_csv(self.base / "candidates.csv")
        self.assertEqual(sorted(item["id"] for item in merged), ["C-001", "C-003"])


if __name__ == "__main__":
    unittest.main()
