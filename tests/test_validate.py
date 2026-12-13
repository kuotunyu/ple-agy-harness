import os
import tempfile
import unittest
import zipfile

from plekit import validate
from tests import _fixtures as fx

G0, G1 = "0aBcDeFgHiJkLmNoPqRsT0", "0aBcDeFgHiJkLmNoPqRsT1"


def codes(result, severity=None):
  return sorted(p["code"] for p in result["problems"]
                if severity is None or p["severity"] == severity)


class ValidatePathTest(unittest.TestCase):

  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()
    self.dir = self.tmp.name

  def tearDown(self):
    self.tmp.cleanup()

  def path(self, name):
    return os.path.join(self.dir, name)

  def write(self, name, data):
    mode = "wb" if isinstance(data, bytes) else "w"
    with open(self.path(name), mode) as f:
      f.write(data)
    return self.path(name)

  def test_missing_and_empty(self):
    result = validate.validate_path(self.path("nope.docx"))
    self.assertFalse(result["exists"])
    self.assertEqual(codes(result), ["missing"])
    self.assertFalse(result["ok"])
    result = validate.validate_path(self.write("empty.md", ""))
    self.assertEqual(codes(result), ["empty"])
    result = validate.validate_path(self.write("blank.md", "  \n\n"))
    self.assertEqual(codes(result), ["empty"])

  def test_docx_good_and_corrupt(self):
    fx.make_docx(self.path("memo.docx"), ["Memo", "The footing settles 0.8 in."])
    result = validate.validate_path(self.path("memo.docx"))
    self.assertTrue(result["ok"], result["problems"])
    self.assertEqual(result["facts"]["paragraphs"], 2)
    result = validate.validate_path(self.write("fake.docx", b"not a zip"))
    self.assertEqual(codes(result), ["bad_zip"])

  def test_xlsx_formula_without_cached_value(self):
    fx.make_xlsx(self.path("calc.xlsx"), {"Calc": {
        "A1": "Load", "B1": 10, "B2": ("=B1*2", 20), "B3": ("=B1*3", None)}})
    result = validate.validate_path(self.path("calc.xlsx"))
    # A warning, not an error: a task may require live formulas, and some
    # readers recalculate. The advice must not tell the agent to drop formulas.
    self.assertTrue(result["ok"])
    self.assertEqual(codes(result, "warning"), ["formulas_without_cached_values"])
    detail = result["problems"][0]["detail"]
    self.assertIn("Calc!B3", detail)
    self.assertIn("Keep the formulas", detail)
    self.assertEqual(result["facts"]["formulas"], 2)

  def test_xlsx_error_cells_and_good_workbook(self):
    fx.make_xlsx(self.path("err.xlsx"),
                 {"S": {"A1": 1, "B1": ("#err", "#REF!")}})
    self.assertEqual(
        codes(validate.validate_path(self.path("err.xlsx")), "error"),
        ["error_cells"])
    fx.make_xlsx(self.path("good.xlsx"),
                 {"S": {"A1": "Total", "B1": ("=1+1", 2)}})
    self.assertTrue(validate.validate_path(self.path("good.xlsx"))["ok"])

  def test_pdf(self):
    fx.make_pdf(self.path("calc.pdf"), 2)
    result = validate.validate_path(self.path("calc.pdf"))
    self.assertTrue(result["ok"], result["problems"])
    self.assertEqual(result["facts"]["pages"], 2)
    result = validate.validate_path(self.write("bad.pdf", b"this is not a pdf"))
    self.assertEqual(codes(result), ["bad_pdf"])

  def test_zip_reports_member_problems(self):
    fx.make_xlsx(self.path("calc.xlsx"), {"S": {"A1": ("=1+1", None)}})
    self.write("basis.md", "# Design basis\nAll checks pass.\n")
    self.write("solution.py", "def f(:\n  pass\n")
    with zipfile.ZipFile(self.path("submission.zip"), "w") as z:
      for name in ("calc.xlsx", "basis.md", "solution.py"):
        z.write(self.path(name), name)
    result = validate.validate_path(self.path("submission.zip"))
    self.assertFalse(result["ok"])
    self.assertEqual(codes(result, "error"), ["syntax_error"])
    self.assertEqual(codes(result, "warning"), ["formulas_without_cached_values"])
    details = " ".join(p["detail"] for p in result["problems"])
    self.assertIn("solution.py", details)
    self.assertIn("calc.xlsx", details)
    self.assertEqual(sorted(result["facts"]["members"]),
                     ["basis.md", "calc.xlsx", "solution.py"])

  def test_python_syntax(self):
    result = validate.validate_path(self.write("solution.py", "def f(:\n  pass\n"))
    self.assertEqual(codes(result), ["syntax_error"])
    self.assertTrue(
        validate.validate_path(self.write("ok.py", "x = 1\n"))["ok"])

  def test_ifc_duplicate_guids_and_header(self):
    fx.make_ifc(self.path("dup.ifc"), [G0, G1, G1])
    self.assertEqual(codes(validate.validate_path(self.path("dup.ifc"))),
                     ["duplicate_guids"])
    fx.make_ifc(self.path("good.ifc"), [G0, G1])
    result = validate.validate_path(self.path("good.ifc"))
    self.assertTrue(result["ok"], result["problems"])
    self.assertEqual(result["facts"]["schema"], "IFC4")
    result = validate.validate_path(self.write("bad.ifc", "#1=IFCWALL();\n"))
    self.assertIn("bad_ifc_header", codes(result))

  def test_dxf(self):
    fx.make_dxf(self.path("plan.dxf"), ["A"], [("A", "note")])
    self.assertTrue(validate.validate_path(self.path("plan.dxf"))["ok"])
    result = validate.validate_path(self.write("odd.dxf", "0\nSECTION\n2\n"))
    self.assertEqual(codes(result), ["bad_dxf"])

  def test_json(self):
    self.assertEqual(
        codes(validate.validate_path(self.write("r.json", "{not json"))),
        ["bad_json"])

  def test_placeholder_is_a_warning(self):
    result = validate.validate_path(
        self.write("memo.md", "# Memo\nCapacity: TBD pending survey.\n"))
    self.assertTrue(result["ok"])
    self.assertEqual(codes(result, "warning"), ["placeholder_text"])

  def test_validate_many_and_cli_exit_codes(self):
    good = self.write("ok.md", "# Done\n")
    missing = self.path("missing.md")
    summary = validate.validate_many([good, missing])
    self.assertFalse(summary["ok"])
    self.assertEqual(len(summary["results"]), 2)
    self.assertEqual(validate.main([good]), 0)
    self.assertEqual(validate.main([good, missing]), 1)
    self.assertEqual(validate.main(["--json", good]), 0)


if __name__ == "__main__":
  unittest.main()
