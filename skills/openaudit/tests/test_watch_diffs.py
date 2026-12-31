import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
WATCH = ROOT / "skills" / "openaudit" / "scripts" / "watch_diffs.py"


class Handler(BaseHTTPRequestHandler):
    requests = []
    failures_remaining = 0

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length).decode("utf-8")
        Handler.requests.append((self.path, body))
        if Handler.failures_remaining > 0:
            Handler.failures_remaining -= 1
            payload = b'{"ok": false, "description": "temporary failure"}'
            self.send_response(503)
        else:
            payload = b'{"ok": true, "result": {"message_id": 1}}'
            self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        return


class WatchDiffTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.out = self.root / "out"
        self.store = self.out / "programs"
        self.store.mkdir(parents=True)
        self.state = self.out / "diff-watch" / "state.json"
        self.git("init")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "user.name", "Test")
        (self.repo / "src").mkdir()
        (self.repo / "src" / "Vault.sol").write_text(
            "contract Vault {\n"
            "    function deposit(uint256 amount) external {\n"
            "        amount += 0;\n"
            "    }\n"
            "    function withdraw() external {}\n"
            "}\n",
            encoding="utf-8",
        )
        (self.repo / "README.md").write_text("base\n", encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-m", "base")
        self.git("branch", "upstream")
        (self.repo / "src" / "Vault.sol").write_text(
            "contract Vault {\n"
            "    address owner;\n"
            "    function deposit(uint256 amount) external {\n"
            "        require(msg.sender == owner, \"auth\");\n"
            "        amount += 1;\n"
            "    }\n"
            "    function upgradeTo(address impl) external {\n"
            "        owner = impl;\n"
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        self.git("add", ".")
        self.git("commit", "-m", "target change")
        (self.store / "acme.json").write_text(json.dumps({
            "slug": "acme",
            "name": "Acme",
            "status": "active",
            "host_type": "github",
            "program_type": "cash-bounty",
            "diff": {
                "repo": str(self.repo),
                "upstream": "https://github.com/acme/core",
                "base_ref": "upstream",
                "head_ref": "HEAD",
            },
        }), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args):
        return subprocess.run(
            ["git", "-C", str(self.repo), *args],
            capture_output=True, text=True, check=True,
        )

    def run_watch(self, *args, env=None):
        run_env = dict(os.environ)
        run_env.pop("TELEGRAM_BOT_TOKEN", None)
        run_env.pop("TELEGRAM_CHAT_ID", None)
        if env:
            run_env.update(env)
        return subprocess.run(
            [
                sys.executable, str(WATCH),
                "--store", str(self.store),
                "--state", str(self.state),
                "--out-root", str(self.out),
                *args,
            ],
            cwd=self.root,
            env=run_env,
            capture_output=True,
            text=True,
        )

    def test_first_run_writes_preflight_and_alerts_once(self):
        result = self.run_watch("--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["checked"], 1)
        self.assertEqual([item["slug"] for item in payload["notified"]], ["acme"])
        message = payload["messages"]["acme"]
        self.assertIn("new target diff", message)
        self.assertIn("ACCESS_CONTROL", message)
        self.assertIn("src/Vault.sol", message)
        self.assertIn("diff-preflight.md", message)
        self.assertTrue((self.out / "acme" / "diff-preflight.md").exists())
        self.assertTrue((self.out / "acme" / "diff-preflight.json").exists())
        state = json.loads(self.state.read_text(encoding="utf-8"))["programs"]["acme"]
        self.assertTrue(state["fingerprint"])
        self.assertEqual(state["notified_fingerprint"], state["fingerprint"])
        self.assertEqual(state["delivery"], "stdout")

        result = self.run_watch("--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["notified"], [])
        self.assertEqual(payload["unchanged"][0]["reason"], "same source surface")

    def test_dry_run_does_not_mark_delivered(self):
        result = self.run_watch("--dry-run", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.out / "acme" / "diff-preflight.md").exists())
        self.assertFalse(self.state.exists())
        result = self.run_watch("--dry-run", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(json.loads(result.stdout)["notified"]), 1)

    def test_docs_only_commit_does_not_alert(self):
        self.assertEqual(self.run_watch("--json").returncode, 0)
        (self.repo / "README.md").write_text("docs update\n", encoding="utf-8")
        self.git("add", "README.md")
        self.git("commit", "-m", "docs only")
        result = self.run_watch("--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["notified"], [])
        self.assertEqual(payload["unchanged"][0]["reason"], "same source surface")

    def test_new_source_change_alerts_again_and_telegram_receives_message(self):
        Handler.requests = []
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            env = {"TELEGRAM_BOT_TOKEN": "TEST_TOKEN", "TELEGRAM_CHAT_ID": "12345"}
            base_url = f"http://127.0.0.1:{server.server_port}"
            result = self.run_watch("--telegram-api-base", base_url, "--json", env=env)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(Handler.requests), 1)
            path, body = Handler.requests[0]
            self.assertIn("/botTEST_TOKEN/sendMessage", path)
            self.assertIn("chat_id=12345", body)
            state = json.loads(self.state.read_text(encoding="utf-8"))["programs"]["acme"]
            self.assertEqual(state["delivery"], "telegram")

            result = self.run_watch("--telegram-api-base", base_url, "--json", env=env)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(Handler.requests), 1)
            self.assertEqual(json.loads(result.stdout)["notified"], [])

            (self.repo / "src" / "Vault.sol").write_text(
                "contract Vault {\n"
                "    address owner;\n"
                "    function deposit(uint256 amount) external {\n"
                "        require(msg.sender == owner, \"auth\");\n"
                "        unchecked { amount += 2; }\n"
                "    }\n"
                "    function upgradeTo(address impl) external {\n"
                "        owner = impl;\n"
                "    }\n"
                "}\n",
                encoding="utf-8",
            )
            self.git("add", ".")
            self.git("commit", "-m", "new arithmetic change")
            result = self.run_watch("--telegram-api-base", base_url, "--json", env=env)
            self.assertEqual(result.returncode, 0, result.stderr)
            payload = json.loads(result.stdout)
            self.assertEqual(payload["notified"][0]["delivery"], "telegram")
            self.assertEqual(len(Handler.requests), 2)
            self.assertIn("ARITHMETIC_CAST_ROUNDING", payload["messages"]["acme"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_missing_repo_is_an_error_and_state_records_it(self):
        record = json.loads((self.store / "acme.json").read_text(encoding="utf-8"))
        record["diff"]["repo"] = str(self.root / "missing")
        (self.store / "acme.json").write_text(json.dumps(record), encoding="utf-8")
        result = self.run_watch("--json")
        self.assertEqual(result.returncode, 1)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["errors"][0]["slug"], "acme")

    def test_status_filter_skips_unverified_lead(self):
        record = json.loads((self.store / "acme.json").read_text(encoding="utf-8"))
        record["status"] = "lead"
        (self.store / "acme.json").write_text(json.dumps(record), encoding="utf-8")
        result = self.run_watch("--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["checked"], 0)
        self.assertEqual(payload["notified"], [])


class WatchlistDiffTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.seed = self.root / "seed"
        self.seed.mkdir()
        self.out = self.root / "out"
        self.state = self.root / "state.json"
        self.watchlist = self.root / "watchlist.json"
        self.git("init", "-b", "main")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "user.name", "Test")
        (self.seed / "src").mkdir()
        (self.seed / "src" / "Vault.sol").write_text(
            "contract Vault {\n"
            "    function deposit(uint256 amount) external {\n"
            "        amount += 0;\n"
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        self.git("add", ".")
        self.git("commit", "-m", "base")
        self.base_sha = self.rev_parse("HEAD")
        self.watchlist.write_text(json.dumps({
            "schema_version": 1,
            "programs": [{
                "slug": "acme",
                "name": "Acme Protocol",
                "status": "active",
                "policy_url": "https://example.com/security",
                "submission_route": "security@example.com",
                "chains": ["Ethereum"],
                "payout": "USDC",
                "scope": "Vault contracts",
                "diff_repos": [{
                    "id": "acme-core",
                    "repo": str(self.seed),
                    "branch": "main",
                    "extensions": ".sol",
                    "paths": ["src"],
                }],
            }],
        }), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args):
        return subprocess.run(
            ["git", "-C", str(self.seed), *args],
            capture_output=True, text=True, check=True,
        )

    def rev_parse(self, ref):
        return self.git("rev-parse", ref).stdout.strip()

    def commit_change(self, path, content, message):
        target = self.seed / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-m", message)
        return self.rev_parse("HEAD")

    def run_watchlist(self, *args, env=None):
        run_env = dict(os.environ)
        run_env.pop("TELEGRAM_BOT_TOKEN", None)
        run_env.pop("TELEGRAM_CHAT_ID", None)
        if env:
            run_env.update(env)
        return subprocess.run(
            [
                sys.executable, str(WATCH),
                "--watchlist", str(self.watchlist),
                "--state", str(self.state),
                "--out-root", str(self.out),
                *args,
            ],
            cwd=self.root,
            env=run_env,
            capture_output=True,
            text=True,
        )

    def state_entry(self):
        return json.loads(self.state.read_text(encoding="utf-8"))["programs"]["acme-core"]

    def test_baseline_then_new_commit_alerts_once(self):
        result = self.run_watchlist("--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["checked"], 1)
        self.assertEqual(payload["notified"], [])
        self.assertEqual(payload["initialized"][0]["slug"], "acme-core")
        self.assertEqual(self.state_entry()["seen_commit"], self.base_sha)

        new_sha = self.commit_change(
            "src/Vault.sol",
            "contract Vault {\n"
            "    address owner;\n"
            "    function deposit(uint256 amount) external {\n"
            "        require(msg.sender == owner, \"auth\");\n"
            "        amount += 1;\n"
            "    }\n"
            "}\n",
            "add owner auth",
        )
        result = self.run_watchlist("--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["checked"], 1)
        self.assertEqual(payload["notified"][0], {"slug": "acme-core", "delivery": "stdout"})
        message = payload["messages"]["acme-core"]
        self.assertIn("Acme Protocol (acme-core) - new source changes", message)
        self.assertIn("add owner auth", message)
        self.assertIn("ACCESS_CONTROL", message)
        self.assertIn("src/Vault.sol", message)
        self.assertTrue((self.out / "acme-core" / "diff-preflight.md").exists())
        self.assertTrue((self.out / "acme-core" / "diff-preflight.json").exists())
        entry = self.state_entry()
        self.assertEqual(entry["seen_commit"], new_sha)
        self.assertEqual(entry["notified_fingerprint"], entry["fingerprint"])
        self.assertEqual(entry["delivery"], "stdout")

        result = self.run_watchlist("--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["notified"], [])
        self.assertEqual(payload["unchanged"][0]["reason"], "no new commits")

    def test_out_of_scope_source_and_docs_advance_without_alert(self):
        self.assertEqual(self.run_watchlist("--json").returncode, 0)
        commit_sha = self.commit_change("other/Extra.sol", "contract Extra {}\n", "out of scope contract")
        result = self.run_watchlist("--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["notified"], [])
        self.assertEqual(payload["unchanged"][0]["reason"], "no changed source files")
        self.assertEqual(self.state_entry()["seen_commit"], commit_sha)

        commit_sha = self.commit_change("README.md", "docs\n", "docs only")
        result = self.run_watchlist("--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["notified"], [])
        self.assertEqual(payload["unchanged"][0]["reason"], "no changed source files")
        self.assertEqual(self.state_entry()["seen_commit"], commit_sha)

    def test_fresh_dry_run_does_not_create_state(self):
        result = self.run_watchlist("--dry-run", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["initialized"][0]["slug"], "acme-core")
        self.assertFalse(self.state.exists())

    def test_dry_run_does_not_advance_seen_commit(self):
        self.assertEqual(self.run_watchlist("--json").returncode, 0)
        new_sha = self.commit_change(
            "src/Vault.sol",
            "contract Vault {\n"
            "    address owner;\n"
            "    function deposit(uint256 amount) external {\n"
            "        require(msg.sender == owner, \"auth\");\n"
            "        amount += 1;\n"
            "    }\n"
            "}\n",
            "dry run alert",
        )
        result = self.run_watchlist("--dry-run", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["notified"][0]["delivery"], "dry-run")
        self.assertEqual(self.state_entry()["seen_commit"], self.base_sha)
        self.assertNotIn("notified_fingerprint", self.state_entry())

        result = self.run_watchlist("--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["notified"][0]["delivery"], "stdout")
        self.assertEqual(self.state_entry()["seen_commit"], new_sha)

    def test_telegram_failure_queues_alert_and_next_run_retries(self):
        self.assertEqual(self.run_watchlist("--json").returncode, 0)
        new_sha = self.commit_change(
            "src/Vault.sol",
            "contract Vault {\n"
            "    address owner;\n"
            "    function deposit(uint256 amount) external {\n"
            "        require(msg.sender == owner, \"auth\");\n"
            "        amount += 1;\n"
            "    }\n"
            "}\n",
            "telegram retry change",
        )
        env = {"TELEGRAM_BOT_TOKEN": "TEST_TOKEN", "TELEGRAM_CHAT_ID": "12345"}
        result = self.run_watchlist(
            "--telegram-api-base", "http://127.0.0.1:1", "--json",
            "--telegram-max-attempts", "1", "--telegram-retry-delay", "0",
            env=env,
        )
        self.assertEqual(result.returncode, 1)
        payload = json.loads(result.stdout)
        self.assertIn("telegram send failed", payload["errors"][0]["error"])
        entry = self.state_entry()
        self.assertEqual(entry["seen_commit"], new_sha)
        self.assertEqual(entry["delivery"], "pending")
        state = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual(len(state["pending"]), 1)
        self.assertEqual(state["pending"][0]["slug"], "acme-core")
        self.assertNotIn("notified_fingerprint", entry)

        Handler.requests = []
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base_url = f"http://127.0.0.1:{server.server_port}"
            result = self.run_watchlist("--telegram-api-base", base_url, "--json", env=env)
            self.assertEqual(result.returncode, 0, result.stderr)
            payload = json.loads(result.stdout)
            self.assertEqual(payload["notified"][0]["delivery"], "telegram")
            self.assertEqual(len(Handler.requests), 1)
            entry = self.state_entry()
            self.assertEqual(entry["seen_commit"], new_sha)
            self.assertEqual(entry["delivery"], "telegram")
            self.assertEqual(entry["notified_fingerprint"], entry["fingerprint"])
            state = json.loads(self.state.read_text(encoding="utf-8"))
            self.assertEqual(state["pending"], [])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_telegram_retries_immediately_within_same_run(self):
        self.assertEqual(self.run_watchlist("--json").returncode, 0)
        self.commit_change(
            "src/Vault.sol",
            "contract Vault {\n"
            "    address owner;\n"
            "    function deposit(uint256 amount) external {\n"
            "        require(msg.sender == owner, \"auth\");\n"
            "        amount += 1;\n"
            "    }\n"
            "}\n",
            "transient telegram failure",
        )
        Handler.requests = []
        Handler.failures_remaining = 1
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            env = {"TELEGRAM_BOT_TOKEN": "TEST_TOKEN", "TELEGRAM_CHAT_ID": "12345"}
            base_url = f"http://127.0.0.1:{server.server_port}"
            result = self.run_watchlist(
                "--telegram-api-base", base_url, "--json",
                "--telegram-max-attempts", "3", "--telegram-retry-delay", "0",
                env=env,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            payload = json.loads(result.stdout)
            self.assertEqual(len(Handler.requests), 2)
            self.assertEqual(payload["notified"][0]["delivery"], "telegram")
            entry = self.state_entry()
            self.assertEqual(entry["delivery"], "telegram")
            state = json.loads(self.state.read_text(encoding="utf-8"))
            self.assertEqual(state["pending"], [])
        finally:
            Handler.failures_remaining = 0
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


class WatchlistFileTests(unittest.TestCase):
    def test_repo_watchlist_is_valid_and_active(self):
        path = ROOT / "skills" / "target-intel" / "watchlist.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["schema_version"], 1)
        programs = data["programs"]
        self.assertTrue(programs)
        slugs = set()
        watch_ids = set()
        repo_count = 0
        for program in programs:
            slug = program["slug"]
            self.assertNotIn(slug, slugs)
            slugs.add(slug)
            self.assertEqual(program["status"], "active")
            for field in ("name", "policy_url", "submission_route", "payout",
                          "payout_evidence", "scope"):
                self.assertTrue(str(program.get(field, "")).strip(), (slug, field))
            for repo in program.get("diff_repos") or []:
                repo_count += 1
                self.assertTrue(repo.get("repo", "").startswith("https://"), (slug, repo))
                self.assertTrue(repo.get("branch", "").strip(), (slug, repo))
                extensions = repo.get("extensions", "").split(",")
                self.assertTrue(extensions)
                for extension in extensions:
                    self.assertTrue(extension.startswith("."), (slug, extension))
                self.assertTrue(repo.get("paths"), (slug, repo))
                watch_id = repo.get("id", "")
                self.assertRegex(watch_id, r"^[a-z0-9][a-z0-9-]*$")
                self.assertNotIn(watch_id, watch_ids)
                watch_ids.add(watch_id)
        self.assertGreater(repo_count, 0)


if __name__ == "__main__":
    unittest.main()
