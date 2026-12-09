import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
KB_KRITT = ROOT / "skills" / "openaudit" / "templates" / "kb_kritt.py"


class ScopeFilterTest(unittest.TestCase):
    """Out-of-scope families must not enter the queue when a short function name
    collides with an in-scope contract (e.g. Airdrop.claim vs DevFund.claim)."""

    def test_short_name_collision_does_not_leak_out_of_scope_family(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            db = sqlite3.connect(ws / "chainscope.db")
            db.executescript(
                """
                create table nodes (
                  id text primary key, label text, type text, visibility text,
                  file text, line_start integer, metadata text
                );
                create table edges (source text, target text, relation text);
                """
            )
            nodes = [
                ("A::userInfo", "Airdrop.userInfo", "state", "", "contracts/Airdrop/Airdrop.sol", 18, ""),
                ("A::add", "Airdrop.addUserAmount", "function", "external", "contracts/Airdrop/Airdrop.sol", 48, ""),
                ("A::claim", "Airdrop.claim", "function", "external", "contracts/Airdrop/Airdrop.sol", 67, ""),
                ("D::total", "DevFund.totalDevWeight", "state", "", "contracts/DevFund/DevFund.sol", 10, ""),
                ("D::claim", "DevFund.claim", "function", "external", "contracts/DevFund/DevFund.sol", 61, ""),
            ]
            db.executemany("insert into nodes values (?,?,?,?,?,?,?)", nodes)
            db.executemany(
                "insert into edges values (?,?,?)",
                [("A::add", "A::userInfo", "writes_state"),
                 ("A::claim", "A::userInfo", "writes_state")],
            )
            db.commit()
            db.close()

            (ws / "functions.csv").write_text(
                "function,file,line,visibility,modifiers,in_scope\n"
                "Airdrop.addUserAmount,contracts/Airdrop/Airdrop.sol,48,external,,false\n"
                "Airdrop.claim,contracts/Airdrop/Airdrop.sol,67,external,,false\n"
                "DevFund.claim,contracts/DevFund/DevFund.sol,61,external,,true\n"
            )
            (ws / "reconciliation.md").write_text("")
            (ws / "invariants.md").write_text("")
            (ws / "in-scope-files.txt").write_text("contracts/DevFund/DevFund.sol\n")

            proc = subprocess.run(
                [sys.executable, str(KB_KRITT),
                 "--db", str(ws / "chainscope.db"),
                 "--functions", str(ws / "functions.csv"),
                 "--reconciliation", str(ws / "reconciliation.md"),
                 "--invariants", str(ws / "invariants.md"),
                 "--out", str(ws / "kritt.md"),
                 "--in-scope-file", str(ws / "in-scope-files.txt")],
                capture_output=True, text=True, check=True,
            )
            ledger = (ws / "kritt.md").read_text()
            self.assertNotIn("contracts/Airdrop/Airdrop.sol::userInfo", ledger)
            self.assertIn("out-of-scope families excluded", ledger)
            self.assertIn("0 in-scope M", proc.stdout)


if __name__ == "__main__":
    unittest.main()
