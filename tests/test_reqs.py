import csv
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout

from plekit import _common as common
from plekit import extract
from plekit import inventory
from plekit import reqs

CRITERIA_C = """# Structural design criteria

4.1 General
The roof deck is a steel deck on joists.

4.2 Deflection
The diaphragm deflection shall not exceed 1.25 in under service wind.

4.3 Fasteners
Fastener spacing must be at most 12 in on centre.

Table 3 Allowable shear
The allowable unit shear is limited to 1,250 plf.

5.1 Reporting
Results are reported per wall line.
"""
CRITERIA_A = """4.2 Deflection
The diaphragm deflection shall not exceed 2.00 in under service wind.
"""
STANDARD = """Clause 7.4 Welds shall be inspected.
Note 2 The minimum weld size is 0.1875 in.
"""


def build_project(base):
  """Writes a small document set and runs the real inventory and extraction."""
  root, out = os.path.join(base, "project"), os.path.join(base, "out")
  files = {
      "criteria_RevC.md": CRITERIA_C,
      "criteria_RevA.md": CRITERIA_A,
      "superseded/spec.md": "2.1 The parapet shall be 3 ft high.\n",
      "current/spec.md": "2.1 The parapet shall be 4 ft high.\n",
      "library/standard.txt": STANDARD,
      "notes.txt": "Meeting notes. Nothing binding here.\n",
  }
  for rel, text in files.items():
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="\n") as f:
      f.write(text)
  inv = inventory.scan(root)
  with open(os.path.join(base, "inv.json"), "w") as f:
    json.dump(inv, f)
  os.makedirs(out, exist_ok=True)
  os.replace(os.path.join(base, "inv.json"), os.path.join(out, "inventory.json"))
  extract.build_cache(root, out)
  return root, out


def row(**fields):
  base = {"kind": "hard", "text": "a requirement"}
  base.update(fields)
  return base


def codes(result, rid):
  return sorted(w["code"] for w in result["warnings"] if w["id"] == rid)


class LedgerTest(unittest.TestCase):

  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()
    self.path = os.path.join(self.tmp.name, "out", "requirements.jsonl")

  def tearDown(self):
    self.tmp.cleanup()

  def test_add_gives_ids_and_maps_aliases(self):
    result = reqs.add_rows(self.path, [
        {"type": "hard", "requirement": "Deflection limit", "document": "a.pdf",
         "section": "4.2", "colour": "red"},
        {"kind": "Deliverable", "text": "The report", "path": "/out/r.docx"},
    ])
    self.assertEqual(result["added"], ["R001", "R002"])
    self.assertEqual(result["rejected"], [])
    self.assertEqual(result["ignored_fields"], ["colour"])
    rows, bad = reqs.read_ledger(self.path)
    self.assertEqual(bad, 0)
    self.assertEqual(rows[0]["source"], "a.pdf")
    self.assertEqual(rows[0]["clause"], "4.2")
    self.assertEqual(rows[0]["status"], "open")
    self.assertEqual(rows[1]["kind"], "deliverable")
    more = reqs.add_rows(self.path, [row(), row(id="X1"), row(id="X1")])
    self.assertEqual(more["added"], ["R003", "X1"])
    self.assertIn("already used", more["rejected"][0]["reason"])

  def test_add_rejects_unusable_rows(self):
    result = reqs.add_rows(self.path, [
        {"kind": "must", "text": "x"},
        {"kind": "hard", "text": ""},
        {"kind": "deliverable", "text": "report"},
        {"kind": "soft", "text": "ok", "status": "done"},
        "not a row",
        row(),
    ])
    self.assertEqual(result["added"], ["R001"])
    reasons = {r["row"]: r["reason"] for r in result["rejected"]}
    self.assertIn('kind "must"', reasons[1])
    self.assertIn("text is empty", reasons[2])
    self.assertIn("needs path", reasons[3])
    self.assertIn('status "done"', reasons[4])
    self.assertIn("not an object", reasons[5])

  def test_parse_rows_file_formats(self):
    base = self.tmp.name
    with open(os.path.join(base, "a.jsonl"), "w") as f:
      f.write('{"kind": "hard", "text": "one"}\n\n{"kind": "soft", "text": "two"}\n')
    with open(os.path.join(base, "b.json"), "w") as f:
      json.dump([{"kind": "info", "text": "three"}], f)
    with open(os.path.join(base, "c.csv"), "w", newline="") as f:
      f.write("kind,text,source\nhard,four,doc.pdf\n")
    self.assertEqual(len(reqs.parse_rows_file(os.path.join(base, "a.jsonl"))), 2)
    self.assertEqual(
        reqs.parse_rows_file(os.path.join(base, "b.json"))[0]["text"], "three")
    self.assertEqual(
        reqs.parse_rows_file(os.path.join(base, "c.csv"))[0]["source"],
        "doc.pdf")

  def test_set_rows(self):
    reqs.add_rows(self.path, [row(), row()])
    changed, unknown = reqs.set_rows(
        self.path, ["R002", "R009"], {"status": "met", "evidence": "0.8 < 1"})
    self.assertEqual((changed, unknown), (["R002"], ["R009"]))
    rows, _ = reqs.read_ledger(self.path)
    self.assertEqual(rows[0]["status"], "open")
    self.assertEqual(rows[1]["status"], "met")
    self.assertEqual(rows[1]["evidence"], "0.8 < 1")

  def test_bad_ledger_lines_are_counted(self):
    os.makedirs(os.path.dirname(self.path))
    with open(self.path, "w") as f:
      f.write('{"id": "R001", "kind": "hard", "text": "x", "status": "open"}\n')
      f.write("this is not json\n[1, 2]\n")
    rows, bad = reqs.read_ledger(self.path)
    self.assertEqual((len(rows), bad), (1, 2))
    result = reqs.check(rows, os.path.dirname(self.path), bad)
    self.assertFalse(result["ok"])
    self.assertEqual(result["errors"][0]["code"], "bad_lines")


class TextHelpersTest(unittest.TestCase):

  def test_clause_tokens(self):
    self.assertEqual(
        reqs.clause_tokens("Section 4.2, Table 3 and \xa75.1; Note 2"),
        ["4.2", "table 3", "5.1", "note 2"])
    self.assertEqual(reqs.clause_tokens(""), [])

  def test_numbers(self):
    self.assertEqual(reqs.numbers("1,250 plf at -0.60 and 12"),
                     ["1250", "0.60", "12"])
    self.assertEqual(reqs.numbers("L/240"), ["240"])

  def test_scan_clauses(self):
    scan = reqs.scan_clauses(CRITERIA_C)
    ids = [c for c, _ in scan["clauses"]]
    self.assertEqual(ids, ["4.2", "4.3", "table 3"])
    self.assertEqual(scan["normative_lines"], 3)
    self.assertIn("shall not exceed 1.25", scan["clauses"][0][1])
    scan = reqs.scan_clauses(STANDARD)
    self.assertEqual([c for c, _ in scan["clauses"]], ["7.4", "note 2"])

  def test_scan_ignores_requirement_wording_without_a_clause(self):
    scan = reqs.scan_clauses("The owner must approve.\nNote that it rained.\n")
    self.assertEqual(scan["clauses"], [])
    self.assertEqual(scan["normative_lines"], 1)

  def test_scan_skips_contents_lines_and_prose_that_looks_like_a_heading(self):
    scan = reqs.scan_clauses(
        "Table 6-1 Minimum thickness of walls ............ 90\n"
        "Item a must be checked.\n"
        "Appendix B Minimum loads\n"
        "6.1 Walls shall be 8 in thick.\n")
    self.assertEqual([c for c, _ in scan["clauses"]], ["appendix b", "6.1"])

  def test_scan_reads_headings_after_bullets_and_table_bars(self):
    scan = reqs.scan_clauses(
        "- 3.1 Piers shall be 24 in min.\n"
        "| 3.2 | Spacing shall not exceed 8 ft |\n"
        "> * Table 4 loads must be used\n")
    self.assertEqual([c for c, _ in scan["clauses"]], ["3.1", "3.2", "table 4"])

  def test_document_numbers_and_abbreviations_are_not_clauses(self):
    text = "\n".join([
        "B-17.5 The analysis must be performed.",
        "F-4 Provide the required signage plan.",
        "A1.2 Footings shall bear on rock.",
        "TM-22-500041 The map must be presented first.",
        "NVR100000 Item 1.15 shall be estimated.",
        "CO2 Maximum travel distances.",
        "D1557 Compaction shall reach 95 percent.",
    ])
    ids = [c[0] for c in reqs.scan_clauses(text)["clauses"]]
    self.assertEqual(ids, ["b-17.5", "f-4", "a1.2"])

  def test_spreadsheet_cell_references_are_not_clauses(self):
    sheet = "A15: VFD-1 | B15: shall not exceed 169 A\nB2: must be submitted\n"
    self.assertEqual([c for c, _ in reqs.scan_clauses(sheet)[
        "clauses"]], ["a15", "b2"])  # what a plain scan would wrongly report
    scan = reqs.scan_clauses(sheet, numbered=False)
    self.assertEqual(scan["clauses"], [])
    self.assertEqual(scan["normative_lines"], 2)

  def test_scan_is_fast_on_long_rule_lines(self):
    # pdftotext writes table rules as long runs of dashes; a nested repeat in the
    # heading pattern once took minutes on a single such line.
    text = ("-" * 400 + " x\n" + "|" + "-" * 60 + "|" * 30 + "\n") * 200
    started = time.time()
    reqs.scan_clauses(text + "5.1 Bolts shall be A325.\n")
    self.assertLess(time.time() - started, 2.0)

  def test_reports_print_under_a_narrow_console_encoding(self):
    narrow = io.TextIOWrapper(io.BytesIO(), encoding="ascii")
    saved = sys.stdout
    sys.stdout = narrow
    try:
      common.safe_output()
      sys.stdout.write("span L/2, \xbd in. plate\n")
      sys.stdout.flush()
    finally:
      sys.stdout = saved
    self.assertIn(b"\\xbd in. plate", narrow.buffer.getvalue())

  def test_parent_clause_counts_as_cited(self):
    self.assertTrue(reqs._is_cited("4.2.1", {"4.2"}))
    self.assertTrue(reqs._is_cited("4.2", {"4.2"}))
    self.assertFalse(reqs._is_cited("4.20", {"4.2"}))
    self.assertFalse(reqs._is_cited("4.2", {"4.2.1"}))


class CheckTest(unittest.TestCase):

  @classmethod
  def setUpClass(cls):
    cls.tmp = tempfile.TemporaryDirectory()
    cls.root, cls.out = build_project(cls.tmp.name)

  @classmethod
  def tearDownClass(cls):
    cls.tmp.cleanup()

  def check(self, raws):
    rows = []
    for number, raw in enumerate(raws, 1):
      cleaned, problems, _ = reqs.clean_row(raw)
      self.assertEqual(problems, [])
      cleaned["id"] = cleaned["id"] or "R%03d" % number
      rows.append(cleaned)
    return reqs.check(rows, self.out)

  def test_numbers_without_a_leading_zero(self):
    self.assertEqual(reqs.numbers("phi = .75, 1,250 plf"), ["0.75", "1250"])
    self.assertTrue(reqs._has_number("0.75", "use phi = .75 for shear"))
    self.assertFalse(reqs._has_number("0.75", "a 10.75 m span"))

  def test_only_firm_problems_are_doubtful(self):
    # soft warnings (a draft-looking path, a clause or number not found) must
    # not let export --verified drop a hard limit
    self.assertEqual(reqs.DOUBTFUL, ("source_missing", "source_superseded"))

  def test_good_rows_raise_nothing(self):
    result = self.check([
        row(source="criteria_RevC.md", clause="4.2", value="1.25 in"),
        row(source="criteria_RevC.md", clause="Table 3", value="1250",
            units="plf"),
        row(source="instruction", clause="", text="Deliver a zip"),
        row(source=os.path.join(self.root, "library", "standard.txt"),
            clause="Clause 7.4"),
    ])
    self.assertTrue(result["ok"])
    self.assertEqual(result["warnings"], [])
    self.assertTrue(result["corpus"])
    self.assertEqual(result["open_hard"], ["R001", "R002", "R003", "R004"])

  def test_values_from_the_task_apps_are_not_missing_files(self):
    result = self.check([row(source="app:sitedb", clause="", value="42 kW")])
    self.assertEqual(result["warnings"], [])

  def test_wrong_sources_are_flagged(self):
    result = self.check([
        row(source="criteria_RevA.md", clause="4.2"),
        row(source="superseded/spec.md", clause="2.1"),
        row(source="nonexistent.pdf", clause="1.1"),
        row(source="spec.md", clause="2.1"),
        row(source="", kind="soft"),
    ])
    self.assertEqual(codes(result, "R001"), ["source_superseded"])
    self.assertIn("criteria_RevC.md", result["warnings"][0]["detail"])
    self.assertEqual(codes(result, "R002"), ["source_superseded"])
    self.assertEqual(codes(result, "R003"), ["source_missing"])
    self.assertEqual(codes(result, "R004"), ["source_ambiguous"])
    self.assertEqual(codes(result, "R005"), ["no_source"])
    self.assertEqual(result["flagged"]["source_superseded"], ["R001", "R002"])

  def test_wrong_clause_or_number_is_flagged(self):
    result = self.check([
        row(source="criteria_RevC.md", clause="9.9"),
        row(source="criteria_RevC.md", clause="4.2", value="2.00 in"),
        row(source="criteria_RevC.md", clause="4.3", value="12 in",
            status="met"),
    ])
    self.assertEqual(codes(result, "R001"), ["clause_not_found"])
    self.assertEqual(codes(result, "R002"), ["value_not_near_clause"])
    self.assertEqual(codes(result, "R003"), ["met_without_evidence"])

  def test_uncited_clauses_and_documents(self):
    result = self.check([
        row(source="criteria_RevC.md", clause="4.2"),
        row(source="criteria_RevC.md", clause="Table 3"),
    ])
    listed = [(c["source"], c["clause"]) for c in result["uncited_clauses"]]
    # a cited document has every numbered clause listed, worded or not
    self.assertEqual(listed[:3], [("criteria_RevC.md", "4.1"),
                                  ("criteria_RevC.md", "4.3"),
                                  ("criteria_RevC.md", "5.1")])
    self.assertNotIn(("criteria_RevC.md", "4.2"), listed)
    self.assertNotIn(("criteria_RevC.md", "table 3"), listed)
    self.assertIn(("library/standard.txt", "7.4"), listed)
    self.assertIn(("current/spec.md", "2.1"), listed)
    sources = {s for s, _ in listed}
    self.assertNotIn("criteria_RevA.md", sources)
    self.assertNotIn("superseded/spec.md", sources)
    self.assertEqual(result["uncited_clause_total"], len(listed))
    documents = {d["path"]: d["normative_lines"]
                 for d in result["uncited_documents"]}
    self.assertEqual(documents,
                     {"library/standard.txt": 2, "current/spec.md": 1})

  def test_uncited_list_is_capped(self):
    rows = [dict(reqs.clean_row(row())[0], id="R001")]
    result = reqs.check(rows, self.out, max_uncited=2)
    self.assertEqual(len(result["uncited_clauses"]), 2)
    self.assertGreater(result["uncited_clause_total"], 2)

  def test_format_errors_are_errors(self):
    rows = [
        {"id": "R001", "kind": "hard", "status": "open", "text": "a"},
        {"id": "R001", "kind": "must", "status": "done", "text": ""},
    ]
    result = reqs.check(rows, self.out)
    self.assertFalse(result["ok"])
    self.assertEqual(sorted(e["code"] for e in result["errors"]),
                     ["bad_kind", "bad_status", "duplicate_id", "no_text"])

  def test_without_inventory_sources_are_not_checked(self):
    with tempfile.TemporaryDirectory() as empty:
      rows = [dict(reqs.clean_row(row(source="x.pdf", clause="1"))[0],
                   id="R001")]
      result = reqs.check(rows, empty)
    self.assertFalse(result["corpus"])
    self.assertEqual(result["warnings"], [])
    self.assertEqual(result["uncited_clauses"], [])
    self.assertIn("were not checked", reqs.format_check(result))

  def test_format_check_reads_well(self):
    result = self.check([
        row(source="criteria_RevA.md", clause="4.2"),
        row(source="criteria_RevC.md", clause="4.2"),
    ])
    text = reqs.format_check(result)
    self.assertIn("LEDGER: 2 rows (hard 2, soft 0, deliverable 0, info 0)", text)
    self.assertIn("R001 source_superseded", text)
    self.assertIn("no row cites", text)
    self.assertIn("    4.3  4.3 Fasteners", text)
    self.assertIn("    note 2  Note 2 The minimum weld size", text)
    self.assertTrue(text.endswith("RESULT: ledger format is valid\n"))


class CommandLineTest(unittest.TestCase):

  @classmethod
  def setUpClass(cls):
    cls.tmp = tempfile.TemporaryDirectory()
    cls.root, cls.out = build_project(cls.tmp.name)

  @classmethod
  def tearDownClass(cls):
    cls.tmp.cleanup()

  def run_main(self, *argv):
    buffer = io.StringIO()
    with redirect_stdout(buffer):
      code = reqs.main(["--out", self.out] + list(argv))
    return code, buffer.getvalue()

  def test_load_check_set_list_export(self):
    rows_file = os.path.join(self.tmp.name, "rows.jsonl")
    with open(rows_file, "w") as f:
      for raw in (
          row(source="criteria_RevC.md", clause="4.2", value="1.25",
              text="Deflection limit"),
          row(source="criteria_RevA.md", clause="4.2", text="Old limit"),
          row(kind="soft", source="instruction", text="Keep cost low"),
          {"kind": "must", "text": "bad"},
      ):
        f.write(json.dumps(raw) + "\n")
    code, text = self.run_main("load", rows_file)
    self.assertEqual(code, 1)
    self.assertIn("added 3 row(s) (R001..R003)", text)
    self.assertIn("rejected row 4", text)

    code, text = self.run_main("check")
    self.assertEqual(code, 0)
    self.assertIn("hard rows still open: 2", text)
    self.assertIn("R002 source_superseded", text)

    code, text = self.run_main("set", "R001", "--status", "met", "--evidence",
                               "1.1 in <= 1.25 in")
    self.assertEqual((code, text), (0, "updated 1 row(s)\n"))
    code, text = self.run_main("set", "R001", "--status", "finished")
    self.assertEqual(code, 1)

    code, text = self.run_main("list", "--open")
    self.assertIn("R002", text)
    self.assertNotIn("R001", text)
    self.assertIn("2 row(s)", text)

    out_csv = os.path.join(self.tmp.name, "deliver", "register.csv")
    code, text = self.run_main(
        "export", "--csv", out_csv, "--kinds", "hard", "--verified",
        "--columns", "document=source,clause,requirement=text,value")
    self.assertEqual(code, 0)
    self.assertIn("left out 1 row(s)", text)
    with open(out_csv, newline="") as f:
      table = list(csv.reader(f))
    self.assertEqual(table, [
        ["document", "clause", "requirement", "value"],
        ["criteria_RevC.md", "4.2", "Deflection limit", "1.25"],
    ])

    code, text = self.run_main("export", "--csv", out_csv, "--columns", "x=y")
    self.assertEqual(code, 1)
    self.assertIn("not a ledger field", text)

  def test_runs_as_a_plain_script(self):
    script = os.path.join(os.path.dirname(reqs.__file__), "reqs.py")
    with tempfile.TemporaryDirectory() as out:
      done = subprocess.run(
          [sys.executable, script, "--out", out, "add", "--kind", "hard",
           "--text", "A limit", "--source", "instruction"],
          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
      self.assertEqual(done.returncode, 0, done.stderr)
      self.assertIn(b"added 1 row(s) (R001..R001)", done.stdout)
      done = subprocess.run(
          [sys.executable, script, "--out", out, "check", "--json"],
          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
      self.assertEqual(done.returncode, 0, done.stderr)
      self.assertEqual(json.loads(done.stdout.decode())["open_hard"], ["R001"])


if __name__ == "__main__":
  unittest.main()
