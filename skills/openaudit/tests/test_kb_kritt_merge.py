import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MERGE = ROOT / "skills" / "openaudit" / "templates" / "kb_kritt_merge.py"

spec = importlib.util.spec_from_file_location("kb_kritt_merge", MERGE)
kb_kritt_merge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kb_kritt_merge)

LEDGER = """# KRITT question ledger

| id | tier | mechanism | trigger | scope-group | question | evidence | status | refutation |
|---|---|---|---|---|---|---|---|---|
| M001 | M | slot-writer | ATTACKER-DRIVEN | A::balance | can two writers desync? | src/A.sol:1 | UNANSWERED | - |
| M002 | M | gate-bypass | ROUTINE-OPERATION | A::onlyOwner | gate bypass check? | src/A.sol:10 | UNANSWERED | - |
| S001 | S | invariant | AGENT-ASSIGN | kb/invariants.md | can value vanish? | kb/invariants.md | UNANSWERED | - |
| S002 | S | invariant | AGENT-ASSIGN | kb/invariants.md | can supply diverge? | kb/invariants.md | UNANSWERED | - |
"""


LEDGER_UNIFORM = """# KRITT question ledger

| id | tier | mechanism | trigger | scope-group | question | evidence | status | refutation |
|---|---|---|---|---|---|---|---|---|
| M003 | M | slot-writer | BOTH | A::allowedCaller | can the attacker rewrite entropySlots? [uniform guards: onlyOwner setAllowedCaller] | src/A.sol:30 | UNANSWERED | - |
"""


def answer(row_id, status, pipeline="p1", **extra):
    doc = {"row_id": row_id, "status": status, "pipeline": pipeline}
    doc.update(extra)
    return doc


def refuted(line="src/A.sol:10", bypass=None):
    ref = {"blocking_line": line}
    if bypass is not None:
        ref["bypass_check"] = bypass
    return ref


class KrittMergeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = self.tmp.name
        os.makedirs(os.path.join(self.ws, "kb", "kritt-answers"))
        with open(os.path.join(self.ws, "kb", "kritt.md"), "w") as f:
            f.write(LEDGER)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, records):
        with open(os.path.join(self.ws, "kb", "kritt-answers", name), "w") as f:
            for r in records:
                f.write(json.dumps(r) + "\n")

    def ledger(self):
        return open(os.path.join(self.ws, "kb", "kritt.md")).read()

    def report(self):
        with open(os.path.join(self.ws, "kb", "kritt-merge.json")) as f:
            return json.load(f)

    def test_merge_answers_both_tiers(self):
        self.write("p1.jsonl", [
            answer("M001", "ANSWERED", pipeline="p1", finding={
                "id": "F-1", "summary": "slot desync drains", "harm": "LPs lose stake"}),
            answer("M002", "REFUTED", pipeline="p1", refutation=refuted(
                bypass={"attacker_satisfiable": False, "routine_holder": False,
                        "harms_when_authorized": False})),
            answer("S001", "ANSWERED", pipeline="p1", finding={
                "id": "F-2", "summary": "value vanishes", "harm": "users lose funds"}),
            answer("S002", "REFUTED", pipeline="p1", refutation=refuted("src/A.sol:20")),
        ])
        self.write("p2.jsonl", [
            answer("S001", "REFUTED", pipeline="p2", refutation=refuted("src/A.sol:30")),
            answer("S002", "REFUTED", pipeline="p2", refutation=refuted("src/A.sol:31")),
        ])
        self.assertEqual(kb_kritt_merge.merge(self.ws, ["p1", "p2"]), 0)
        text = self.ledger()
        self.assertIn("| M001 |", text)
        self.assertRegex(text, r"\| M001 \|.*\| ANSWERED \| finding: F-1 \|")
        self.assertRegex(text, r"\| M002 \|.*\| REFUTED \| src/A\.sol:10 \[bypass: F/F/F\] \|")
        self.assertRegex(text, r"\| S001 \|.*\| ANSWERED \| see Tier S matrix \|")
        self.assertRegex(text, r"\| S002 \|.*\| REFUTED \| see Tier S matrix \|")
        self.assertNotIn("UNANSWERED", text)
        stats = self.report()
        self.assertEqual(stats["tier_m"], {"ANSWERED": 1, "REFUTED": 1, "UNANSWERED": 0})
        self.assertEqual(stats["tier_s"], {"ANSWERED": 1, "REFUTED": 1, "UNANSWERED": 0})
        self.assertEqual(stats["tier_s_missing"], {})

    def test_check_fails_when_a_pipeline_did_not_answer_tier_s(self):
        self.write("p1.jsonl", [
            answer("M001", "ANSWERED", pipeline="p1", finding={
                "id": "F-1", "summary": "s", "harm": "h"}),
            answer("M002", "REFUTED", pipeline="p1", refutation=refuted(
                bypass={"attacker_satisfiable": False, "routine_holder": False,
                        "harms_when_authorized": False})),
            answer("S001", "ANSWERED", pipeline="p1", finding={
                "id": "F-2", "summary": "s", "harm": "h"}),
            answer("S002", "REFUTED", pipeline="p1", refutation=refuted("src/A.sol:20")),
        ])
        self.assertEqual(kb_kritt_merge.merge(self.ws, ["p1", "p2"], check_only=True), 1)
        self.assertNotIn("BEGIN kritt-merge", self.ledger())

    def test_role_gate_refutation_without_bypass_check_is_rejected(self):
        self.write("p1.jsonl", [
            answer("M002", "REFUTED", pipeline="p1", refutation=refuted("src/A.sol:10")),
        ])
        self.assertEqual(kb_kritt_merge.merge(self.ws, ["p1"], check_only=True), 1)
        self.assertEqual(kb_kritt_merge.merge(self.ws, ["p1"]), 1)
        self.assertRegex(self.ledger(), r"\| M002 \|.*\| UNANSWERED \|")
        self.assertIn("bypass_check", self.ledger())

    def test_uniform_guard_refutation_without_bypass_check_is_rejected(self):
        with open(os.path.join(self.ws, "kb", "kritt.md"), "w") as f:
            f.write(LEDGER_UNIFORM)
        self.write("p1.jsonl", [
            answer("M003", "REFUTED", refutation=refuted("src/A.sol:30")),
        ])
        self.assertEqual(kb_kritt_merge.merge(self.ws, ["p1"], check_only=True), 1)
        self.assertEqual(kb_kritt_merge.merge(self.ws, ["p1"]), 1)
        self.assertRegex(self.ledger(), r"\| M003 \|.*\| UNANSWERED \|")
        self.assertIn("uniform-guard", self.ledger())

    def test_uniform_guard_refutation_with_false_bypass_passes(self):
        with open(os.path.join(self.ws, "kb", "kritt.md"), "w") as f:
            f.write(LEDGER_UNIFORM)
        self.write("p1.jsonl", [
            answer("M003", "REFUTED", refutation=refuted(
                "src/A.sol:30",
                bypass={"attacker_satisfiable": False, "routine_holder": False,
                        "harms_when_authorized": False})),
        ])
        self.assertEqual(kb_kritt_merge.merge(self.ws, ["p1"]), 0)
        self.assertRegex(self.ledger(), r"\| M003 \|.*\| REFUTED \| src/A\.sol:30 \[bypass: F/F/F\]")

    def test_first_terminal_tier_m_answer_wins(self):
        self.write("p1.jsonl", [
            answer("M001", "ANSWERED", pipeline="p1", ts="2026-01-01T00:00:00Z",
                   finding={"id": "F-FIRST", "summary": "s", "harm": "h"}),
            answer("M002", "REFUTED", pipeline="p1", refutation=refuted(
                bypass={"attacker_satisfiable": False, "routine_holder": False,
                        "harms_when_authorized": False})),
            answer("S001", "ANSWERED", pipeline="p1",
                   finding={"id": "F-2", "summary": "s", "harm": "h"}),
            answer("S002", "REFUTED", pipeline="p1", refutation=refuted("src/A.sol:20")),
        ])
        self.write("p2.jsonl", [
            answer("M001", "REFUTED", pipeline="p2", ts="2026-01-02T00:00:00Z",
                   refutation=refuted("src/A.sol:99")),
            answer("S001", "REFUTED", pipeline="p2", refutation=refuted("src/A.sol:21")),
            answer("S002", "REFUTED", pipeline="p2", refutation=refuted("src/A.sol:22")),
        ])
        self.assertEqual(kb_kritt_merge.merge(self.ws, ["p1", "p2"]), 0)
        self.assertIn("finding: F-FIRST", self.ledger())
        self.assertNotIn("src/A.sol:99", self.ledger())
        self.assertTrue(any("duplicate tier-M" in w for w in self.report()["warnings"]))

    def test_answered_without_harm_is_rejected(self):
        self.write("p1.jsonl", [answer(
            "M001", "ANSWERED", pipeline="p1",
            finding={"id": "F-1", "summary": "state corrupted"})])
        self.assertEqual(kb_kritt_merge.merge(self.ws, ["p1"]), 1)
        self.assertRegex(self.ledger(), r"\| M001 \|.*\| UNANSWERED \|")

    def test_unknown_row_id_is_an_error(self):
        self.write("p1.jsonl", [answer(
            "M999", "ANSWERED", pipeline="p1",
            finding={"id": "F-1", "summary": "s", "harm": "h"})])
        self.assertEqual(kb_kritt_merge.merge(self.ws, ["p1"]), 1)
        self.assertTrue(any("unknown row_id M999" in e
                            for e in self.report()["errors"]))


if __name__ == "__main__":
    unittest.main()
