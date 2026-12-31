import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
TRACKER = ROOT / "skills" / "target-intel" / "scripts" / "program_tracker.py"


class ProgramTrackerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = self.root / "programs"

    def tearDown(self):
        self.tmp.cleanup()

    def run_tracker(self, *args):
        return subprocess.run(
            [sys.executable, str(TRACKER), *args],
            cwd=self.root,
            capture_output=True,
            text=True,
        )

    def add_verified_program(self, slug="acme"):
        result = self.run_tracker(
            "--store", str(self.store), "upsert",
            "--slug", slug,
            "--name", "Acme",
            "--host-type", "github",
            "--program-type", "cash-bounty",
            "--policy-url", "https://github.com/acme/core/security/policy",
            "--source-url", "https://github.com/acme/core",
            "--submission-route", "https://github.com/acme/core/security/advisories/new",
            "--repo", "https://github.com/acme/core",
            "--upstream", "https://github.com/upstream/core",
            "--base-commit", "abc123",
            "--target-commit", "def456",
            "--closes", "2027-01-31T23:59:59Z",
            "--note", "lead",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.run_tracker(
            "--store", str(self.store), "verify", "--slug", slug,
            "--note", "live policy checked",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_upsert_dedupes_scopes_and_preserves_history(self):
        result = self.run_tracker(
            "--store", str(self.store), "upsert",
            "--slug", "acme",
            "--name", "Acme",
            "--repo", "https://github.com/acme/core",
            "--scope", "0x" + "a" * 40,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        first = json.loads(result.stdout)
        self.assertEqual(first["status"], "lead")
        self.assertEqual(len(first["scopes"]), 2)
        self.assertEqual({s["kind"] for s in first["scopes"]}, {"repo", "contract"})
        result = self.run_tracker(
            "--store", str(self.store), "upsert",
            "--slug", "acme",
            "--repo", "https://github.com/acme/core",
            "--notes", "second note",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        second = json.loads(result.stdout)
        self.assertEqual(second["created_at"], first["created_at"])
        self.assertEqual(len(second["scopes"]), 2)
        self.assertEqual([h["event"] for h in second["history"]], ["created", "upsert"])
        self.assertEqual(second["notes"], "second note")

    def test_verify_requires_policy_route_scope_type_and_host(self):
        result = self.run_tracker(
            "--store", str(self.store), "upsert",
            "--slug", "incomplete", "--name", "Incomplete",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.run_tracker(
            "--store", str(self.store), "verify", "--slug", "incomplete",
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("policy_url", result.stderr)
        self.assertIn("program_type", result.stderr)

        record = self.add_verified_program()
        self.assertEqual(record["status"], "verified")
        self.assertTrue(record["verified_at"])
        self.assertTrue(record["last_checked"])
        self.assertEqual(record["history"][-1]["event"], "verified")

    def test_lifecycle_transitions_are_enforced(self):
        self.add_verified_program()
        result = self.run_tracker(
            "--store", str(self.store), "set-status", "--slug", "acme", "--status", "running",
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("invalid transition verified -> running", result.stderr)

        for status in ("active", "running", "submitted", "triaged"):
            result = self.run_tracker(
                "--store", str(self.store), "set-status", "--slug", "acme", "--status", status,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
        record = json.loads(result.stdout)
        self.assertEqual(record["status"], "triaged")

        result = self.run_tracker(
            "--store", str(self.store), "set-status", "--slug", "acme", "--status", "verified",
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("use `verify`", result.stderr)

    def test_import_intel_merges_extracted_fields(self):
        intel_path = self.root / "program-intel.json"
        intel_path.write_text(json.dumps({
            "score": 74.5,
            "tier": "A",
            "max_payout": 100000,
            "tvl": 5000000,
            "kyc": False,
            "response_hours": 24,
            "payouts": {"critical": 100000, "high": 25000},
            "repos": ["https://github.com/acme/core"],
            "addresses": ["0x" + "b" * 40],
            "chains": ["Ethereum"],
            "high_value_impacts": ["Direct theft of user funds"],
            "out_of_scope": ["Low severity"],
            "red_flags": ["competition unknown - pass --participants/--submissions"],
        }), encoding="utf-8")
        result = self.run_tracker(
            "--store", str(self.store), "import-intel",
            "--slug", "acme", "--intel", str(intel_path),
            "--name", "Acme", "--host-type", "github",
            "--program-type", "cash-bounty",
            "--policy-url", "https://github.com/acme/core/security/policy",
            "--submission-route", "https://github.com/acme/core/security/advisories/new",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        record = json.loads(result.stdout)
        self.assertEqual(record["status"], "lead")
        self.assertEqual(record["intel"]["tier"], "A")
        self.assertEqual(record["payouts"]["critical"], 100000)
        self.assertEqual(record["deadlines"]["response_hours"], 24)
        self.assertFalse(record["terms"]["kyc"])
        self.assertEqual(len(record["scopes"]), 2)
        self.assertEqual(record["submission"]["method"], "github-advisory")
        self.assertEqual(record["history"][-1]["event"], "import-intel")

    def test_import_security_txt_creates_email_lead_with_warnings(self):
        sec = self.root / "security.txt"
        sec.write_text(
            "Contact: mailto:security@acme.example\n"
            "Policy: https://acme.example/security-policy\n"
            "Expires: 2020-01-01T00:00:00Z\n"
            "Preferred-Languages: en\n",
            encoding="utf-8",
        )
        result = self.run_tracker(
            "--store", str(self.store), "import-security-txt",
            "--slug", "acme-email", "--file", str(sec),
            "--source-url", "https://acme.example/.well-known/security.txt",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        record = json.loads(result.stdout)
        self.assertEqual(record["status"], "lead")
        self.assertEqual(record["host_type"], "email")
        self.assertEqual(record["submission"]["method"], "email")
        self.assertEqual(record["submission"]["route"], "mailto:security@acme.example")
        self.assertEqual(record["policy_url"], "https://acme.example/security-policy")
        self.assertIn("expired", result.stderr)
        self.assertIn("program type unknown", result.stderr)
        self.assertTrue(record["discovery"]["warnings"])

    def test_list_filters_stale_and_unverified_leads(self):
        self.add_verified_program("verified-one")
        self.run_tracker(
            "--store", str(self.store), "upsert",
            "--slug", "lead-one", "--host-type", "email",
        )
        path = self.store / "verified-one.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        record["last_checked"] = "2020-01-01T00:00:00+00:00"
        path.write_text(json.dumps(record), encoding="utf-8")

        result = self.run_tracker(
            "--store", str(self.store), "list", "--stale", "--stale-days", "30", "--json",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = json.loads(result.stdout)
        self.assertEqual([r["slug"] for r in rows], ["verified-one"])
        self.assertTrue(rows[0]["is_stale"])

        result = self.run_tracker(
            "--store", str(self.store), "list", "--needs-verification", "--json",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = json.loads(result.stdout)
        self.assertEqual([r["slug"] for r in rows], ["lead-one"])

        result = self.run_tracker("--store", str(self.store), "list")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("lead-one", result.stdout)
        self.assertIn("verified-one", result.stdout)

    def test_scope_snapshots_report_additions_and_removals_separately(self):
        result = self.run_tracker(
            "--store", str(self.store), "upsert",
            "--slug", "snap", "--name", "Snap",
            "--repo", "https://github.com/acme/a",
            "--scope", "0x" + "1" * 40,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        first = json.loads(result.stdout)
        self.assertIn("scopes added", result.stderr)
        snap1 = first["scope_snapshots"][-1]
        self.assertEqual(len(snap1["added"]), 2)
        self.assertEqual(snap1["removed"], [])

        result = self.run_tracker(
            "--store", str(self.store), "upsert",
            "--slug", "snap", "--clear-scopes",
            "--repo", "https://github.com/acme/b",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("scopes added", result.stderr)
        self.assertIn("scopes removed", result.stderr)
        second = json.loads(result.stdout)
        snap2 = second["scope_snapshots"][-1]
        self.assertEqual([s["value"] for s in snap2["added"]], ["https://github.com/acme/b"])
        self.assertEqual(
            {s["value"] for s in snap2["removed"]},
            {"https://github.com/acme/a", "0x" + "1" * 40},
        )
        self.assertEqual(len(second["scope_snapshots"]), 2)

    def test_import_intel_snapshots_and_replace_scopes_reports_removal(self):
        first_intel = self.root / "intel-one.json"
        first_intel.write_text(json.dumps({
            "repos": ["https://github.com/acme/a", "https://github.com/acme/b"],
            "addresses": [],
        }), encoding="utf-8")
        result = self.run_tracker(
            "--store", str(self.store), "import-intel",
            "--slug", "intel-snap", "--intel", str(first_intel),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        first = json.loads(result.stdout)
        self.assertEqual(len(first["scope_snapshots"][-1]["added"]), 2)

        second_intel = self.root / "intel-two.json"
        second_intel.write_text(json.dumps({
            "repos": ["https://github.com/acme/b", "https://github.com/acme/c"],
            "addresses": [],
        }), encoding="utf-8")
        result = self.run_tracker(
            "--store", str(self.store), "import-intel",
            "--slug", "intel-snap", "--intel", str(second_intel),
            "--replace-scopes",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        second = json.loads(result.stdout)
        snap = second["scope_snapshots"][-1]
        self.assertEqual([s["value"] for s in snap["added"]], ["https://github.com/acme/c"])
        self.assertEqual([s["value"] for s in snap["removed"]], ["https://github.com/acme/a"])

    def test_scope_normalization_preserves_proxy_metadata(self):
        record_path = self.root / "record.json"
        record_path.write_text(json.dumps({
            "scopes": [{
                "kind": "contract",
                "value": "0x" + "c" * 40,
                "chain": "ethereum",
                "proxy_type": "eip1967",
                "implementation": "0x" + "d" * 40,
                "label": "Vault",
            }],
        }), encoding="utf-8")
        result = self.run_tracker(
            "--store", str(self.store), "upsert",
            "--slug", "proxy-scope", "--record", str(record_path),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        record = json.loads(result.stdout)
        scope = record["scopes"][0]
        self.assertEqual(scope["proxy_type"], "eip1967")
        self.assertEqual(scope["implementation"], "0x" + "d" * 40)
        self.assertEqual(scope["label"], "Vault")
        self.assertEqual(scope["chain"], "ethereum")


if __name__ == "__main__":
    unittest.main()
