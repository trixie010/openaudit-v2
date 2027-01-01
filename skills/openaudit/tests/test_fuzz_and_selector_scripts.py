import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
FUZZ = ROOT / "skills" / "openaudit" / "scripts" / "onchain_fuzz.sh"
SELECTOR = ROOT / "skills" / "openaudit" / "scripts" / "selector_diff.py"

spec = importlib.util.spec_from_file_location("selector_diff", SELECTOR)
sd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sd)

TARGET_A = "0x" + "1" * 40
TARGET_B = "0x" + "2" * 40
SECRET_RPC = "https://rpc.example/v2/SECRET-KEY"


class OnchainFuzzDryRunTests(unittest.TestCase):
    def run_fuzz(self, *args, env=None):
        merged = dict(os.environ)
        merged.update(env or {})
        return subprocess.run(
            ["bash", str(FUZZ), *args],
            capture_output=True, text=True, env=merged,
        )

    def test_known_chain_dry_run_prints_command_and_never_leaks_rpc(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self.run_fuzz(
                "--slug", "demo", "--chain", "1",
                "--target", f"{TARGET_A},{TARGET_B}",
                "--block", "21000000", "--rpc-url", SECRET_RPC,
                "--dry-run", env={"OUT": tmp},
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(
                f"chain=ethereum id=1 block=21000000 targets={TARGET_A},{TARGET_B} engine=ityfuzz",
                result.stdout,
            )
            self.assertIn("-c eth", result.stdout)
            self.assertIn("-b 21000000", result.stdout)
            self.assertIn("-t ", result.stdout)
            self.assertNotIn("SECRET-KEY", result.stdout + result.stderr)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_custom_chain_dry_run_uses_pinned_anvil_fork(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self.run_fuzz(
                "--slug", "rh", "--chain", "robinhood",
                "--target", TARGET_A, "--block", "123456",
                "--rpc-url", SECRET_RPC, "--dry-run", env={"OUT": tmp},
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("chain=robinhood id=4663 block=123456", result.stdout)
            self.assertIn("anvil --fork-url <rpc> --fork-block-number 123456", result.stdout)
            self.assertIn("-c local -b 123456", result.stdout)
            self.assertNotIn("SECRET-KEY", result.stdout + result.stderr)

    def test_gap_chain_dry_run_uses_public_rpc_and_anvil_fork(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {**os.environ, "OUT": tmp, "JSON_RPC_ZORA": ""}
            result = subprocess.run(
                [
                    "bash", str(FUZZ), "--slug", "zora-demo", "--chain", "zora",
                    "--target", TARGET_A, "--block", "123456", "--dry-run",
                ],
                capture_output=True, text=True, env=env,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("chain=zora id=7777777 block=123456", result.stdout)
            self.assertIn("anvil --fork-url <rpc> --fork-block-number 123456", result.stdout)
            self.assertIn("-c local -b 123456", result.stdout)
            self.assertNotIn("https://rpc.zora.energy", result.stdout + result.stderr)

    def test_live_run_redacts_api_key_and_rpc_in_output_and_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_bin = tmp_path / "bin"
            fake_bin.mkdir()
            fake_ity = fake_bin / "ityfuzz"
            fake_ity.write_text(
                "#!/usr/bin/env bash\n"
                "echo \"args=$*\"\n"
                "echo \"rpc=$ETH_RPC_URL\"\n",
                encoding="utf-8",
            )
            fake_ity.chmod(0o755)
            out_dir = tmp_path / "out"
            env = {
                "PATH": f"{fake_bin}:{os.environ.get('PATH', '')}",
                "OUT": str(out_dir),
                "ETHERSCAN_API_KEY": "SECRET_API_KEY_123",
            }
            result = subprocess.run(
                [
                    "bash", str(FUZZ), "--slug", "demo", "--chain", "1",
                    "--target", TARGET_A, "--block", "21000000",
                    "--rpc-url", SECRET_RPC, "--timeout", "5",
                ],
                capture_output=True, text=True, env={**os.environ, **env},
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            combined = result.stdout + result.stderr + (
                out_dir / "run.log"
            ).read_text(encoding="utf-8")
            self.assertNotIn("SECRET_API_KEY_123", combined)
            self.assertNotIn("SECRET-KEY", combined)
            self.assertIn("-k <key>", combined)
            self.assertIn("<rpc>", combined)

    def test_invalid_inputs_fail_cleanly(self):
        missing_target = self.run_fuzz("--slug", "x", "--dry-run")
        self.assertNotEqual(missing_target.returncode, 0)
        self.assertIn("--target is required", missing_target.stderr)

        unknown_chain = self.run_fuzz(
            "--slug", "x", "--chain", "no-such-chain",
            "--target", TARGET_A, "--block", "1",
            "--rpc-url", SECRET_RPC, "--dry-run",
        )
        self.assertNotEqual(unknown_chain.returncode, 0)
        self.assertIn("could not resolve chain", unknown_chain.stderr)

        with tempfile.TemporaryDirectory() as tmp:
            chains = Path(tmp) / "chains.json"
            chains.write_text(json.dumps({
                "1": {"name": "ethereum", "rpc_env": "OPEN_AUDIT_TEST_MISSING_RPC"},
            }), encoding="utf-8")
            missing_rpc = self.run_fuzz(
                "--slug", "x", "--chain", "1",
                "--target", TARGET_A, "--block", "1", "--dry-run",
                "--chains-file", str(chains),
                env={"OPEN_AUDIT_TEST_MISSING_RPC": ""},
            )
        self.assertNotEqual(missing_rpc.returncode, 0)
        self.assertIn("no RPC:", missing_rpc.stderr)


class SelectorDiffTests(unittest.TestCase):
    def test_canon_type_handles_nested_tuples_and_arrays(self):
        abi_input = {
            "type": "tuple[]",
            "components": [
                {"type": "address"},
                {"type": "tuple", "components": [
                    {"type": "uint256"}, {"type": "bytes"},
                ]},
            ],
        }
        self.assertEqual(sd.canon_type(abi_input), "(address,(uint256,bytes))[]")

    def test_abi_signatures_uses_canonical_tuple_types(self):
        captured = []

        def fake_cast(*args, **kwargs):
            captured.append(args)
            return "0x12345678"

        abi = [{
            "type": "function", "name": "foo",
            "inputs": [{"type": "tuple", "components": [
                {"type": "address"}, {"type": "uint256"},
            ]}],
        }, {"type": "event", "name": "Bar", "inputs": []}]
        with mock.patch.object(sd.ai, "cast_plain", side_effect=fake_cast):
            sigs = sd.abi_signatures(abi)
        self.assertEqual(sigs, {"12345678": "foo((address,uint256))"})
        self.assertEqual(captured, [("sig", "foo((address,uint256))")])

    def test_disasm_selectors_prefers_dispatch_pairs_and_falls_back(self):
        disasm = "\n".join([
            "00000000: PUSH4 0xa9059cbb",
            "00000001: EQ",
            "00000002: PUSH4 0xdeadbeef",
            "00000003: PUSH1 0x00",
        ])

        def fake_cast(*args, **kwargs):
            return disasm

        with mock.patch.object(sd.ai, "cast_plain", side_effect=fake_cast):
            found, heuristic = sd.disasm_selectors("0x6000")
        self.assertFalse(heuristic)
        self.assertEqual(set(found), {"a9059cbb"})

        no_pair = "00000000: PUSH4 0xdeadbeef\n00000001: PUSH1 0x00"
        with mock.patch.object(sd.ai, "cast_plain", return_value=no_pair):
            found, heuristic = sd.disasm_selectors("0x6000")
        self.assertTrue(heuristic)
        self.assertEqual(set(found), {"deadbeef"})

    def test_main_reports_bytecode_only_selectors_and_writes_reports(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            abi_path = root / "abi.json"
            abi_path.write_text(json.dumps([
                {"type": "function", "name": "transfer",
                 "inputs": [{"type": "address"}, {"type": "uint256"}]},
                {"type": "function", "name": "approve",
                 "inputs": [{"type": "address"}, {"type": "uint256"}]},
            ]), encoding="utf-8")
            out_dir = root / "out"

            def fake_cast(*args, **kwargs):
                sig = args[1]
                return {
                    "transfer(address,uint256)": "0xa9059cbb",
                    "approve(address,uint256)": "0x095ea7b3",
                }[sig]

            stdout = io.StringIO()
            with mock.patch.object(sd.ai, "cast_plain", side_effect=fake_cast), \
                 mock.patch.object(sd, "evmole_selectors", return_value={
                     "a9059cbb": {"args": "address,uint256", "mutability": "nonpayable"},
                     "deadbeef": {"args": "", "mutability": "payable"},
                 }), \
                 redirect_stdout(stdout):
                rc = sd.main([
                    "--code", "0x6000", "--abi", str(abi_path),
                    "--out", str(out_dir), "--slug", "demo", "--json",
                ])
            self.assertEqual(rc, 0)
            payload = json.loads(stdout.getvalue())
            self.assertEqual(payload["source"], "evmole")
            self.assertEqual(
                [row["selector"] for row in payload["bytecode_only"]],
                ["0xdeadbeef"],
            )
            self.assertEqual(
                [row["selector"] for row in payload["abi_only"]],
                ["0x095ea7b3"],
            )
            self.assertEqual(
                [row["selector"] for row in payload["matched"]],
                ["0xa9059cbb"],
            )
            report = out_dir / "reports" / "selector-diff-demo.md"
            self.assertTrue(report.exists())
            text = report.read_text(encoding="utf-8")
            self.assertIn("In bytecode but NOT in the ABI", text)
            self.assertIn("0xdeadbeef", text)
            self.assertTrue((out_dir / "reports" / "selector-diff-demo.json").exists())


if __name__ == "__main__":
    unittest.main()
