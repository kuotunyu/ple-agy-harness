import csv
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout

from plekit import params
from tests import _fixtures as fx

HEADER = ["ID", "Requirement", "Value", "Units", "Source", "Clause"]
ROWS = [
    ["R001", "Minimum cover to reinforcement", "40", "mm",
     "Design_Basis_RevC.pdf", "4.2.1"],
    ["R002", "Live load on the platform", "5.0", "kPa",
     "Design_Basis_RevC.pdf", "Table 3"],
    ["R003", "Load factor on dead load is 1.35 in the ultimate case", "",
     "", "Loading_Standard.pdf", "6.4"],
    ["R004", "Design pressure", "1,250", "kPa", "Datasheet P-101", "Note 2"],
    ["R005", "Allowable drift", "0.5%", "", "Loading_Standard.pdf", "7.1"],
]
PARAMS = [
    {"name": "cover_min", "value": 40, "units": "mm",
     "source": "/work/docs/Design_Basis_RevC.pdf", "clause": "4.2.1"},
    {"name": "q_live", "value": 5, "units": "kPa",
     "source": "Design_Basis_RevC.pdf", "clause": "Table 3"},
    {"name": "gamma_g", "value": 1.35, "units": "-",
     "source": "Loading_Standard.pdf", "clause": "6.4"},
    {"name": "p_design", "value": 1250.0, "units": "kPa",
     "source": "Datasheet P-101", "clause": "Note 2"},
    {"name": "drift_limit", "value": 0.005, "units": "-",
     "source": "Loading_Standard.pdf", "clause": "7.1"},
]


def row(cells, value_col=None):
  return {"label": "t", "row": 2, "cells": cells, "value_col": value_col}


class ParamsTest(unittest.TestCase):

  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()
    self.dir = self.tmp.name

  def tearDown(self):
    self.tmp.cleanup()

  def path(self, name):
    return os.path.join(self.dir, name)

  def write_csv(self, name="register.csv", rows=ROWS, header=HEADER):
    with open(self.path(name), "w", newline="", encoding="utf-8") as f:
      csv.writer(f).writerows([header] + list(rows))
    return self.path(name)

  def write_xlsx(self, name="register.xlsx", rows=ROWS, header=HEADER):
    cells = {}
    for r, line in enumerate([header] + list(rows), 1):
      for c, value in enumerate(line):
        if value == "":
          continue
        try:
          value = float(value)  # numbers are stored as numbers
        except ValueError:
          pass
        cells["%s%d" % ("ABCDEF"[c], r)] = value
    fx.make_xlsx(self.path(name), {"Notes": {"A1": "Register of 12.5 things"},
                                   "Register": cells})
    return self.path(name)

  def write_params(self, items=PARAMS, name="params.json"):
    with open(self.path(name), "w", encoding="utf-8") as f:
      json.dump(items, f)
    return self.path(name)

  def run_main(self, *args):
    out = io.StringIO()
    with redirect_stdout(out):
      code = params.main(list(args))
    return code, out.getvalue()

  def test_csv_register_with_every_parameter_passes(self):
    rows = params.read_register(self.write_csv())
    self.assertEqual(len(rows), 6)
    self.assertEqual(rows[1]["value_col"], 2)
    self.assertIsNone(rows[0]["value_col"])  # the header row itself
    result = params.check(PARAMS, rows)
    self.assertEqual(result["missing"], [])
    self.assertEqual(result["multi_value_rows"], [])
    code, text = self.run_main("check", "--params", self.write_params(),
                               "--register", self.path("register.csv"))
    self.assertEqual(code, 0)
    self.assertIn("5 parameter(s), 6 register row(s); 0 not traced", text)
    self.assertIn("OK: every parameter has a register row.", text)

  def test_xlsx_register_is_read_without_openpyxl(self):
    rows = params.read_register(self.write_xlsx())
    labels = {r["label"] for r in rows}
    self.assertEqual(labels, {"register.xlsx [Notes]",
                              "register.xlsx [Register]"})
    register = [r for r in rows if r["label"].endswith("[Register]")]
    self.assertEqual(register[1]["cells"][:3],
                     ["R001", "Minimum cover to reinforcement", "40.0"])
    # the empty value cell of R003 keeps the later columns in place
    self.assertEqual(register[3]["cells"][4], "Loading_Standard.pdf")
    self.assertEqual(params.check(PARAMS, rows)["missing"], [])

  def test_register_inside_a_zip_deliverable(self):
    csv_path = self.write_csv()
    xlsx_path = self.write_xlsx(rows=ROWS[:2])
    package = self.path("package.zip")
    with zipfile.ZipFile(package, "w") as z:
      z.write(csv_path, "out/register.csv")
      z.write(xlsx_path, "out/short.xlsx")
      z.writestr("out/report.md", "cover 40 mm per 4.2.1")
    everything = params.read_register(package)
    self.assertTrue(all(r["label"].startswith("package.zip!out/")
                        for r in everything))
    self.assertEqual(params.check(PARAMS, everything)["missing"], [])
    # one member: by its path in the archive, or by its file name
    for member in ("out/short.xlsx", "short.xlsx"):
      short = params.read_register(package + "!" + member)
      missing = params.check(PARAMS, short)["missing"]
      self.assertEqual([m["name"] for m in missing],
                       ["gamma_g", "p_design", "drift_limit"])
    with self.assertRaises(ValueError):
      params.read_register(package + "!nothing.csv")
    code, text = self.run_main("check", "--params", self.write_params(),
                               "--register", package + "!out/register.csv")
    self.assertEqual(code, 0, text)

  def test_missing_parameters_are_listed_and_fail(self):
    extra = PARAMS + [
        {"name": "wind_speed", "value": 38, "units": "m/s",
         "source": "Site_Data.pdf", "clause": "2.3"},
        # the source is cited, but with another value
        {"name": "q_roof", "value": 0.75, "units": "kPa",
         "source": "Design_Basis_RevC.pdf", "clause": "Table 9"},
        {"name": "no_basis", "value": 12, "units": "mm"},
    ]
    result = params.check(extra, params.read_register(self.write_csv()))
    self.assertEqual([m["name"] for m in result["missing"]],
                     ["wind_speed", "q_roof", "no_basis"])
    self.assertIn("no row mentions", result["missing"][0]["why"])
    self.assertIn("none holds this value", result["missing"][1]["why"])
    self.assertIn("neither a source nor a clause", result["missing"][2]["why"])
    code, text = self.run_main("check", "--params", self.write_params(extra),
                               "--register", self.path("register.csv"))
    self.assertEqual(code, 1)
    self.assertIn("MISSING from the register", text)
    self.assertIn("- wind_speed = 38 m/s [Site_Data.pdf, 2.3]", text)
    self.assertNotIn("OK:", text)
    code, text = self.run_main("check", "--params", self.path("params.json"),
                               "--register", self.path("register.csv"),
                               "--json")
    self.assertEqual(code, 1)
    self.assertEqual(len(json.loads(text)["missing"]), 3)

  def test_value_and_source_must_be_in_the_same_row(self):
    rows = [row(["R1", "Cover", "40", "mm", "Other_Spec.pdf", "9.9"]),
            row(["R2", "Lap length", "600", "mm", "Design_Basis_RevC.pdf",
                 "4.2.1"])]
    result = params.check(PARAMS[:1], rows)
    self.assertEqual([m["name"] for m in result["missing"]], ["cover_min"])

  def test_numeric_tolerance(self):
    cells = ["limit", "Spec A", "3.1"]
    self.assertTrue(params.num_match(250.0, row(["250.2 kN"])))  # 0.08%
    self.assertFalse(params.num_match(250.0, row(["250.3 kN"])))  # 0.12%
    self.assertTrue(params.num_match(250.0, row(["250.3"]), rel_tol=0.01))
    self.assertTrue(params.num_match(0, row(["0.0"])))
    self.assertFalse(params.num_match(0, row(["0.001"])))
    self.assertTrue(params.num_match(-12.5, row(["-12.5"])))
    self.assertFalse(params.num_match(12.5, row(["-12.5"])))
    self.assertTrue(params.num_match("25 mm", row(["max 25mm"])))
    self.assertTrue(params.num_match(1.0e-3, row(["1e-3 1/K"])))
    self.assertFalse(params.num_match(3.1, row(cells[:2])))

  def test_numbers_inside_text_cells(self):
    self.assertEqual(params.numbers_in("shall not exceed 1,250 kPa at 60degC"),
                     [1250.0, 60.0])
    self.assertEqual(params.numbers_in("0.5%"), [0.5, 0.005])
    # identifiers and dotted clause numbers are not values
    self.assertEqual(params.numbers_in("R012 per 4.3.2 for M12 bolts"), [])
    self.assertEqual(params.numbers_in("Standard 7-16"), [7.0, 16.0])
    self.assertEqual(params.numbers_in("-3.5 to +4"), [-3.5, 4.0])
    self.assertEqual(params.count_numbers("6.5 to 8.5"), 2)
    self.assertEqual(params.count_numbers("5 %"), 1)

  def test_values_that_are_not_numbers_match_as_text(self):
    rule = {"name": "uls_combo", "value": "1.2D + 1.6L", "units": "",
            "source": "Loading_Standard.pdf", "clause": "6.4"}
    hit = row(["R9", "Ultimate combination 1.2D  +  1.6L", "",
               "Loading_Standard.pdf 6.4"])
    miss = row(["R9", "Ultimate combination 1.4D", "",
                "Loading_Standard.pdf 6.4"])
    self.assertEqual(params.check([rule], [hit])["missing"], [])
    self.assertEqual(len(params.check([rule], [miss])["missing"]), 1)
    # nothing to compare: the citation alone decides
    flag = dict(rule, value=None)
    self.assertEqual(params.check([flag], [miss])["missing"], [])

  def test_source_or_clause_is_a_case_insensitive_substring(self):
    param = {"source": "docs/Design_Basis_RevC.pdf", "clause": "Cl. 5.2"}
    self.assertTrue(params.source_match(
        param, row(["see DESIGN_BASIS_REVC.PDF section 9"])))
    self.assertTrue(params.source_match(
        param, row(["design_basis_revc, section 9"])))  # without extension
    self.assertTrue(params.source_match(param, row(["other doc", "cl. 5.2"])))
    self.assertFalse(params.source_match(param, row(["other doc", "5.3"])))
    # a clause number must not match inside a longer number
    number = {"source": "", "clause": "5.2"}
    self.assertTrue(params.source_match(number, row(["clause 5.2(a)"])))
    self.assertFalse(params.source_match(number, row(["15.25 kN"])))
    self.assertFalse(params.source_match(number, row(["clause 5.21"])))
    self.assertFalse(params.source_match({"source": "", "clause": ""},
                                         row(["anything"])))

  def test_rows_with_several_values_are_reported_but_do_not_fail(self):
    rows = ROWS + [
        ["R006", "pH of the discharge", "6.5 to 8.5", "-",
         "Loading_Standard.pdf", "8.2"],
        ["R007", "Factors", "1.2; 1.6", "-", "Loading_Standard.pdf", "6.4"],
    ]
    result = params.check(PARAMS, params.read_register(self.write_csv(
        rows=rows)))
    self.assertEqual([(m["row"], m["cell"]) for m in result["multi_value_rows"]],
                     [(7, "6.5 to 8.5"), (8, "1.2; 1.6")])
    code, text = self.run_main("check", "--params", self.write_params(),
                               "--register", self.path("register.csv"))
    self.assertEqual(code, 0)
    self.assertIn("2 row(s) with several values", text)
    self.assertIn("- register.csv row 7: 6.5 to 8.5", text)

  def test_without_a_value_column_multi_value_rows_are_not_guessed(self):
    path = self.write_csv(header=["ID", "Text", "Qty", "U", "Doc", "Ref"])
    result = params.check(PARAMS, params.read_register(path))
    self.assertEqual(result["missing"], [])
    self.assertFalse(result["value_column"])
    self.assertIn("were not looked for", params.format_check(result))

  def test_bad_input_fails_with_a_message(self):
    register = self.write_csv()
    code, text = self.run_main("check", "--params", self.path("none.json"),
                               "--register", register)
    self.assertEqual(code, 1)
    self.assertIn("cannot read", text)
    code, text = self.run_main("check", "--params", self.write_params([]),
                               "--register", register)
    self.assertEqual(code, 1)
    self.assertIn("lists no parameters", text)
    code, text = self.run_main(
        "check", "--params", self.write_params({"params": PARAMS[:1]}),
        "--register", self.path("missing.csv"))
    self.assertEqual(code, 1)
    self.assertIn("cannot read the register", text)
    with open(self.path("notes.md"), "w") as f:
      f.write("x")
    code, text = self.run_main("check", "--params", self.path("params.json"),
                               "--register", self.path("notes.md"))
    self.assertEqual(code, 1)
    code, text = self.run_main(
        "check", "--params", self.write_params([{"value": 40}, "x"]),
        "--register", register)
    self.assertEqual(code, 1)
    self.assertIn("entry 1 has no name", text)
    self.assertIn("entry 2 is not an object", text)

  def test_runs_as_a_plain_script(self):
    script = os.path.join(os.path.dirname(os.path.abspath(params.__file__)),
                          "params.py")
    done = subprocess.run(
        [sys.executable, script, "check", "--params", self.write_params(),
         "--register", self.write_csv()],
        capture_output=True, text=True, check=False)
    self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
    self.assertIn("OK: every parameter", done.stdout)


if __name__ == "__main__":
  unittest.main()
