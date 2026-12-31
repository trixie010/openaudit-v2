import contextlib
import importlib.util
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "skills" / "openaudit" / "scripts" / "watch_upgrades.py"

spec = importlib.util.spec_from_file_location("watch_upgrades", SCRIPT)
wu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wu)

PROXY = "0x" + "a" * 40
IMPL1 = "0x" + "1" * 40
IMPL2 = "0x" + "2" * 40
IMPL3 = "0x" + "3" * 40
BEACON = "0x" + "b" * 40


def word(addr):
    return "0x" + "0" * 24 + addr[2:]


class FakeRpc:
    def __init__(self, state):
        self.state = state
        self.calls = []

    def storage(self, address, slot):
        self.calls.append(("storage", address.lower(), slot))
        if slot == wu.ai.EIP1967_IMPL:
            return word(self.state.get("impl", IMPL1))
        if slot == wu.ai.EIP1967_BEACON:
            return word(self.state.get("beacon", BEACON))
        if slot == wu.ai.EIP1822_PROXIABLE:
            return word(self.state.get("impl", IMPL1))
        return "0x" + "0" * 64

    def code(self, address):
        self.calls.append(("code", address.lower()))
        return self.state.get("code", "0x")

    def eth_call(self, to, data):
        self.calls.append(("eth_call", to.lower(), data))
        return word(self.state.get("impl", IMPL1))


class UpgradeWatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = self.root / "programs"
        self.store.mkdir()
        self.chains = self.root / "chains.json"
        self.chains.write_text(json.dumps({
            "1": {"name": "ethereum", "rpc_env": "TEST_RPC_URL", "public_rpc": ""},
        }), encoding="utf-8")
        self.watchlist = self.root / "watchlist.json"
        self.watchlist.write_text(json.dumps({
            "programs": [{
                "slug": "demo",
                "name": "Demo",
                "status": "active",
                "contracts": [{
                    "value": PROXY,
                    "chain": "ethereum",
                    "proxy_type": "eip1967",
                    "implementation": IMPL1,
                    "label": "Vault",
                }],
            }]
        }), encoding="utf-8")
        self.state = self.root / "state.json"
        self.rpc_state = {"impl": IMPL1}
        self.sent = []
        self.send_error = None
        self.send_failures = 0

    def tearDown(self):
        self.tmp.cleanup()

    def fake_rpc(self, url, timeout=30.0):
        self.rpc_url_seen = url
        return FakeRpc(self.rpc_state)

    def fake_send(self, api_base, token, chat_id, message):
        if self.send_failures > 0:
            self.send_failures -= 1
            raise RuntimeError("transient telegram failure")
        if self.send_error:
            raise self.send_error
        self.sent.append((api_base, token, chat_id, message))

    def run_main(self, extra=(), env=None):
        args = [
            "--store", str(self.store),
            "--watchlist", str(self.watchlist),
            "--chains", str(self.chains),
            "--state", str(self.state),
            "--json",
            *extra,
        ]
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(wu, "JsonRpc", side_effect=self.fake_rpc), \
             mock.patch.object(wu, "send_telegram", side_effect=self.fake_send), \
             mock.patch.dict(os.environ, env or {}, clear=False), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            if env is not None:
                for key in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "TEST_RPC_URL"):
                    if key not in env:
                        os.environ.pop(key, None)
            rc = wu.main(args)
        payload = json.loads(out.getvalue()) if out.getvalue().strip() else {}
        return rc, payload, out.getvalue(), err.getvalue()

    def test_baseline_then_change_alerts_and_updates_state(self):
        rc, payload, _, _ = self.run_main(env={
            "TEST_RPC_URL": "https://rpc.example/secret-key",
            "TELEGRAM_BOT_TOKEN": "token",
            "TELEGRAM_CHAT_ID": "chat",
        })
        self.assertEqual(rc, 0)
        self.assertEqual(payload["checked"], 1)
        self.assertEqual(len(payload["initialized"]), 1)
        self.assertEqual(payload["alerts"], [])
        self.assertEqual(self.sent, [])
        state = json.loads(self.state.read_text())
        key = f"demo|ethereum|{PROXY}"
        self.assertEqual(state["watches"][key]["implementation"], IMPL1)

        self.rpc_state["impl"] = IMPL2
        rc, payload, _, _ = self.run_main(env={
            "TEST_RPC_URL": "https://rpc.example/secret-key",
            "TELEGRAM_BOT_TOKEN": "token",
            "TELEGRAM_CHAT_ID": "chat",
        })
        self.assertEqual(rc, 0)
        self.assertEqual(len(payload["alerts"]), 1)
        alert = payload["alerts"][0]
        self.assertEqual(alert["previous_implementation"], IMPL1)
        self.assertEqual(alert["implementation"], IMPL2)
        self.assertEqual(alert["delivery"], "telegram")
        self.assertEqual(len(self.sent), 1)
        message = self.sent[0][3]
        self.assertIn("proxy implementation changed", message)
        self.assertIn(PROXY, message)
        self.assertIn("Vault", message)
        self.assertIn("ethereum", message)
        self.assertIn(f"{IMPL1} -> {IMPL2}", message)
        self.assertNotIn("secret-key", message)
        state = json.loads(self.state.read_text())
        self.assertEqual(state["watches"][key]["implementation"], IMPL2)
        self.assertEqual(state["watches"][key]["previous_implementation"], IMPL1)

        rc, payload, _, _ = self.run_main(env={
            "TEST_RPC_URL": "https://rpc.example/secret-key",
            "TELEGRAM_BOT_TOKEN": "token",
            "TELEGRAM_CHAT_ID": "chat",
        })
        self.assertEqual(rc, 0)
        self.assertEqual(len(payload["unchanged"]), 1)
        self.assertEqual(payload["alerts"], [])
        self.assertEqual(len(self.sent), 1)

    def test_telegram_failure_queues_alert_and_retries_next_run(self):
        env = {
            "TEST_RPC_URL": "https://rpc.example/secret-key",
            "TELEGRAM_BOT_TOKEN": "token",
            "TELEGRAM_CHAT_ID": "chat",
        }
        self.run_main(env=env)
        self.rpc_state["impl"] = IMPL2
        self.send_error = RuntimeError("telegram down")
        rc, payload, _, _ = self.run_main(
            extra=("--telegram-max-attempts", "1", "--telegram-retry-delay", "0"),
            env=env,
        )
        self.assertEqual(rc, 1)
        self.assertEqual(len(payload["errors"]), 1)
        self.assertEqual(payload["alerts"], [])
        state = json.loads(self.state.read_text())
        key = f"demo|ethereum|{PROXY}"
        self.assertEqual(state["watches"][key]["implementation"], IMPL2)
        self.assertEqual(state["watches"][key]["delivery"], "pending")
        self.assertIn("telegram send failed", state["watches"][key]["last_error"])
        self.assertEqual(len(state["pending"]), 1)

        self.send_error = None
        rc, payload, _, _ = self.run_main(env=env)
        self.assertEqual(rc, 0)
        self.assertEqual(len(payload["alerts"]), 1)
        self.assertEqual(payload["alerts"][0]["implementation"], IMPL2)
        self.assertEqual(payload["alerts"][0]["delivery"], "telegram")
        self.assertEqual(len(self.sent), 1)
        state = json.loads(self.state.read_text())
        self.assertEqual(state["watches"][key]["implementation"], IMPL2)
        self.assertEqual(state["watches"][key]["last_error"], "")
        self.assertEqual(state["pending"], [])

    def test_telegram_retries_immediately_within_same_run(self):
        env = {
            "TEST_RPC_URL": "https://rpc.example/secret-key",
            "TELEGRAM_BOT_TOKEN": "token",
            "TELEGRAM_CHAT_ID": "chat",
        }
        self.run_main(env=env)
        self.rpc_state["impl"] = IMPL2
        self.send_failures = 1
        rc, payload, _, _ = self.run_main(
            extra=("--telegram-max-attempts", "3", "--telegram-retry-delay", "0"),
            env=env,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(len(payload["alerts"]), 1)
        self.assertEqual(payload["alerts"][0]["delivery"], "telegram")
        self.assertEqual(len(self.sent), 1)
        state = json.loads(self.state.read_text())
        key = f"demo|ethereum|{PROXY}"
        self.assertEqual(state["watches"][key]["implementation"], IMPL2)
        self.assertEqual(state["watches"][key]["delivery"], "telegram")
        self.assertEqual(state["pending"], [])

    def test_dry_run_alerts_without_mutating_state_or_sending(self):
        env = {
            "TEST_RPC_URL": "https://rpc.example/secret-key",
            "TELEGRAM_BOT_TOKEN": "token",
            "TELEGRAM_CHAT_ID": "chat",
        }
        self.run_main(env=env)
        self.rpc_state["impl"] = IMPL2
        rc, payload, stdout, _ = self.run_main(extra=("--dry-run",), env=env)
        self.assertEqual(rc, 0)
        self.assertEqual(payload["alerts"][0]["delivery"], "dry-run")
        self.assertEqual(self.sent, [])
        self.assertIn("proxy implementation changed", stdout)
        state = json.loads(self.state.read_text())
        key = f"demo|ethereum|{PROXY}"
        self.assertEqual(state["watches"][key]["implementation"], IMPL1)

    def test_missing_rpc_is_reported_without_leaking(self):
        self.chains.write_text(json.dumps({
            "1": {"name": "ethereum", "rpc_env": "TEST_RPC_URL", "public_rpc": ""},
        }), encoding="utf-8")
        rc, payload, _, err = self.run_main(env={})
        self.assertEqual(rc, 1)
        self.assertEqual(len(payload["errors"]), 1)
        self.assertIn("missing RPC URL: set $TEST_RPC_URL", payload["errors"][0]["error"])

    def test_tracker_record_with_proxy_metadata_is_watched(self):
        record = {
            "slug": "rec",
            "name": "Rec",
            "status": "active",
            "scopes": [{
                "kind": "contract",
                "value": PROXY,
                "chain": "1",
                "proxy_type": "eip1967",
                "implementation": IMPL1,
                "label": "RecVault",
            }],
        }
        (self.store / "rec.json").write_text(json.dumps(record), encoding="utf-8")
        args = [
            "--store", str(self.store), "--chains", str(self.chains),
            "--state", str(self.state), "--json",
        ]
        out = io.StringIO()
        with mock.patch.object(wu, "JsonRpc", side_effect=self.fake_rpc), \
             mock.patch.object(wu, "send_telegram", side_effect=self.fake_send), \
             mock.patch.dict(os.environ, {"TEST_RPC_URL": "https://rpc.example"}, clear=False), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            rc = wu.main(args)
        self.assertEqual(rc, 0)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["checked"], 1)
        self.assertEqual(payload["initialized"][0]["implementation"], IMPL1)

    def test_fresh_dry_run_does_not_create_state(self):
        rc, payload, _, _ = self.run_main(
            extra=("--dry-run",),
            env={"TEST_RPC_URL": "https://rpc.example", "TELEGRAM_BOT_TOKEN": "t",
                 "TELEGRAM_CHAT_ID": "c"},
        )
        self.assertEqual(rc, 0)
        self.assertEqual(len(payload["initialized"]), 1)
        self.assertFalse(self.state.exists())

    def test_no_watches_logs_note_and_succeeds(self):
        self.watchlist.write_text(json.dumps({"programs": []}), encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = wu.main([
                "--store", str(self.store), "--watchlist", str(self.watchlist),
                "--chains", str(self.chains), "--state", str(self.state), "--json",
            ])
        self.assertEqual(rc, 0)
        self.assertIn("nothing to poll", err.getvalue())
        self.assertEqual(json.loads(out.getvalue())["checked"], 0)

    def test_read_implementation_variants(self):
        rpc = FakeRpc({"impl": IMPL2, "beacon": BEACON})
        self.assertEqual(wu.read_implementation(rpc, PROXY, "eip1967"), (IMPL2, None))
        impl, beacon = wu.read_implementation(rpc, PROXY, "eip1967-beacon")
        self.assertEqual(impl, IMPL2)
        self.assertEqual(beacon, BEACON)
        self.assertEqual(wu.read_implementation(rpc, PROXY, "eip1822"), (IMPL2, None))
        prefix = wu.ai.EIP1167_PREFIX
        rpc.state["code"] = prefix + IMPL2[2:] + "5af43d82803e903d91602b57fd5bf3"
        self.assertEqual(wu.read_implementation(rpc, PROXY, "eip1167"), (IMPL2, None))
        rpc.state["code"] = "0x6000"
        self.assertEqual(wu.read_implementation(rpc, PROXY, "eip1167"), (None, None))
        with self.assertRaises(ValueError):
            wu.read_implementation(rpc, PROXY, "diamond")

    def test_watchlist_filters_status_and_invalid_address(self):
        data = json.loads(self.watchlist.read_text())
        data["programs"].append({
            "slug": "paused",
            "name": "Paused",
            "status": "paused",
            "contracts": [{"value": PROXY, "chain": "1", "proxy_type": "eip1967"}],
        })
        self.watchlist.write_text(json.dumps(data), encoding="utf-8")
        watches = wu.watches_from_watchlist(self.watchlist)
        self.assertEqual([w["slug"] for w in watches], ["demo"])
        self.assertEqual(watches[0]["address"], PROXY.lower())

        data["programs"][0]["contracts"][0]["value"] = "not-an-address"
        self.watchlist.write_text(json.dumps(data), encoding="utf-8")
        rc, payload, _, _ = self.run_main(env={"TEST_RPC_URL": "https://rpc.example"})
        self.assertEqual(rc, 1)
        self.assertTrue(any("invalid contract address" in e["error"] for e in payload["errors"]))

    def test_build_message_includes_run_link(self):
        watch = {
            "slug": "demo", "name": "Demo", "address": PROXY,
            "chain": "1", "proxy_type": "eip1967", "label": "Vault",
        }
        with mock.patch.dict(os.environ, {
            "GITHUB_SERVER_URL": "https://github.com",
            "GITHUB_REPOSITORY": "org/repo",
            "GITHUB_RUN_ID": "123",
        }, clear=False):
            msg = wu.build_message(watch, IMPL1, IMPL2, "", "")
        self.assertIn("https://github.com/org/repo/actions/runs/123", msg)


if __name__ == "__main__":
    unittest.main()
