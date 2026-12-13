"""The results file: reported numbers agree everywhere, every case is checked."""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout

from plekit import gate
from plekit import results


class ResultsTest(unittest.TestCase):

  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()
    self.out = os.path.join(self.tmp.name, "out")
    os.makedirs(self.out)

  def tearDown(self):
    self.tmp.cleanup()

  def write(self, name, text):
    path = os.path.join(self.tmp.name, name)
    with open(path, "w", newline="\n") as f:
      f.write(text)
    return path

  def declare(self, data):
    with open(results.results_path(self.out), "w") as f:
      json.dump(data, f)

  def test_missing_file_blocks_only_when_results_are_required(self):
    path = self.write("calc.md", "Base shear = 812 kN\n")
    self.assertEqual(results.run(self.out, [path])["blocking"], [])
    # deleting results.json is not a way past the check (seen on wind, 11/24)
    report = gate.run(self.out, deliverables=[path], need_results=True)
    self.assertFalse(report["ok"])
    self.assertTrue(any("results.json" in b for b in report["blocking"]))
    self.assertTrue(gate.run(self.out, deliverables=[path])["ok"])

  def test_values_inside_a_zip_deliverable_are_compared(self):
    import zipfile  # pylint: disable=import-outside-toplevel
    self.declare({"values": {"base shear": 812.4}})
    package = os.path.join(self.tmp.name, "submission.zip")
    with zipfile.ZipFile(package, "w") as archive:
      archive.writestr("calc.md", "base shear 812.4 kN\n")
      archive.writestr("plan.md", "base shear 700 kN\n")
    result = results.run(self.out, [package])
    self.assertEqual(len(result["blocking"]), 1)
    self.assertIn("submission.zip!plan.md line 1", result["blocking"][0])
    self.assertEqual(result["found"], {"base shear": 1})

  def test_required_contents_of_a_deliverable_are_looked_for(self):
    import zipfile  # pylint: disable=import-outside-toplevel
    package = os.path.join(self.tmp.name, "submission.zip")
    with zipfile.ZipFile(package, "w") as archive:
      archive.writestr("calc.md", "1. Wind pressures\n2. Chord forces\n")
      archive.writestr("basis.md", "Design basis\n")
    rows = [{"id": "R001", "kind": "deliverable",
             "path": package + "!calc.md",
             "contains": "wind pressure; chord forces; design basis"}]
    missing = gate.missing_contents(rows, self.tmp.name)
    self.assertEqual(missing, [("R001", package + "!calc.md",
                                ["design basis"])])
    rows[0]["path"] = package  # the whole archive has it
    self.assertEqual(gate.missing_contents(rows, self.tmp.name), [])

  def test_broken_file_blocks(self):
    with open(results.results_path(self.out), "w") as f:
      f.write("{not json")
    self.assertIn("not valid JSON", results.run(self.out, [])["blocking"][0])

  def test_agreeing_numbers_pass_and_rounding_is_allowed(self):
    self.declare({"values": {"base shear": 812.37, "chord force": 41.2}})
    calc = self.write("calc.md", "The base shear V = 812.4 kN (Table 3).\n"
                                 "Chord force: 41 kN at level 2.\n")
    sched = self.write("schedule.csv", "line,Base_Shear_kN,chord force\n"
                                       "A,812.37,41.2\n")
    result = results.run(self.out, [calc, sched])
    self.assertEqual(result["blocking"], [])
    self.assertEqual(result["found"], {"base shear": 2, "chord force": 2})

  def test_a_different_number_blocks_with_its_place(self):
    self.declare({"values": [{"name": "base shear", "value": 812.4,
                              "aliases": ["V_base"]}]})
    calc = self.write("calc.md", "V_base = 790.0 kN\n")
    result = results.run(self.out, [calc])
    self.assertEqual(len(result["blocking"]), 1)
    self.assertIn("calc.md line 1 writes base shear as 790.0", result["blocking"][0])

  def test_unit_factors_and_percent_are_not_mismatches(self):
    self.declare({"values": {"base shear": 812.4, "utilisation": 0.83}})
    calc = self.write("calc.md", "base shear 812400 N\nutilisation 83 %\n")
    self.assertEqual(results.run(self.out, [calc])["blocking"], [])

  def test_references_and_prose_are_not_values(self):
    self.declare({"values": {"base shear": 812.4}})
    calc = self.write("calc.md", "The base shear is computed per Section 12.8."
                                 "\nbase shear governs\n")
    result = results.run(self.out, [calc])
    self.assertEqual(result["blocking"], [])

  def test_formula_terms_dates_and_document_numbers_are_not_values(self):
    # misreadings seen on wind (11/24): V^2 read as Ke = 2, the constant
    # 0.00256 read as q_h, a document number 2026/02 read as Kzt
    self.declare({"values": {"q_h": 21.3, "Ke": 1.0, "Kzt": 1.0}})
    calc = self.write("calc.md",
                      "q_h = 0.00256 Kz Kzt Kd Ke V^2 = 21.3 psf\n"
                      "Ke V^2 term\n"
                      "Kzt per letter 2026/02 dated 2026-02-15\n")
    self.assertEqual(results.run(self.out, [calc])["blocking"], [])

  def test_a_wrong_result_after_a_formula_still_blocks(self):
    self.declare({"values": {"q_h": 21.3}})
    calc = self.write("calc.md", "q_h = 0.00256 Kz Kzt Kd V^2 = 19.8 psf at roof\n")
    result = results.run(self.out, [calc])
    self.assertEqual(len(result["blocking"]), 1)
    self.assertIn("19.8", result["blocking"][0])

  def test_window_stops_at_the_next_declared_name(self):
    self.declare({"values": {"base shear": 812.4, "drift": 0.9}})
    calc = self.write("calc.md", "base shear 812.4 kN, drift 0.9 in\n")
    self.assertEqual(results.run(self.out, [calc])["blocking"], [])

  def test_per_item_lists_only_warn(self):
    self.declare({"values": {"shear": 812.4}})
    sched = self.write("walls.csv", "wall,shear\nW1,100\nW2,200\nW3,300\n")
    result = results.run(self.out, [sched])
    self.assertEqual(result["blocking"], [])
    self.assertIn("3 lines with 3 different numbers", result["warnings"][0])

  def test_values_per_case(self):
    self.declare({"values": [
        {"name": "base shear", "value": 812.4, "case": "wind N"},
        {"name": "base shear", "value": 640.0, "case": "wind E"}]})
    calc = self.write("calc.md", "wind N: base shear 812.4 kN\n"
                                 "wind E: base shear 640 kN\n")
    self.assertEqual(results.run(self.out, [calc])["blocking"], [])

  def test_json_and_xlsx_like_lines(self):
    self.declare({"values": {"base shear": 812.4}})
    data = self.write("out.json", json.dumps({"loads": {"base_shear": 790}}))
    result = results.run(self.out, [data])
    self.assertEqual(len(result["blocking"]), 1)

  def test_failed_and_missing_checks_block(self):
    self.declare({
        "cases": ["wind N", "wind E", "seismic"],
        "checks": [
            {"case": "wind N", "check": "chord", "demand": 410, "capacity": 520},
            {"case": "wind N", "check": "drift", "demand": 0.9,
             "capacity": 1.25},
            {"case": "wind E", "check": "chord", "demand": 530, "capacity": 520},
            {"case": "wind E", "check": "drift", "pass": True},
            {"case": "seismic", "check": "chord", "demand": 300,
             "capacity": 520},
        ]})
    result = results.run(self.out, [])
    text = "\n".join(result["blocking"])
    self.assertIn("check fails: chord [wind E]", text)
    self.assertIn("seismic: no drift", text)
    self.assertEqual(len(result["blocking"]), 2)

  def test_not_applicable_checks_and_minimum_limits(self):
    self.declare({
        "cases": ["a", "b"],
        "checks": [
            {"case": "a", "check": "uplift", "demand": 5, "capacity": 6},
            {"case": "b", "check": "uplift", "applies": False},
            {"case": "a", "check": "cover", "demand": 50, "capacity": 40,
             "limit": "min"},
            {"case": "b", "check": "cover", "demand": 30, "capacity": 40,
             "limit": "min"},
        ]})
    result = results.run(self.out, [])
    self.assertEqual(result["blocking"], ["check fails: cover [b]: demand 30,"
                                          " capacity 40"])

  def test_unchecked_case_blocks_and_tight_ratio_warns(self):
    self.declare({"cases": ["a", "b"],
                  "checks": [{"case": "a", "check": "x", "demand": 99.5,
                              "capacity": 100}]})
    result = results.run(self.out, [])
    self.assertEqual(result["blocking"], ["case b has no check in results.json"])
    self.assertIn("ratio 0.995", result["warnings"][0])

  def test_gate_reports_results_problems(self):
    self.declare({"values": {"base shear": 812.4}})
    calc = self.write("calc.md", "base shear 700 kN\n")
    report = gate.run(self.out, deliverables=[calc], need_results=True)
    self.assertFalse(report["ok"])
    self.assertTrue(report["blocking"][0].startswith("results: "))
    self.assertEqual(report["results"]["mismatches"], 1)
    self.assertTrue(gate.run(self.out, deliverables=[calc])["ok"])

  def test_command_line(self):
    self.declare({"values": {"base shear": 812.4}})
    calc = self.write("calc.md", "base shear 700 kN\n")
    buf = io.StringIO()
    with redirect_stdout(buf):
      code = results.main(["check", "--out", self.out, "--deliverable", calc])
    self.assertEqual(code, 1)
    self.assertIn("RESULTS: FAIL", buf.getvalue())


if __name__ == "__main__":
  unittest.main()
