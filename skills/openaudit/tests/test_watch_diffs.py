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

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length).decode("utf-8")
        Handler.requests.append((self.path, body))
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
        state = json.loads(self.state.read_text(encoding="utf-8"))["programs"]["acme"]
        self.assertNotIn("notified_fingerprint", state)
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


if __name__ == "__main__":
    unittest.main()
