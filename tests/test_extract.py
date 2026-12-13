import json
import os
import tempfile
import unittest

from plekit import extract
from tests import _fixtures as fx
from tests.test_inventory import build_project


class ExtractFileTest(unittest.TestCase):

  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()
    self.dir = self.tmp.name

  def tearDown(self):
    self.tmp.cleanup()

  def path(self, name):
    return os.path.join(self.dir, name)

  def test_docx_paragraphs_and_table(self):
    fx.make_docx(self.path("a.docx"), ["Design basis", "Wind speed is 115 mph."],
                 [("Cell A", "Cell B"), ("1", "2")])
    result = extract.extract_file(self.path("a.docx"))
    self.assertEqual(result["method"], "docx-xml")
    self.assertIn("Wind speed is 115 mph.", result["text"])
    self.assertIn("Cell A | Cell B", result["text"])

  def test_docx_cells_with_paragraphs_and_the_header(self):
    import zipfile
    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    body = ("<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Item 1</w:t></w:r></w:p>"
            "<w:p><w:r><w:t>Item 2</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
            "<w:p><w:r><w:t>Load</w:t><w:tab/><w:t>12 kN</w:t></w:r></w:p>")
    with zipfile.ZipFile(self.path("b.docx"), "w") as z:
      z.writestr("word/document.xml",
                 "<w:document %s><w:body>%s</w:body></w:document>" % (w, body))
      z.writestr("word/header1.xml",
                 "<w:hdr %s><w:p><w:r><w:t>DOC S-201 Rev C</w:t></w:r></w:p>"
                 "</w:hdr>" % w)
    text = extract._docx_text(self.path("b.docx"))
    self.assertIn("Item 1; Item 2", text)
    self.assertIn("Load 12 kN", text)
    self.assertIn("[header1]\nDOC S-201 Rev C", text)

  def test_xlsx_values_and_formulas(self):
    fx.make_xlsx(self.path("a.xlsx"), {"Summary": {
        "A1": "Total", "B1": 12.5, "B2": ("=B1*2", 25), "B3": ("=B1*3", None)}})
    result = extract.extract_file(self.path("a.xlsx"))
    self.assertEqual(result["method"], "xlsx-xml")
    for expected in ("# Sheet: Summary", "A1: Total", "B1: 12.5",
                     "B2: =B1*2 -> 25", "B3: =B1*3 -> (no cached value)"):
      self.assertIn(expected, result["text"])

  def test_eml_headers_and_body(self):
    fx.make_eml(self.path("a.eml"), "Revised wind speed", "Use 115 mph.")
    result = extract.extract_file(self.path("a.eml"))
    self.assertIn("Subject: Revised wind speed", result["text"])
    self.assertIn("Use 115 mph.", result["text"])

  def test_html_strips_tags_and_scripts(self):
    with open(self.path("a.html"), "w") as f:
      f.write("<html><body><p>Hello <b>world</b></p><script>x=1</script>"
              "</body></html>")
    result = extract.extract_file(self.path("a.html"))
    self.assertEqual(result["method"], "html")
    self.assertIn("Hello world", " ".join(result["text"].split()))
    self.assertNotIn("x=1", result["text"])

  def test_dxf_mtext_chunks_and_dimension_values(self):
    pairs = ["0", "SECTION", "2", "ENTITIES",
             "0", "MTEXT", "8", "NOTES", "3", "{\\fArial|b1;NOTES}\\P1. Cov",
             "1", "er 40 mm min.",
             "0", "DIMENSION", "8", "DIMS", "1", "<> TYP", "42", "7200.0",
             "0", "DIMENSION", "8", "DIMS", "42", "350.25",
             "0", "ENDSEC", "0", "EOF"]
    with open(self.path("n.dxf"), "w", newline="\n") as f:
      f.write("\n".join(pairs) + "\n")
    text = extract.extract_file(self.path("n.dxf"))["text"]
    self.assertIn("NOTES\tNOTES / 1. Cover 40 mm min.", text)
    self.assertIn("DIMS\tdim 7200 TYP", text)
    self.assertIn("DIMS\tdim 350.25", text)

  def test_dxf_text_with_layer(self):
    fx.make_dxf(self.path("a.dxf"), ["WALLS"], [("WALLS", "W1 TYP")])
    result = extract.extract_file(self.path("a.dxf"))
    self.assertEqual(result["method"], "dxf-text")
    self.assertIn("WALLS\tW1 TYP", result["text"])

  def test_pdf_without_backend_is_unavailable(self):
    fx.make_pdf(self.path("a.pdf"), 2)
    result = extract.extract_file(self.path("a.pdf"), pdf_backends=[])
    self.assertEqual(result["method"], "unavailable")
    self.assertIsNone(result["text"])
    self.assertIsNone(result["error"])

  def test_plain_text_is_native(self):
    with open(self.path("a.md"), "w") as f:
      f.write("# notes\n")
    result = extract.extract_file(self.path("a.md"))
    self.assertEqual(result["method"], "native")
    self.assertIsNone(result["text"])


class BuildCacheTest(unittest.TestCase):

  def test_cache_layout_and_manifest(self):
    with tempfile.TemporaryDirectory() as root, \
        tempfile.TemporaryDirectory() as out:
      build_project(root)
      manifest = extract.build_cache(root, out, pdf_backends=[])
      by_path = {f["path"]: f for f in manifest["files"]}
      cached = os.path.join(out, "text", "calcs", "basis.docx.txt")
      self.assertTrue(os.path.exists(cached))
      with open(cached, encoding="utf-8") as f:
        self.assertIn("Design basis", f.read())
      self.assertEqual(by_path["calcs/basis.docx"]["cache"],
                       "text/calcs/basis.docx.txt")
      self.assertGreater(by_path["calcs/basis.docx"]["chars"], 0)
      self.assertEqual(by_path["calcs/points.csv"]["method"], "native")
      self.assertFalse(
          os.path.exists(os.path.join(out, "text", "calcs", "points.csv.txt")))
      self.assertTrue(by_path["calcs/broken.xlsx"]["error"])
      self.assertEqual(manifest["by_method"]["docx-xml"], 1)
      self.assertEqual(manifest["by_method"]["unavailable"], 3)
      self.assertEqual(sorted(manifest["no_text"]), [
          "drawings/S-201_RevA.pdf", "drawings/S-201_RevB.pdf",
          "drawings/superseded/E-101.pdf"])
      with open(os.path.join(out, "text_manifest.json")) as f:
        self.assertEqual(len(json.load(f)["files"]), 10)

  def test_cli_and_out_dir_inside_root_is_not_rescanned(self):
    with tempfile.TemporaryDirectory() as root:
      build_project(root)
      out = os.path.join(root, "_cache")
      self.assertEqual(extract.main([root, "--out", out]), 0)
      manifest = extract.build_cache(root, out, pdf_backends=[])
      self.assertEqual(len(manifest["files"]), 10)

  def test_summary_does_not_point_at_a_missing_cache(self):
    # a task folder of plain text only: nothing is cached, so the note must not send grep there
    with tempfile.TemporaryDirectory() as root, \
        tempfile.TemporaryDirectory() as out:
      with open(os.path.join(root, "Task.md"), "w", encoding="utf-8") as f:
        f.write("Deliver a report.\n")
      manifest = extract.build_cache(root, out, pdf_backends=[])
      note = extract.format_summary(manifest, out)
      self.assertIn("grep -rn \"keyword\" %s" % root, note)
      self.assertNotIn(os.path.join(out, "text") + " ", note)


if __name__ == "__main__":
  unittest.main()
