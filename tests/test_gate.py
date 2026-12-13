import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

from plekit import gate
from plekit import reqs
from tests import _fixtures as fx

NOTES = ("Deliver report.docx. A missed hard limit zeroes the cost credit. "
         "Extra genuine register rows are not penalised; at most 150 count.\n")


class GateTest(unittest.TestCase):

  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()
    self.root = os.path.join(self.tmp.name, "work")
    self.out = os.path.join(self.tmp.name, "out")
    os.makedirs(self.root)
    os.makedirs(self.out)
    self.report = os.path.join(self.root, "report.docx")

  def tearDown(self):
    self.tmp.cleanup()

  def ledger(self, raws):
    result = reqs.add_rows(reqs.ledger_path(self.out), raws)
    self.assertEqual(result["rejected"], [])

  def notes(self, text=NOTES):
    with open(os.path.join(self.out, gate.NOTES_NAME), "w") as f:
      f.write(text)

  def test_no_deliverable_known_blocks(self):
    result = gate.run(self.out, self.root)
    self.assertFalse(result["ok"])
    self.assertIn("no deliverable is known", result["blocking"][0])

  def test_missing_then_present_deliverable(self):
    result = gate.run(self.out, self.root, ["report.docx"])
    self.assertFalse(result["ok"])
    self.assertIn("missing", result["blocking"][0])
    self.assertEqual(result["deliverables"][0]["path"],
                     os.path.normpath(self.report))
    fx.make_docx(self.report, ["Memo", "The footing settles 0.8 in."])
    result = gate.run(self.out, self.root, ["report.docx"])
    self.assertTrue(result["ok"], result["blocking"])
    self.assertEqual(result["blocking"], [])
    self.assertIsNone(result["ledger"])

  def test_deliverable_rows_and_arguments_are_merged(self):
    fx.make_docx(self.report, ["Memo"])
    self.ledger([
        {"kind": "deliverable", "text": "The memo", "path": "report.docx"},
        {"kind": "deliverable", "text": "The log", "path": "log.md"},
    ])
    result = gate.run(self.out, self.root, [self.report])
    paths = [d["path"] for d in result["deliverables"]]
    self.assertEqual(paths, [os.path.normpath(self.report),
                             os.path.normpath(os.path.join(self.root, "log.md"))])
    self.assertFalse(result["ok"])
    self.assertEqual(len(result["blocking"]), 1)
    self.assertIn("log.md", result["blocking"][0])

  def test_format_warnings_do_not_block(self):
    with open(os.path.join(self.root, "note.md"), "w") as f:
      f.write("Summary\n\nThe value is TBD pending review.\n")
    result = gate.run(self.out, self.root, ["note.md"])
    self.assertTrue(result["ok"])
    self.assertIn("placeholder_text", result["warnings"][0])

  def test_open_hard_rows_warn_but_only_block_when_strict(self):
    fx.make_docx(self.report, ["Memo"])
    self.notes()
    self.ledger([
        {"kind": "hard", "text": "Deflection limit", "source": "instruction"},
        {"kind": "soft", "text": "Keep it cheap", "source": "instruction"},
    ])
    loose = gate.run(self.out, self.root, [self.report])
    self.assertTrue(loose["ok"])
    self.assertIn("hard requirement not settled: R001 Deflection limit",
                  loose["warnings"])
    strict = gate.run(self.out, self.root, [self.report], need_ledger=True,
                      need_notes=True)
    self.assertFalse(strict["ok"])
    self.assertEqual(strict["blocking"],
                     ["hard requirement not settled: R001 Deflection limit"])
    reqs.set_rows(reqs.ledger_path(self.out), ["R001"],
                  {"status": "met", "evidence": "0.9 in <= 1.25 in"})
    strict = gate.run(self.out, self.root, [self.report], need_ledger=True,
                      need_notes=True)
    self.assertTrue(strict["ok"], strict["blocking"])
    self.assertEqual(strict["ledger"]["open_hard"], [])

  def test_strict_wants_notes_and_a_ledger(self):
    fx.make_docx(self.report, ["Memo"])
    result = gate.run(self.out, self.root, [self.report], need_ledger=True,
                      need_notes=True)
    text = " | ".join(result["blocking"])
    self.assertIn("ledger is empty", text)
    self.assertIn("scoring notes are missing", text)
    self.notes("too short")
    result = gate.run(self.out, self.root, [self.report], need_ledger=True,
                      need_notes=True)
    self.assertFalse(result["notes"])
    self.notes()
    self.ledger([{"kind": "info", "text": "Nothing binding"}])
    result = gate.run(self.out, self.root, [self.report], need_ledger=True,
                      need_notes=True)
    self.assertFalse(result["ok"])
    self.assertIn("no hard requirement", " | ".join(result["blocking"]))
    self.assertTrue(result["notes"])

  def test_hard_rows_met_need_evidence(self):
    fx.make_docx(self.report, ["Memo"])
    self.notes()
    self.ledger([{"kind": "hard", "text": "Deflection shall not exceed L/360",
                  "source": "instruction", "status": "met"}])
    result = gate.run(self.out, self.root, [self.report], need_ledger=True,
                      need_notes=True)
    self.assertIn("met with no evidence", " | ".join(result["blocking"]))
    os.remove(reqs.ledger_path(self.out))
    self.ledger([{"kind": "hard", "text": "Deflection shall not exceed L/360",
                  "source": "instruction", "status": "met",
                  "evidence": "8.3 mm <= 16.7 mm"}])
    result = gate.run(self.out, self.root, [self.report], need_ledger=True,
                      need_notes=True)
    self.assertTrue(result["ok"], result["blocking"])

  def test_each_requirement_is_switched_separately(self):
    fx.make_docx(self.report, ["Memo"])
    only_notes = gate.run(self.out, self.root, [self.report], need_notes=True)
    self.assertEqual(len(only_notes["blocking"]), 1)
    self.assertIn("scoring notes", only_notes["blocking"][0])
    only_ledger = gate.run(self.out, self.root, [self.report],
                           need_ledger=True)
    self.assertEqual(len(only_ledger["blocking"]), 1)
    self.assertIn("ledger is empty", only_ledger["blocking"][0])
    buffer = io.StringIO()
    with redirect_stdout(buffer):
      code = gate.main(["--out", self.out, "--root", self.root,
                        "--deliverable", "report.docx", "--strict", "--json"])
    self.assertEqual(code, 1)
    # --strict: no ledger, no notes, no results file
    self.assertEqual(len(json.loads(buffer.getvalue())["blocking"]), 3)

  def test_met_without_evidence_is_a_warning_for_soft_rows(self):
    fx.make_docx(self.report, ["Memo"])
    self.notes()
    self.ledger([{"kind": "hard", "text": "A limit", "source": "instruction",
                  "status": "met", "evidence": "checked: 0.8 < 0.9"},
                 {"kind": "soft", "text": "A preference",
                  "source": "instruction", "status": "met"}])
    result = gate.run(self.out, self.root, [self.report], need_ledger=True,
                      need_notes=True)
    self.assertTrue(result["ok"])
    self.assertIn("marked met with no evidence: R002", result["warnings"][0])

  def test_text_and_exit_code(self):
    buffer = io.StringIO()
    with redirect_stdout(buffer):
      code = gate.main(["--out", self.out, "--root", self.root,
                        "--deliverable", "report.docx"])
    self.assertEqual(code, 1)
    self.assertTrue(buffer.getvalue().startswith("GATE: FAIL\n"))
    self.assertIn("Blocking (1):", buffer.getvalue())
    fx.make_docx(self.report, ["Memo"])
    buffer = io.StringIO()
    with redirect_stdout(buffer):
      code = gate.main(["--out", self.out, "--root", self.root,
                        "--deliverable", "report.docx", "--json"])
    self.assertEqual(code, 0)
    self.assertTrue(json.loads(buffer.getvalue())["ok"])

  def test_runs_as_a_plain_script(self):
    script = os.path.join(os.path.dirname(gate.__file__), "gate.py")
    done = subprocess.run(
        [sys.executable, script, "--out", self.out, "--root", self.root,
         "--deliverable", "report.docx"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    self.assertEqual(done.returncode, 1, done.stderr)
    self.assertIn(b"GATE: FAIL", done.stdout)


if __name__ == "__main__":
  unittest.main()
