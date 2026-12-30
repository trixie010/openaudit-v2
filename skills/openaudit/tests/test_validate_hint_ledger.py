import csv
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
VALIDATOR = ROOT / "skills" / "disclosed-findings-corpus" / "scripts" / "validate_hint_ledger.py"
HINT_HEADER = [
    "unit_key", "function", "file", "line", "query", "hint_rank",
    "hint_title", "hint_source", "hint_url", "outcome", "citation",
    "candidate_id", "reason",
]
CANDIDATE_HEADER = [
    "id", "source_pipeline", "severity_claim", "vulnerability_type", "file",
    "line", "summary", "harm", "malicious_actor", "trigger_flow",
    "malicious_input_example", "exploitable", "status", "tracking",
    "dup_signature", "program_minimum", "evidence_boundary",
    "submission_advice", "dup_risk", "poc_status", "referee_verdict",
    "corpus_context",
]


class ValidateHintLedgerPathTests(unittest.TestCase):
    def test_scope_and_citations_accept_src_relative_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "target"
            (target / "src").mkdir(parents=True)
            (target / "src" / "Vault.sol").write_text(
                "contract Vault {\n    function deposit() external {}\n}\n",
                encoding="utf-8",
            )
            functions = root / "functions.csv"
            functions.write_text(
                "function,file,line,visibility,modifiers,in_scope\n"
                "Vault.deposit,src/Vault.sol,2,external,,true\n",
                encoding="utf-8",
            )
            scope = root / "scope-1.txt"
            scope.write_text("Vault.sol\n", encoding="utf-8")
            candidates = root / "candidates.csv"
            with candidates.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh)
                writer.writerow(CANDIDATE_HEADER)
                writer.writerow([
                    "C-001", "test", "High", "test", "src/Vault.sol", "2",
                    "summary", "harm", "actor", "flow", "input", "true",
                    "confirmed", "open", "sig", "met", "local-run",
                    "submit", "low", "passed", "CONFIRMED", "",
                ])
            ledger = root / "hints.csv"
            with ledger.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh)
                writer.writerow(HINT_HEADER)
                writer.writerow([
                    "Vault.deposit", "Vault.deposit", "src/Vault.sol", "2",
                    "deposit behavior", "1", "hint", "test", "https://example.invalid",
                    "applied", "Vault.sol:2", "C-001", "",
                ])
            result = subprocess.run(
                [
                    sys.executable, str(VALIDATOR),
                    "--ledger", str(ledger),
                    "--functions", str(functions),
                    "--scope-file", str(scope),
                    "--candidates", str(candidates),
                    "--target-root", str(target),
                ],
                capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("[ledger] OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
