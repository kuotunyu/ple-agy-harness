"""Ledger completeness: the task statement, loose requirement lines, skips."""

import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout

from plekit import gate
from plekit import reqs
from tests.test_reqs import build_project

INSTRUCTION = """# Roof diaphragm check

Check the roof diaphragm of the warehouse for wind.

## Requirements

- The design shall use the governing criteria revision.
- Chord splices must be designed for the full chord force.
- Drift at the roof shall not exceed H/400.
- Write the calculation to /work/out/calc.md.
"""
BRIEF = """Project brief

The owner requires a deck gauge of at least 20 ga.
All welds must be inspected by a certified inspector.
The schedule is attached for information.
"""


def rows_of(*raws):
  out = []
  for number, raw in enumerate(raws, 1):
    base = {"kind": "hard", "text": "a requirement"}
    base.update(raw)
    cleaned, problems, _ = reqs.clean_row(base)
    assert not problems, problems
    cleaned["id"] = "R%03d" % number
    out.append(cleaned)
  return out


class CoverageTest(unittest.TestCase):

  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()
    base = self.tmp.name
    self.root, self.out = build_project(base)
    with open(os.path.join(self.root, "brief.txt"), "w", newline="\n") as f:
      f.write(BRIEF)
    # rebuild the inventory so that the brief is part of it
    from plekit import extract, inventory  # pylint: disable=import-outside-toplevel
    import json  # pylint: disable=import-outside-toplevel
    with open(os.path.join(self.out, "inventory.json"), "w") as f:
      json.dump(inventory.scan(self.root), f)
    extract.build_cache(self.root, self.out)
    with open(os.path.join(self.out, reqs.INSTRUCTION_NAME), "w",
              newline="\n") as f:
      f.write(INSTRUCTION)

  def tearDown(self):
    self.tmp.cleanup()

  def test_scan_counts_lines_per_clause_and_keeps_loose_lines(self):
    scan = reqs.scan_clauses(
        "Intro: the owner must sign.\n4.2 Deflection\nA shall hold.\n"
        "B must hold.\n")
    self.assertEqual(scan["counts"], {"4.2": 2})
    self.assertEqual(scan["loose"], [[1, "Intro: the owner must sign."]])
    self.assertEqual([c for c, _ in scan["clauses"]], ["4.2"])
    scan = reqs.scan_clauses("4.1 General\nThe deck is steel.\n4.2 Wind is"
                             " taken from the study.\n")
    self.assertEqual(scan["clauses"], [])
    self.assertEqual([c for c, _ in scan["all"]], ["4.1", "4.2"])

  def test_task_statement_lines_are_listed_until_recorded(self):
    result = reqs.check(rows_of(), self.out)
    loose = [(i["source"], i["snippet"]) for i in result["loose_lines"]]
    self.assertIn(("instruction",
                   "- Chord splices must be designed for the full chord force."),
                  loose)
    self.assertTrue(result["todo"]["instruction"]["instruction"])
    # a row with the same wording, or the same number, covers a line
    result = reqs.check(rows_of(
        {"source": "instruction", "text": "chord splices designed for full"
                                          " chord force"},
        {"source": "instruction", "text": "roof drift limit", "value": "H/400"},
        {"source": "instruction", "text": "use governing criteria revision"},
    ), self.out)
    self.assertNotIn("instruction", result["todo"])
    self.assertEqual(result["loose_line_total"], 0)

  def test_lines_of_a_cited_document_are_listed_and_can_be_skipped(self):
    rows = rows_of({"source": "brief.txt", "text": "deck gauge at least 20 ga",
                    "value": "20"})
    result = reqs.check(rows, self.out)
    listed = [i["snippet"] for i in result["loose_lines"]
              if i["source"] == "brief.txt"]
    self.assertEqual(listed,
                     ["All welds must be inspected by a certified inspector."])
    item = [i for i in result["loose_lines"] if i["source"] == "brief.txt"][0]
    done, name = reqs.skip_items(self.out, "brief.txt", [item["clause"]],
                                 "fabrication is out of scope")
    self.assertEqual((done, name), ([item["clause"]], "brief.txt"))
    result = reqs.check(rows, self.out)
    self.assertNotIn("brief.txt", result["todo"])
    self.assertEqual(result["reviewed"], 1)

  def test_uncited_document_lines_are_not_listed(self):
    result = reqs.check(rows_of(), self.out)
    self.assertNotIn("brief.txt",
                     {i["source"] for i in result["loose_lines"]})

  def test_skipped_clauses_leave_the_list(self):
    rows = rows_of({"source": "criteria_RevC.md", "clause": "4.2"})
    before = reqs.check(rows, self.out)
    self.assertIn(("criteria_RevC.md", "4.3"),
                  [(c["source"], c["clause"]) for c in before["uncited_clauses"]])
    reqs.skip_items(self.out, "criteria_RevC.md", ["Section 4.3"], "n/a")
    after = reqs.check(rows, self.out)
    self.assertNotIn(("criteria_RevC.md", "4.3"),
                     [(c["source"], c["clause"]) for c in after["uncited_clauses"]])
    self.assertEqual(after["uncited_clause_total"],
                     before["uncited_clause_total"] - 1)

  def test_skip_command_line(self):
    buf = io.StringIO()
    with redirect_stdout(buf):
      code = reqs.main(["--out", self.out, "skip", "--source", "nothing.pdf",
                        "--why", "x", "1.1"])
    self.assertEqual(code, 1)
    with redirect_stdout(buf):
      code = reqs.main(["--out", self.out, "skip", "--source", "instruction",
                        "--why", "covered by the gate", "line 7"])
    self.assertEqual(code, 0)
    self.assertEqual(reqs.read_reviewed(self.out)["instruction"],
                     {"line 7": "covered by the gate"})

  def test_line_references_are_not_missing_clauses(self):
    result = reqs.check(rows_of({"source": "brief.txt", "clause": "line 4",
                                 "text": "welds inspected"}), self.out)
    self.assertEqual(result["warnings"], [])

  def test_gate_holds_on_open_items_of_cited_documents(self):
    reqs.add_rows(reqs.ledger_path(self.out), [
        {"kind": "hard", "text": "deck gauge at least 20 ga", "value": "20",
         "source": "brief.txt", "status": "met", "evidence": "20 ga used"},
        {"kind": "deliverable", "text": "calc", "path": __file__},
    ])
    result = gate.run(self.out, need_ledger=True)
    held = [b for b in result["blocking"] if "neither in the ledger" in b]
    self.assertEqual(sorted(b.split(":")[0] for b in held),
                     ["brief.txt", "instruction"])
    # without --ledger the same items only warn
    result = gate.run(self.out)
    self.assertFalse(any("neither in the ledger" in b
                         for b in result["blocking"]))

  def test_long_reference_documents_only_warn(self):
    checked = {"todo": {"big.pdf": {"open": gate.MAX_TODO_BLOCK + 1,
                                    "cited": True, "instruction": False},
                        "other.pdf": {"open": 3, "cited": False,
                                      "instruction": False}}}
    target, warnings = [], []
    gate._ledger_todo(checked, target, warnings)  # pylint: disable=protected-access
    self.assertEqual(target, [])
    self.assertEqual(len(warnings), 1)

  def test_spreadsheet_and_drawing_notes_are_clauses(self):
    sheet = reqs.scan_clauses("A1: note | B1: text\nA2: Note 1 | B2: deck\n"
                              "A3: 12 | B3: 4.5 values\n", mode="sheet")
    self.assertEqual([c for c, _ in sheet["all"]], ["note 1"])
    drawing = reqs.scan_clauses("S-GRID\tA\nS-ANNO\t1. ROOF DECK\n"
                                "S-ANNO\t4. DECK ZONES AS SHOWN\n",
                                mode="drawing")
    self.assertEqual([c for c, _ in drawing["all"]], ["note 1", "note 4"])
    # a row citing "Note 4" of a drawing finds it although the word is absent
    self.assertTrue(reqs._token_spans(  # pylint: disable=protected-access
        "note 4", "S-ANNO\t1. A\nS-ANNO\t4. DECK ZONES"))

  def test_documents_nobody_cites_are_listed_until_skipped(self):
    rows = rows_of({"source": "criteria_RevC.md", "clause": "4.2"})
    result = reqs.check(rows, self.out)
    unread = [d["path"] for d in result["unread_documents"]]
    self.assertIn("brief.txt", unread)
    self.assertNotIn("criteria_RevC.md", unread)
    reqs.skip_items(self.out, "brief.txt", ["whole document"], "no limits")
    result = reqs.check(rows, self.out)
    self.assertNotIn("brief.txt",
                     [d["path"] for d in result["unread_documents"]])
    self.assertNotIn("brief.txt", result["todo"])

  def test_gate_holds_on_documents_nobody_cites(self):
    reqs.add_rows(reqs.ledger_path(self.out), [
        {"kind": "hard", "text": "deflection limit", "source": "criteria_RevC.md",
         "clause": "4.2", "status": "met", "evidence": "checked"},
        {"kind": "deliverable", "text": "calc", "path": __file__},
    ])
    result = gate.run(self.out, need_ledger=True)
    self.assertTrue(any("no ledger row cites" in b and "brief.txt" in b
                        for b in result["blocking"]))
    checked = {"unread_documents": [{"path": "d%d" % i} for i in
                                    range(gate.MAX_UNREAD_BLOCK + 1)]}
    target, warnings = [], []
    gate._ledger_todo(checked, target, warnings)  # pylint: disable=protected-access
    self.assertEqual(target, [])
    self.assertEqual(len(warnings), 1)


if __name__ == "__main__":
  unittest.main()
