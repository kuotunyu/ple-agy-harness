import json
import os
import tempfile
import unittest

from plekit import gate
from plekit import method

CRITERIA = """# Design criteria Rev 2

## 9 Analysis
9.1 The diaphragm shall be analysed with the semi-rigid procedure of Appendix C.
9.2 Supports shall be modelled as springs acting along the wall line only.
Wind loads are given in Table 4.

## Appendix C
C.4 Supports. Each pier is a spring acting in the plane of its wall.
C.5 Verification example: a 100 ft by 50 ft deck.
0.50 kip/ft on the south line.
    quantity                 value
    applied load             25.0 kips
    reaction, west           12.5 kips
    largest unit shear       185.2 plf

D.1 Notes. Units are kips.
"""

STANDARD = """Contents
4.2 Analysis procedure ......................... 12
## 4.2 Analysis procedure
The structure shall be analysed by the equivalent lateral force method.
"""

OLD = "## 9 Analysis\n9.1 The diaphragm shall be analysed as flexible.\n"


class MethodTest(unittest.TestCase):

  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()
    self.root = os.path.join(self.tmp.name, "work")
    self.out = os.path.join(self.tmp.name, "out")
    os.makedirs(self.root)
    os.makedirs(self.out)
    os.makedirs(os.path.join(self.root, "library"))
    for name, text in (("criteria_rev2.md", CRITERIA), ("criteria_rev0.md", OLD),
                       ("library/aaa_standard.md", STANDARD)):
      with open(os.path.join(self.root, name), "w") as f:
        f.write(text)
    with open(os.path.join(self.out, "inventory.json"), "w") as f:
      json.dump({"root": self.root, "files": [
          {"path": "criteria_rev2.md"}, {"path": "criteria_rev0.md"},
          {"path": "library/aaa_standard.md"}],
                 "superseded_candidates": [
                     {"latest": "criteria_rev2.md", "older": ["criteria_rev0.md"]}]},
                f)

  def tearDown(self):
    self.tmp.cleanup()

  def write_check(self, data, balance=True):
    if balance and "equilibrium" not in data:
      data = dict(data, no_equilibrium="no force balance in this test")
    if balance and "load_directions" not in data:
      data = dict(data, no_load_directions="no face loads in this test")
    with open(method.check_path(self.out), "w") as f:
      json.dump(data, f)

  def test_find_lists_prescriptions_and_examples_from_current_documents(self):
    hits = method.find(self.out)
    self.assertEqual(hits["searched"], 2)
    # the project's criteria come before the library, despite the file names
    self.assertEqual(hits["prescriptions"][0]["path"], "criteria_rev2.md")
    self.assertEqual(hits["prescriptions"][-1]["path"], "library/aaa_standard.md")
    sections = [h["line"] for h in hits["sections"]]
    self.assertTrue(any(s.startswith("C.4 Supports") for s in sections))
    self.assertFalse(any("....." in s for s in sections))  # contents entry
    lines = [h["line"] for h in hits["prescriptions"]]
    self.assertTrue(any("semi-rigid procedure" in l for l in lines))
    self.assertTrue(any("springs" in l for l in lines))
    self.assertFalse(any("flexible" in l for l in lines))  # superseded file
    self.assertFalse(any("Table 4" in l for l in lines))
    self.assertEqual(len(hits["examples"]), 1)
    self.assertIn("Verification example", hits["examples"][0]["line"])
    self.assertEqual([r["values"] for r in hits["examples"][0]["published"]],
                     [[25.0], [12.5], [185.2]])
    self.assertTrue(hits["examples"][0]["clause"])
    self.assertIn("Verification / worked examples", method.format_find(hits))

  def test_check_blocks_when_missing_or_empty(self):
    self.assertFalse(method.check(self.out)["ok"])
    self.write_check({})
    result = method.check(self.out)
    self.assertFalse(result["ok"])
    self.assertTrue(any("procedure is empty" in b for b in result["blocking"]))
    self.assertTrue(any("no reproduced example" in b for b in result["blocking"]))

  def test_check_compares_the_example_within_tolerance(self):
    step = {"source": "criteria_rev2.md", "clause": "9.1",
            "prescribes": "semi-rigid", "implemented_in": "model.py:solve"}
    self.write_check({"procedure": [step], "example_script": "model.py",
                      "examples": [
        {"quantity": "reaction", "published": 12.5, "yours": 12.55}]})
    self.assertTrue(method.check(self.out)["ok"])
    self.write_check({"procedure": [step], "examples": [
        {"quantity": "reaction", "published": 12.5, "yours": 13.0}]})
    result = method.check(self.out)
    self.assertFalse(result["ok"])
    self.assertIn("do not tune factors", result["blocking"][0])
    self.write_check({"procedure": [step], "example_script": "model.py",
                      "examples": [
        {"quantity": "reaction", "published": 12.5, "yours": 13.0,
         "tolerance_pct": 5}]})
    self.assertTrue(method.check(self.out)["ok"])

  def test_every_published_example_value_is_compared_by_the_design_code(self):
    step = {"source": "criteria_rev2.md", "clause": "9.1",
            "prescribes": "semi-rigid", "implemented_in": "model.py:solve"}
    row = {"source": "project/criteria_rev2.md", "clause": "C.5"}
    totals = [dict(row, quantity="load", published=25.0, yours=25.0),
              dict(row, quantity="reaction", published=12.5, yours=12.5)]
    self.write_check({"procedure": [step], "example_script": "check_ve.py",
                      "examples": totals})  # find not run: check reads it
    blocking = method.check(self.out)["blocking"]
    self.assertEqual(len(blocking), 2)
    self.assertIn("185.2 plf", blocking[0])
    self.assertIn("not one of the files", blocking[1])
    self.write_check({"procedure": [step], "example_script": "model.py",
                      "examples": totals, "not_compared": [
                          {"quantity": "largest unit shear", "why": "x"}]})
    self.assertTrue(method.check(self.out)["ok"])
    full = totals + [dict(row, quantity="shear", published=185.2, yours=185.0)]
    self.write_check({"procedure": [step], "example_script": "model.py",
                      "examples": full})
    self.assertTrue(method.check(self.out)["ok"])
    self.write_check({"procedure": [step], "no_example": "none"})
    self.assertIn("publishes a verification example",
                  method.check(self.out)["blocking"][0])

  def test_equilibrium_rows_must_balance_by_signed_sums(self):
    with open(method.examples_path(self.out), "w") as f:
      f.write("[]")
    base = {"procedure": [{"source": "a", "clause": "1", "prescribes": "x",
                           "implemented_in": "m.py"}],
            "no_example": "none published"}
    self.write_check(dict(base), balance=False)
    self.assertTrue(any("no equilibrium rows" in b
                        for b in method.check(self.out)["blocking"]))
    # applied 14.1 net; a total of magnitudes (36 + 12.8 + 1.5) does not balance
    self.write_check(dict(base, equilibrium=[
        {"case": "W01", "direction": "X", "applied": 14.1, "reactions": 50.3}]))
    blocking = method.check(self.out)["blocking"]
    self.assertEqual(len(blocking), 1)
    self.assertIn("signed sum", blocking[0])
    self.write_check(dict(base, equilibrium=[
        {"case": "W01", "direction": "X", "applied": 14.1, "reactions": -14.08},
        {"case": "W01", "direction": "Y", "applied": -114.9, "reactions": 114.9}]))
    self.assertTrue(method.check(self.out)["ok"])

  def test_load_directions_are_checked_against_the_footprint(self):
    with open(method.examples_path(self.out), "w") as f:
      f.write("[]")
    base = {"procedure": [{"source": "a", "clause": "1", "prescribes": "x",
                           "implemented_in": "m.py"}],
            "no_example": "none published", "no_equilibrium": "n/a"}
    self.write_check(dict(base), balance=False)
    self.assertTrue(any("no load_directions" in b
                        for b in method.check(self.out)["blocking"]))
    # an L-shaped roof: 100 x 60 with a 30 x 20 notch at one corner
    roof = [[0, 0], [100, 0], [100, 40], [70, 40], [70, 60], [0, 60]]
    faces = [{"face": "E", "p0": [100, 0], "p1": [100, 40], "applied": [-1, 0],
              "convention": "inward"},
             {"face": "E2", "p0": [70, 40], "p1": [70, 60],
              "applied": [1, 0], "convention": "inward"}]
    self.write_check(dict(base, load_directions={"footprint": roof,
                                                 "faces": faces}), balance=False)
    blocking = method.check(self.out)["blocking"]
    self.assertEqual(len(blocking), 1)
    self.assertIn("load_directions E2", blocking[0])
    faces[1]["applied"] = [-1, 0]
    self.write_check(dict(base, load_directions={"footprint": roof,
                                                 "faces": faces}), balance=False)
    self.assertTrue(method.check(self.out)["ok"])

  def test_find_without_documents_says_so(self):
    empty = os.path.join(self.tmp.name, "empty")
    os.makedirs(empty)
    self.assertEqual(method.main(["find", "--out", empty]), 1)

  def test_no_example_needs_a_reason_and_steps_need_every_field(self):
    with open(method.examples_path(self.out), "w") as f:
      f.write("[]")  # find ran and saw no published example table
    self.write_check({"procedure": [{"source": "a", "clause": "1"}],
                      "no_example": "none published"})
    result = method.check(self.out)
    self.assertFalse(result["ok"])
    self.assertIn("lacks prescribes, implemented_in", result["blocking"][0])
    self.write_check({"procedure": [{"source": "a", "clause": "1",
                                     "prescribes": "x", "implemented_in": "m.py"}],
                      "no_example": "none published"})
    self.assertTrue(method.check(self.out)["ok"])

  def test_gate_blocks_on_method_only_when_asked(self):
    report = os.path.join(self.root, "criteria_rev2.md")
    self.assertNotIn("method", " ".join(gate.run(self.out, self.root, [report])["blocking"]))
    result = gate.run(self.out, self.root, [report], need_method=True)
    self.assertFalse(result["ok"])
    self.assertTrue(any(b.startswith("method: ") for b in result["blocking"]))
    self.assertFalse(result["method"])


if __name__ == "__main__":
  unittest.main()
