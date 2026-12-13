import json
import os
import tempfile
import unittest

from plekit import inventory
from tests import _fixtures as fx

GUIDS = ("0aBcDeFgHiJkLmNoPqRsT0", "0aBcDeFgHiJkLmNoPqRsT1", "0aBcDeFgHiJkLmNoPqRsT2")


def build_project(root):
  """Creates a small synthetic project folder and returns its root."""
  os.makedirs(os.path.join(root, "drawings", "superseded"))
  os.makedirs(os.path.join(root, "calcs"))
  os.makedirs(os.path.join(root, "mail"))
  fx.make_pdf(os.path.join(root, "drawings", "S-201_RevA.pdf"), 1)
  fx.make_pdf(os.path.join(root, "drawings", "S-201_RevB.pdf"), 3)
  fx.make_pdf(os.path.join(root, "drawings", "superseded", "E-101.pdf"), 2)
  fx.make_dxf(os.path.join(root, "drawings", "plan.dxf"), ["WALLS", "GRID"],
              [("WALLS", "W1"), ("GRID", "A")])
  fx.make_ifc(os.path.join(root, "drawings", "model.ifc"), GUIDS)
  fx.make_xlsx(os.path.join(root, "calcs", "loads.xlsx"),
               {"Summary": {"A1": "Total", "B1": 12.5}, "Data": {"A1": 1}})
  fx.make_docx(os.path.join(root, "calcs", "basis.docx"),
               ["Design basis", "Wind speed is 115 mph."])
  fx.make_eml(os.path.join(root, "mail", "note.eml"), "Revised wind speed",
              "Use 115 mph.")
  with open(os.path.join(root, "calcs", "broken.xlsx"), "wb") as f:
    f.write(b"this is not a zip container")
  with open(os.path.join(root, "calcs", "points.csv"), "w", newline="\n") as f:
    f.write("id,x,y\n1,0,0\n2,1,1\n")
  return root


class ParseRevisionTest(unittest.TestCase):

  def test_patterns(self):
    cases = {
        "S-201_RevB.pdf": ("s-201", "B"),
        "A-201 Rev 3.pdf": ("a-201", "3"),
        "Spec_26_05_73_v2.docx": ("spec-26-05-73", "2"),
        "Drawing-R2.dxf": ("drawing", "2"),
        "Report.pdf": ("report", None),
        "Preview.pdf": ("preview", None),
        "Review_Comments.pdf": ("review-comments", None),
        "Tank_V101.pdf": ("tank-v101", None),
        "Pump_R100.dxf": ("pump-r100", None),
    }
    for name, expected in cases.items():
      self.assertEqual(inventory.parse_revision(name), expected, name)


class ScanTest(unittest.TestCase):

  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()
    self.root = build_project(self.tmp.name)
    self.inv = inventory.scan(self.root)
    self.by_path = {f["path"]: f for f in self.inv["files"]}

  def tearDown(self):
    self.tmp.cleanup()

  def test_paths_kinds_and_order(self):
    paths = [f["path"] for f in self.inv["files"]]
    self.assertEqual(paths, sorted(paths))
    self.assertIn("drawings/S-201_RevB.pdf", self.by_path)
    self.assertEqual(self.by_path["drawings/plan.dxf"]["kind"], "cad")
    self.assertEqual(self.by_path["drawings/model.ifc"]["kind"], "bim")
    self.assertEqual(self.inv["by_kind"]["pdf"], 3)
    self.assertEqual(self.inv["total_files"], 10)
    self.assertFalse(self.inv["truncated"])

  def test_meta(self):
    self.assertEqual(self.by_path["drawings/S-201_RevB.pdf"]["meta"]["pages"], 3)
    self.assertEqual(self.by_path["calcs/loads.xlsx"]["meta"]["sheets"],
                     ["Summary", "Data"])
    self.assertEqual(self.by_path["calcs/basis.docx"]["meta"]["first_line"],
                     "Design basis")
    self.assertEqual(self.by_path["mail/note.eml"]["meta"]["subject"],
                     "Revised wind speed")
    self.assertEqual(self.by_path["drawings/plan.dxf"]["meta"]["layers"],
                     ["WALLS", "GRID"])
    self.assertEqual(self.by_path["drawings/plan.dxf"]["meta"]["entities"], 2)
    self.assertEqual(self.by_path["drawings/model.ifc"]["meta"]["schema"], "IFC4")
    self.assertEqual(self.by_path["drawings/model.ifc"]["meta"]["entities"], 3)
    self.assertEqual(self.by_path["calcs/points.csv"]["meta"]["rows"], 3)

  def test_superseded_candidates_and_hints(self):
    groups = {g["doc_id"]: g for g in self.inv["superseded_candidates"]}
    self.assertIn("s-201", groups)
    self.assertEqual(groups["s-201"]["latest"], "drawings/S-201_RevB.pdf")
    self.assertEqual(groups["s-201"]["older"], ["drawings/S-201_RevA.pdf"])
    self.assertEqual(
        self.by_path["drawings/superseded/E-101.pdf"]["status_hint"],
        "superseded")
    self.assertIsNone(self.by_path["calcs/basis.docx"]["status_hint"])

  def test_cancelled_standards_are_hinted_superseded(self):
    hint = inventory._status_hint
    self.assertEqual(hint("criteria/UFC_3-220-10N_Soil_Mechanics_2005_CANCELLED.pdf"),
                     "superseded")
    self.assertEqual(hint("criteria/Weather_Data_canceled.pdf"), "superseded")
    self.assertIsNone(hint("criteria/UFC_3-220-01_Geotechnical_Engineering.pdf"))

  def test_broken_file_is_recorded_not_fatal(self):
    self.assertTrue(self.by_path["calcs/broken.xlsx"]["error"])
    self.assertIsNone(self.by_path["calcs/loads.xlsx"]["error"])

  def test_max_files_truncates(self):
    inv = inventory.scan(self.root, max_files=2)
    self.assertTrue(inv["truncated"])
    self.assertEqual(len(inv["files"]), 2)

  def test_markdown_is_bounded(self):
    text = inventory.format_markdown(self.inv, max_rows=5)
    self.assertIn("superseded", text.lower())
    self.assertLessEqual(len(text.splitlines()), 5 + 30)
    self.assertIn("more files", text)

  def test_cli_writes_outputs_outside_root(self):
    with tempfile.TemporaryDirectory() as out:
      self.assertEqual(inventory.main([self.root, "--out", out]), 0)
      with open(os.path.join(out, "inventory.json")) as f:
        self.assertEqual(json.load(f)["total_files"], 10)
      self.assertTrue(os.path.exists(os.path.join(out, "inventory.md")))
    self.assertEqual(inventory.scan(self.root)["total_files"], 10)


if __name__ == "__main__":
  unittest.main()
