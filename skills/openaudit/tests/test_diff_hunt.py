import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DIFF_HUNT = ROOT / "skills" / "openaudit" / "scripts" / "diff_hunt.py"


class DiffHuntTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "user.name", "Test")
        (self.repo / "src").mkdir()
        (self.repo / "test").mkdir()
        (self.repo / "src" / "Vault.sol").write_text(
            "contract Vault {\n"
            "    mapping(address => uint256) balances;\n"
            "    address owner;\n"
            "    address implementation;\n"
            "    function deposit(uint256 amount) external {\n"
            "        balances[msg.sender] += amount;\n"
            "    }\n"
            "    function withdraw(uint256 amount) external {\n"
            "        require(balances[msg.sender] >= amount);\n"
            "        balances[msg.sender] -= amount;\n"
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "Unchanged.sol").write_text(
            "contract Unchanged { function ping() external pure returns (uint256) { return 1; } }\n",
            encoding="utf-8",
        )
        (self.repo / "test" / "Vault.t.sol").write_text(
            "contract VaultTest { function testDeposit() public {} }\n",
            encoding="utf-8",
        )
        self.git("add", ".")
        self.git("commit", "-m", "base")
        self.base = self.git("rev-parse", "HEAD").stdout.strip()

        (self.repo / "src" / "Vault.sol").write_text(
            "contract Vault {\n"
            "    mapping(address => uint256) balances;\n"
            "    address owner;\n"
            "    address implementation;\n"
            "    function deposit(uint256 amount) external {\n"
            "        require(msg.sender == owner, \"auth\");\n"
            "        balances[msg.sender] += amount;\n"
            "    }\n"
            "    function upgradeTo(address impl) external {\n"
            "        implementation = impl;\n"
            "    }\n"
            "    function withdraw(uint256 amount) external {\n"
            "        require(balances[msg.sender] >= amount);\n"
            "        balances[msg.sender] -= amount;\n"
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "Strategy.sol").write_text(
            "contract Strategy {\n"
            "    Vault vault;\n"
            "    function harvest() external {\n"
            "        vault.deposit(1);\n"
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        (self.repo / "test" / "Vault.t.sol").write_text(
            "contract VaultTest { function testUpgrade() public {} }\n",
            encoding="utf-8",
        )
        self.git("add", ".")
        self.git("commit", "-m", "change vault")
        self.head = self.git("rev-parse", "HEAD").stdout.strip()

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args):
        return subprocess.run(
            ["git", "-C", str(self.repo), *args],
            capture_output=True,
            text=True,
            check=True,
        )

    def run_diff(self, *args):
        return subprocess.run(
            [sys.executable, str(DIFF_HUNT), "--slug", "t", "--repo", str(self.repo), *args],
            cwd=self.root,
            capture_output=True,
            text=True,
        )

    def test_changed_functions_risk_tags_and_blast_radius(self):
        scope = self.root / "scope.txt"
        scope.write_text("src/Vault.sol\nsrc/Strategy.sol\n", encoding="utf-8")
        result = self.run_diff(
            "--base", self.base, "--head", self.head,
            "--in-scope-file", str(scope),
            "--out", str(self.root / "preflight.md"),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads((self.root / "preflight.json").read_text(encoding="utf-8"))
        paths = [item["path"] for item in data["files"]]
        self.assertEqual(paths, ["src/Strategy.sol", "src/Vault.sol"])
        self.assertNotIn("test/Vault.t.sol", paths)
        self.assertEqual(data["divergence"]["head_only"], 1)
        vault = next(item for item in data["files"] if item["path"] == "src/Vault.sol")
        changes = {item["name"]: item["change"] for item in vault["changed_functions"]}
        self.assertEqual(changes.get("deposit"), "modified")
        self.assertEqual(changes.get("upgradeTo"), "added")
        self.assertEqual(vault["risk_tags"].get("ACCESS_CONTROL"), 1)
        self.assertIn("INITIALIZATION_UPGRADE", vault["risk_tags"])
        refs = data["blast_radius"].get("deposit", [])
        self.assertTrue(any(ref["file"] == "src/Strategy.sol" for ref in refs), refs)
        md = (self.root / "preflight.md").read_text(encoding="utf-8")
        self.assertIn("Diff-hunting preflight - t", md)
        self.assertIn("`deposit`", md)
        self.assertIn("Commits only in head", md)

    def test_scope_file_excludes_non_scope_changed_files(self):
        scope = self.root / "scope.txt"
        scope.write_text("src/Vault.sol\n", encoding="utf-8")
        result = self.run_diff(
            "--base", self.base, "--head", self.head,
            "--in-scope-file", str(scope),
            "--no-blast-radius",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads((self.root / "out" / "t" / "diff-preflight.json").read_text(encoding="utf-8"))
        self.assertEqual([item["path"] for item in data["files"]], ["src/Vault.sol"])
        self.assertIn("src/Strategy.sol", data["excluded_files"])
        self.assertEqual(data["blast_radius"], {})

    def test_invalid_ref_returns_nonzero(self):
        result = self.run_diff("--base", "does-not-exist", "--head", self.head)
        self.assertEqual(result.returncode, 2)
        self.assertIn("diff-hunt", result.stderr)


if __name__ == "__main__":
    unittest.main()
