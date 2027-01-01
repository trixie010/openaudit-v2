import importlib.util
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CHAINS_DIR = ROOT / "skills" / "chains"
CHAINS_JSON = ROOT / "skills" / "openaudit" / "chains.json"
INTAKE = ROOT / "skills" / "openaudit" / "scripts" / "address_intake.py"

GAP_CHAINS = {
    "252": ("fraxtal", "JSON_RPC_FRAXTAL", "https://rpc.frax.com"),
    "2523": ("fraxtal-testnet", "JSON_RPC_FRAXTAL_TESTNET", "https://rpc.testnet.frax.com"),
    "1030": ("conflux-espace", "JSON_RPC_CONFLUX_ESPACE", "https://evm.confluxrpc.com"),
    "71": ("conflux-espace-testnet", "JSON_RPC_CONFLUX_ESPACE_TESTNET", "https://evmtestnet.confluxrpc.com"),
    "143": ("monad", "JSON_RPC_MONAD", "https://rpc.monad.xyz"),
    "10143": ("monad-testnet", "JSON_RPC_MONAD_TESTNET", "https://testnet-rpc.monad.xyz"),
    "5042": ("arc", "JSON_RPC_ARC", "https://rpc.mainnet.arc.io"),
    "5042002": ("arc-testnet", "JSON_RPC_ARC_TESTNET", "https://rpc.testnet.arc.io"),
    "196": ("xlayer", "JSON_RPC_XLAYER", "https://rpc.xlayer.tech"),
    "1952": ("xlayer-testnet", "JSON_RPC_XLAYER_TESTNET", "https://testrpc.xlayer.tech"),
    "99901": ("elysium", "JSON_RPC_ELYSIUM", "https://rpc.elysium.kinetiq.xyz"),
    "99801": ("elysium-testnet", "JSON_RPC_ELYSIUM_TESTNET", "https://testnet-rpc.elysium.kinetiq.xyz"),
    "57073": ("ink", "JSON_RPC_INK", "https://rpc-gel.inkonchain.com"),
    "763373": ("ink-testnet", "JSON_RPC_INK_TESTNET", "https://rpc-gel-sepolia.inkonchain.com"),
    "7777777": ("zora", "JSON_RPC_ZORA", "https://rpc.zora.energy"),
    "999999999": ("zora-testnet", "JSON_RPC_ZORA_TESTNET", "https://sepolia.rpc.zora.energy"),
}

REQUIRED_CHAIN_FIELDS = {
    "name", "rpc_env", "sourcify", "etherscan", "blockscout",
    "rpc_logs", "forge_clone", "ityfuzz", "public_rpc",
}


class ChainProfileTests(unittest.TestCase):
    def test_gap_chains_registered_and_resolvable(self):
        data = json.loads(CHAINS_JSON.read_text(encoding="utf-8"))
        for cid, (name, rpc_env, public_rpc) in GAP_CHAINS.items():
            self.assertIn(cid, data, cid)
            cfg = data[cid]
            self.assertEqual(cfg["name"], name)
            self.assertEqual(cfg["rpc_env"], rpc_env)
            self.assertEqual(cfg["public_rpc"], public_rpc)
            self.assertTrue(REQUIRED_CHAIN_FIELDS.issubset(cfg.keys()), cid)
            self.assertIsNone(cfg["forge_clone"], cid)
            self.assertIsNone(cfg["ityfuzz"], cid)

        # Backend choices with known public-endpoint limits.
        self.assertFalse(data["5042"]["rpc_logs"])   # Arc max 10k blocks per log query
        self.assertTrue(data["5042"]["etherscan"])
        self.assertFalse(data["71"]["sourcify"])     # not in Sourcify's chain list
        self.assertTrue(data["143"]["etherscan"])
        self.assertTrue(data["10143"]["etherscan"])
        self.assertTrue(data["2523"]["sourcify"])

        spec = importlib.util.spec_from_file_location("address_intake_test", INTAKE)
        ai = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ai)
        chains = ai.load_chains(CHAINS_JSON)
        for cid, (name, _, _) in GAP_CHAINS.items():
            self.assertEqual(ai.resolve_chain(cid, chains), cid)
            self.assertEqual(ai.resolve_chain(name, chains), cid)
            self.assertTrue(chains[cid].get("public_rpc"))

    def test_router_links_all_reference_profiles(self):
        router = CHAINS_DIR / "SKILL.md"
        text = router.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\n"))
        self.assertIn("name: chains", text)
        links = sorted(set(re.findall(r"\((references/[a-z0-9-]+\.md)\)", text)))
        self.assertGreaterEqual(len(links), 14)
        for rel in links:
            path = CHAINS_DIR / rel
            self.assertTrue(path.is_file(), rel)
            body = path.read_text(encoding="utf-8")
            self.assertGreater(len(body), 500, rel)
            self.assertIn("Safety", body, rel)
            self.assertIn("Source basis", body, rel)

    def test_no_secret_examples_in_profiles(self):
        forbidden = [
            "PRIVATE_KEY=",
            "process.env.PRIVATE_KEY",
            "STARKNET_PRIVATE_KEY=",
        ]
        for path in sorted((CHAINS_DIR / "references").glob("*.md")):
            text = path.read_text(encoding="utf-8")
            for needle in forbidden:
                self.assertNotIn(needle, text, f"{path.name}: {needle}")


if __name__ == "__main__":
    unittest.main()
