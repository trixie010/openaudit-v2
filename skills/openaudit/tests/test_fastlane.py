import csv
import json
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

    def write_gate(self, rows):
        path = self.base / "review" / "review.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            "\n".join(json.dumps(item) for item in rows) + "\n",
            encoding="utf-8",
        )
        return path

    def test_mark_submitted_records_timestamp_and_reference(self):
        write_csv(self.base / "candidates.corpus-a.csv", [
            row("C-001", status="confirmed-differential", poc_status="passing"),
        ])
        self.assertEqual(self.run_fastlane("--phase", "corpus").returncode, 0)
        self.write_gate([{"id": "C-001", "verdict": "ready", "reasons": []}])
        result = self.run_fastlane(
            "--mark", "C-001=submitted",
            "--reference", "https://bugs.example/1",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        entry = self.ledger()["C-001"]
        self.assertEqual(entry["ledger_status"], "submitted")
        self.assertEqual(entry["reference"], "https://bugs.example/1")
        self.assertEqual(entry["gate_verdict"], "ready")
        self.assertTrue(entry["submitted_at"])
        self.assertTrue(entry["updated_at"])
        handoff = (self.base / "handoff" / "submitted-findings.md").read_text(encoding="utf-8")
        self.assertIn("C-001", handoff)
        self.assertIn("https://bugs.example/1", handoff)
        self.assertIn("cluster:C-001", handoff)

    def test_mark_submitted_refuses_without_poc_or_ready_gate(self):
        write_csv(self.base / "candidates.corpus-a.csv", [row("C-001")])
        self.assertEqual(self.run_fastlane("--phase", "corpus").returncode, 0)
        result = self.run_fastlane("--mark", "C-001=submitted")
        self.assertEqual(result.returncode, 1)
        self.assertIn("no PoC-backed evidence", result.stderr)
        self.assertIn("no review-gate verdict", result.stderr)
        self.assertEqual(self.ledger()["C-001"]["ledger_status"], "claimed")

        write_csv(self.base / "candidates.corpus-a.csv", [
            row("C-001", status="confirmed-differential", poc_status="passing"),
        ])
        self.assertEqual(self.run_fastlane("--phase", "corpus").returncode, 0)
        self.write_gate([{"id": "C-001", "verdict": "high-risk", "reasons": ["missing harm"]}])
        result = self.run_fastlane("--mark", "C-001=submitted")
        self.assertEqual(result.returncode, 1)
        self.assertIn("not 'ready'", result.stderr)
        result = self.run_fastlane("--mark", "C-001=submitted", "--force")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("WARNING: --force", result.stderr)

    def test_review_gate_duplicate_is_not_claimed(self):
        write_csv(self.base / "candidates.corpus-a.csv", [
            row("C-001", dup_signature="cluster:same"),
            row("C-002", dup_signature="cluster:different"),
        ])
        self.write_gate([{"id": "C-002", "verdict": "duplicate", "reasons": ["prior audit"]}])
        result = self.run_fastlane("--phase", "corpus", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual([item["id"] for item in payload["queue"]], ["C-001"])
        self.assertEqual(payload["gate_filtered"], [["C-002", "duplicate"]])
        self.assertEqual(sorted(self.ledger()), ["C-001"])

    def test_id_conflict_is_reported_and_skipped(self):
        write_csv(self.base / "candidates.corpus-a.csv", [
            row("C-001", dup_signature="cluster:one"),
        ])
        write_csv(self.base / "candidates.corpus-b.csv", [
            row("C-001", dup_signature="cluster:two"),
        ])
        result = self.run_fastlane("--phase", "corpus", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(len(payload["id_conflicts"]), 1)
        self.assertEqual(payload["id_conflicts"][0]["id"], "C-001")
        self.assertEqual(len(payload["queue"]), 1)

    def test_queue_orders_severity_before_readiness(self):
        write_csv(self.base / "candidates.corpus-a.csv", [
            row("C-001", severity_claim="Low", status="confirmed-differential",
                poc_status="passing", dup_signature="cluster:low"),
            row("C-002", severity_claim="Critical", dup_signature="cluster:critical"),
        ])
        result = self.run_fastlane("--phase", "corpus", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual([item["id"] for item in payload["queue"]], ["C-002", "C-001"])
        self.assertTrue(payload["queue"][0]["claimed_at"])

    def test_task_file_includes_tracker_context(self):
        write_csv(self.base / "candidates.corpus-a.csv", [row("C-001")])
        programs = self.root / "out" / "programs"
        programs.mkdir(parents=True)
        (programs / "t.json").write_text(json.dumps({
            "slug": "t", "name": "Test Program", "host_type": "github",
            "program_type": "cash-bounty",
            "policy_url": "https://github.com/org/repo/security/policy",
            "submission": {"route": "https://github.com/org/repo/security/advisories/new"},
            "deadlines": {"closes": "2027-01-31T23:59:59Z"},
        }), encoding="utf-8")
        result = self.run_fastlane("--phase", "corpus", "--platform", "cantina")
        self.assertEqual(result.returncode, 0, result.stderr)
        task = (self.base / "fastlane" / "C-001.task.md").read_text(encoding="utf-8")
        self.assertIn("Platform: cantina", task)
        self.assertIn("Test Program", task)
        self.assertIn("2027-01-31T23:59:59Z", task)
        self.assertIn("security/advisories/new", task)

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

    def test_sort_by_novelty_orders_confirmed_empty_corpus_first(self):
        write_csv(self.base / "candidates.corpus-a.csv", [
            row("C-001", referee_verdict="CONFIRMED", status="confirmed-differential",
                corpus_context="KnownDonation (High)"),
            row("C-002", referee_verdict="CONFIRMED", status="confirmed-differential",
                corpus_context=""),
            row("C-003", referee_verdict="CONFIRMED", status="confirmed-differential",
                corpus_context="   "),
        ])
        result = self.run_fastlane("--phase", "corpus", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        queue = json.loads(result.stdout)["queue"]
        self.assertEqual([item["id"] for item in queue], ["C-001", "C-002", "C-003"])

        result = self.run_fastlane("--phase", "corpus", "--sort-by-novelty", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        queue = json.loads(result.stdout)["queue"]
        self.assertEqual([item["id"] for item in queue], ["C-002", "C-003", "C-001"])
        self.assertEqual(queue[0]["corpus_context"], "")
        self.assertEqual(queue[2]["corpus_context"], "KnownDonation (High)")

    def test_sort_by_novelty_requires_confirmed_verdict_or_status(self):
        write_csv(self.base / "candidates.corpus-a.csv", [
            row("C-001", referee_verdict="LEAD", status="lead", corpus_context=""),
            row("C-002", referee_verdict="CONFIRMED", status="confirmed-differential",
                corpus_context=""),
        ])
        result = self.run_fastlane("--phase", "corpus", "--sort-by-novelty", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        queue = json.loads(result.stdout)["queue"]
        self.assertEqual([item["id"] for item in queue], ["C-002", "C-001"])


if __name__ == "__main__":
    unittest.main()
