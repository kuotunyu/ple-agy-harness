"""Minimal synthetic engineering files for tests, built with the standard library only."""

import email.message
import re
import zipfile
from xml.sax.saxutils import escape

_CT = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>'
)
_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PR = "http://schemas.openxmlformats.org/package/2006/relationships"


def make_docx(path, paragraphs, table_rows=()):
  """Writes a .docx holding plain paragraphs and, optionally, one table."""
  para = "<w:p><w:r><w:t>%s</w:t></w:r></w:p>"
  body = "".join(para % escape(p) for p in paragraphs)
  if table_rows:
    rows = ""
    for row in table_rows:
      cells = "".join("<w:tc>%s</w:tc>" % (para % escape(c)) for c in row)
      rows += "<w:tr>%s</w:tr>" % cells
    body += "<w:tbl>%s</w:tbl>" % rows
  xml = (
      '<?xml version="1.0" encoding="UTF-8"?>'
      '<w:document xmlns:w="%s"><w:body>%s</w:body></w:document>' % (_W, body)
  )
  with zipfile.ZipFile(path, "w") as z:
    z.writestr("[Content_Types].xml", _CT)
    z.writestr("word/document.xml", xml)


def make_xlsx(path, sheets):
  """Writes a .xlsx.

  Args:
    path: Output path.
    sheets: {sheet name: {cell ref: value}} where a value is a str, a number,
      ("=FORMULA", cached value or None), or ("#err", "#REF!").
  """
  strings = []
  sheet_xml = []
  for cells in sheets.values():
    rows = {}
    for ref, value in cells.items():
      rows.setdefault(int(re.sub(r"[A-Z]+", "", ref)), []).append((ref, value))
    out = ""
    for number in sorted(rows):
      row = ""
      for ref, value in sorted(rows[number]):
        if isinstance(value, tuple) and value[0] == "#err":
          row += '<c r="%s" t="e"><v>%s</v></c>' % (ref, escape(value[1]))
        elif isinstance(value, tuple):
          cached = "" if value[1] is None else "<v>%s</v>" % value[1]
          row += '<c r="%s"><f>%s</f>%s</c>' % (
              ref, escape(value[0].lstrip("=")), cached)
        elif isinstance(value, str):
          strings.append(value)
          row += '<c r="%s" t="s"><v>%d</v></c>' % (ref, len(strings) - 1)
        else:
          row += '<c r="%s"><v>%s</v></c>' % (ref, value)
      out += '<row r="%d">%s</row>' % (number, row)
    sheet_xml.append(
        '<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="%s">'
        "<sheetData>%s</sheetData></worksheet>" % (_S, out))
  names = list(sheets)
  workbook = (
      '<?xml version="1.0" encoding="UTF-8"?>'
      '<workbook xmlns="%s" xmlns:r="%s"><sheets>%s</sheets></workbook>' % (
          _S, _R, "".join(
              '<sheet name="%s" sheetId="%d" r:id="rId%d"/>' % (
                  escape(n), i + 1, i + 1) for i, n in enumerate(names))))
  rels = (
      '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="%s">%s'
      "</Relationships>" % (_PR, "".join(
          '<Relationship Id="rId%d" Type="%s/worksheet" '
          'Target="worksheets/sheet%d.xml"/>' % (i + 1, _R, i + 1)
          for i in range(len(names)))))
  shared = (
      '<?xml version="1.0" encoding="UTF-8"?><sst xmlns="%s">%s</sst>' % (
          _S, "".join("<si><t>%s</t></si>" % escape(s) for s in strings)))
  with zipfile.ZipFile(path, "w") as z:
    z.writestr("[Content_Types].xml", _CT)
    z.writestr("xl/workbook.xml", workbook)
    z.writestr("xl/_rels/workbook.xml.rels", rels)
    z.writestr("xl/sharedStrings.xml", shared)
    for i, xml in enumerate(sheet_xml):
      z.writestr("xl/worksheets/sheet%d.xml" % (i + 1), xml)


def make_pdf(path, pages):
  """Writes a structurally minimal PDF with the given number of page objects."""
  parts = [b"%PDF-1.4\n", b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
           b"2 0 obj << /Type /Pages /Count %d >> endobj\n" % pages]
  for i in range(pages):
    parts.append(b"%d 0 obj << /Type /Page /Parent 2 0 R >> endobj\n" % (i + 3))
  parts.append(b"trailer << /Root 1 0 R >>\n%%EOF\n")
  with open(path, "wb") as f:
    f.write(b"".join(parts))


def make_dxf(path, layers, texts=()):
  """Writes an ASCII DXF with a LAYER table and TEXT entities.

  Args:
    path: Output path.
    layers: Layer names.
    texts: (layer, text) pairs.
  """
  lines = ["0", "SECTION", "2", "TABLES", "0", "TABLE", "2", "LAYER"]
  for name in layers:
    lines += ["0", "LAYER", "2", name, "70", "0"]
  lines += ["0", "ENDTAB", "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES"]
  for layer, text in texts:
    lines += ["0", "TEXT", "8", layer, "1", text]
  lines += ["0", "ENDSEC", "0", "EOF"]
  with open(path, "w", newline="\n") as f:
    f.write("\n".join(lines) + "\n")


def make_ifc(path, guids, schema="IFC4"):
  """Writes a tiny IFC STEP file: one IFCPROJECT then one IFCWALL per extra guid."""
  rows = []
  for i, guid in enumerate(guids):
    kind = "IFCPROJECT" if i == 0 else "IFCWALL"
    rows.append("#%d=%s('%s',$,'E%d',$,$,$,$,$,$);" % (i + 1, kind, guid, i))
  text = "\n".join([
      "ISO-10303-21;", "HEADER;",
      "FILE_DESCRIPTION(('ViewDefinition [CoordinationView]'),'2;1');",
      "FILE_NAME('m.ifc','2026-01-01T00:00:00',(''),(''),'','','');",
      "FILE_SCHEMA(('%s'));" % schema, "ENDSEC;", "DATA;"] + rows + [
          "ENDSEC;", "END-ISO-10303-21;"]) + "\n"
  with open(path, "w", newline="\n") as f:
    f.write(text)


def make_eml(path, subject, body, sender="pm@example.com", to="eng@example.com"):
  """Writes a plain-text .eml message."""
  message = email.message.EmailMessage()
  message["Subject"] = subject
  message["From"] = sender
  message["To"] = to
  message["Date"] = "Mon, 05 Jan 2026 09:00:00 +0000"
  message.set_content(body)
  with open(path, "wb") as f:
    f.write(message.as_bytes())
