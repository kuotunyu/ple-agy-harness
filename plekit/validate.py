"""Checks that deliverable files exist, open, and are not obviously broken.

  python3 validate.py PATH [PATH ...] [--json]

Exit code 0 when no file has an error, 1 when at least one does. These are
format-level checks only (the file opens, formulas carry values, no duplicate
IFC ids, ...): passing them says nothing about engineering correctness.
"""

import argparse
import collections
import json
import os
import re
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile

try:
  from . import _common as common
  from . import extract
  from . import inventory
except ImportError:  # run as a plain script
  sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
  import _common as common
  import extract
  import inventory

_XLSX_ERRORS = frozenset(
    ("#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#N/A", "#NUM!", "#NULL!"))
_PLACEHOLDERS = re.compile(
    r"\bTBD\b|\bTODO\b|\bFIXME\b|(?i:lorem ipsum)|\bX{3,}\b|"
    r"(?i:\[\s*insert[^\]]*\])|\?{3,}|(?i:<\s*placeholder[^>]*>)")
_IFC_GUID = re.compile(
    r"(?m)^\s*#\d+\s*=\s*IFC[A-Z0-9_]+\s*\(\s*'([0-9A-Za-z_$]{22})'")
MAX_ZIP_MEMBERS = 2000
MAX_ZIP_BYTES = 500 * 1024 * 1024
MAX_DEPTH = 2


class _Report(object):
  """Collects problems and facts for one file."""

  def __init__(self, path):
    self.result = {"path": path, "exists": False, "size": 0,
                   "kind": common.kind_of(path), "ok": True, "problems": [],
                   "facts": {}}

  def add(self, code, severity, detail=""):
    self.result["problems"].append(
        {"code": code, "severity": severity, "detail": common.clip(detail, 300)})
    if severity == "error":
      self.result["ok"] = False

  def error(self, code, detail=""):
    self.add(code, "error", detail)

  def warn(self, code, detail=""):
    self.add(code, "warning", detail)


def _scan_placeholders(report, text):
  found = []
  for match in _PLACEHOLDERS.finditer(text or ""):
    start = max(0, match.start() - 30)
    found.append(common.clip(text[start:match.end() + 30], 80))
    if len(found) >= 5:
      break
  if found:
    report.warn("placeholder_text", "; ".join(found))


def _open_zip_xml(report, path, member):
  """Returns True when a zip container holds a parseable XML member."""
  try:
    with zipfile.ZipFile(path) as z:
      if member not in z.namelist():
        report.error("missing_member", member)
        return False
      ET.fromstring(z.read(member))
  except zipfile.BadZipFile as exc:
    report.error("bad_zip", str(exc))
    return False
  except ET.ParseError as exc:
    report.error("bad_xml", "%s: %s" % (member, exc))
    return False
  return True


def _check_docx(report, path):
  if not _open_zip_xml(report, path, "word/document.xml"):
    return
  text = extract.extract_file(path)["text"] or ""
  lines = [l for l in text.splitlines() if l.strip()]
  report.result["facts"].update(paragraphs=len(lines), words=len(text.split()))
  _scan_placeholders(report, text)


def _check_xlsx(report, path):
  if not _open_zip_xml(report, path, "xl/workbook.xml"):
    return
  try:
    shared = extract.xlsx_shared_strings(path)
    sheets, cells, formulas, uncached, errors = [], 0, 0, [], []
    for name, root in extract.xlsx_sheets(path):
      sheets.append(name)
      for ref, formula, value, kind in extract.xlsx_cells(root, shared):
        cells += 1
        if formula is not None:
          formulas += 1
          if value is None:
            uncached.append("%s!%s" % (name, ref))
        if kind == "e" or value in _XLSX_ERRORS:
          errors.append("%s!%s=%s" % (name, ref, value))
  except (ET.ParseError, KeyError, zipfile.BadZipFile) as exc:
    report.error("bad_xml", str(exc))
    return
  report.result["facts"].update(sheets=sheets, cells=cells, formulas=formulas)
  if cells == 0:
    report.error("no_cells", "the workbook has no filled cells")
  if uncached:
    # A warning only: some tasks require live formulas and some readers
    # recalculate, so this must never push the agent to replace formulas.
    report.warn(
        "formulas_without_cached_values",
        "%d formula cells store no computed value (e.g. %s); a reader that "
        "does not recalculate sees them as blank. Keep the formulas and also "
        "store their values: recalculate and save with a spreadsheet engine, "
        "or write each formula together with its computed value." % (
            len(uncached), ", ".join(uncached[:5])))
  if errors:
    report.error("error_cells", "%d cells hold an error value (e.g. %s)" % (
        len(errors), ", ".join(errors[:5])))
  _scan_placeholders(report, "\n".join(shared))


def _pdf_pages(path, data):
  """Returns (page count or None, whether a real parser confirmed it)."""
  count = len(re.findall(rb"/Type\s*/Page\b", data))
  if count:
    return count, False
  try:
    import pypdf  # pylint: disable=import-outside-toplevel
    with open(path, "rb") as handle:
      return len(pypdf.PdfReader(handle).pages), True
  except Exception:  # pylint: disable=broad-except
    pass
  try:
    import fitz  # pylint: disable=import-outside-toplevel
    with fitz.open(stream=data, filetype="pdf") as doc:
      return doc.page_count, True
  except Exception:  # pylint: disable=broad-except
    pass
  return None, False


def _check_pdf(report, path):
  data = common.read_bytes(path, 500)
  if not data.startswith(b"%PDF-") or b"%%EOF" not in data[-2048:]:
    report.error("bad_pdf", "missing the %PDF- header or the %%EOF trailer")
    return
  pages, confirmed = _pdf_pages(path, data)
  report.result["facts"]["pages"] = pages
  if pages == 0 and confirmed:
    report.error("no_pages", "the PDF parses but has no pages")
  elif pages is None:
    report.warn("page_count_unknown", "could not count pages without a PDF "
                "library; open the file to confirm it renders")


def _check_zip(report, path, depth):
  try:
    with zipfile.ZipFile(path) as z:
      bad = z.testzip()
      if bad:
        report.error("bad_zip", "corrupt member: %s" % bad)
        return
      infos = [i for i in z.infolist() if not i.is_dir()]
      report.result["facts"]["members"] = [i.filename for i in infos]
      if not infos:
        report.warn("empty_archive", "the archive holds no files")
        return
      if (len(infos) > MAX_ZIP_MEMBERS
          or sum(i.file_size for i in infos) > MAX_ZIP_BYTES):
        report.warn("archive_not_inspected", "too large to unpack for checks")
        return
      scratch = tempfile.mkdtemp(prefix="plekit-zip-")
      try:
        for info in infos:
          name = info.filename.replace("\\", "/")
          if name.startswith("/") or ".." in name.split("/"):
            report.error("unsafe_member_path", name)
            continue
          target = os.path.join(scratch, *name.split("/"))
          os.makedirs(os.path.dirname(target), exist_ok=True)
          with z.open(info) as src, open(target, "wb") as dst:
            shutil.copyfileobj(src, dst)
          inner = validate_path(target, depth + 1)
          for problem in inner["problems"]:
            report.add(problem["code"], problem["severity"],
                       "%s: %s" % (name, problem["detail"]))
      finally:
        shutil.rmtree(scratch, ignore_errors=True)
  except zipfile.BadZipFile as exc:
    report.error("bad_zip", str(exc))


def _check_ifc(report, path):
  text = common.read_text(path, 300)
  stripped = text.strip()
  meta = {"schema": None, "entities": 0}
  schema = re.search(r"FILE_SCHEMA\s*\(\s*\(\s*'([^']+)'", text)
  if schema:
    meta["schema"] = schema.group(1)
  meta["entities"] = len(re.findall(r"(?m)^\s*#\d+\s*=\s*[A-Z0-9_]+\s*\(", text))
  report.result["facts"].update(meta)
  if (not stripped.startswith("ISO-10303-21;") or not schema
      or not stripped.endswith("END-ISO-10303-21;")):
    report.error("bad_ifc_header", "expected ISO-10303-21; ... FILE_SCHEMA "
                 "... END-ISO-10303-21;")
  if meta["entities"] == 0:
    report.error("no_entities", "the DATA section defines no entities")
  counts = collections.Counter(_IFC_GUID.findall(text))
  duplicates = sorted(g for g, n in counts.items() if n > 1)
  if duplicates:
    report.error("duplicate_guids", "%d GlobalId values are used more than "
                 "once (e.g. %s)" % (len(duplicates), ", ".join(duplicates[:3])))


def _check_dxf(report, path):
  try:
    pairs = list(inventory.dxf_pairs(common.read_text(path, 100)))
  except ValueError as exc:
    report.error("bad_dxf", str(exc))
    return
  if ("0", "SECTION") not in pairs or not pairs or pairs[-1] != ("0", "EOF"):
    report.error("bad_dxf", "expected SECTION blocks and a final 0/EOF pair")
    return
  entities, section, pending = 0, None, None
  for code, value in pairs:
    if code == "0":
      pending = value
      if value == "ENDSEC":
        section = None
      elif section == "ENTITIES":
        entities += 1
    elif code == "2" and pending == "SECTION":
      section, pending = value, None
  report.result["facts"]["entities"] = entities
  if entities == 0:
    report.warn("no_entities", "the ENTITIES section is empty")


def _check_text(report, path, ext):
  text = common.read_text(path)
  if not text.strip():
    report.error("empty", "the file holds only whitespace")
    return
  if ext == ".json":
    try:
      json.loads(text)
    except ValueError as exc:
      report.error("bad_json", str(exc))
  elif ext == ".xml":
    try:
      ET.fromstring(text.encode("utf-8"))
    except ET.ParseError as exc:
      report.error("bad_xml", str(exc))
  elif ext == ".py":
    try:
      compile(text, path, "exec")
    except SyntaxError as exc:
      report.error("syntax_error", "line %s: %s" % (exc.lineno, exc.msg))
  elif ext in (".md", ".txt", ".html", ".htm"):
    _scan_placeholders(report, text)


def validate_path(path, depth=0):
  """Checks one deliverable file.

  Args:
    path: File to check.
    depth: Archive nesting level; callers leave it at 0.

  Returns:
    {"path", "exists", "size", "kind", "ok", "problems": [{"code", "severity",
    "detail"}], "facts": {}}. ok is False when any problem is an error.
  """
  report = _Report(path)
  result = report.result
  if not os.path.isfile(path):
    report.error("missing", "no file at this path")
    return result
  result["exists"] = True
  result["size"] = os.path.getsize(path)
  if result["size"] == 0:
    report.error("empty", "the file is 0 bytes")
    return result
  ext = common.ext_of(path)
  try:
    if ext == ".docx":
      _check_docx(report, path)
    elif ext in (".xlsx", ".xlsm"):
      _check_xlsx(report, path)
    elif ext == ".pdf":
      _check_pdf(report, path)
    elif ext == ".zip":
      if depth < MAX_DEPTH:
        _check_zip(report, path, depth)
    elif ext == ".ifc":
      _check_ifc(report, path)
    elif ext == ".dxf":
      _check_dxf(report, path)
    elif ext in common.NATIVE_TEXT or ext in (".html", ".htm"):
      _check_text(report, path, ext)
  except Exception as exc:  # pylint: disable=broad-except
    report.warn("check_failed", "%s: %s" % (type(exc).__name__, exc))
  return result


def validate_many(paths):
  """Checks several files; ok is True only when every file is ok."""
  results = [validate_path(p) for p in paths]
  return {"ok": all(r["ok"] for r in results), "results": results}


def format_text(summary):
  """Renders a validation summary for a terminal."""
  lines = []
  for result in summary["results"]:
    facts = ", ".join(
        "%s=%s" % (k, common.clip(v, 60))
        for k, v in sorted(result["facts"].items()))
    lines.append("%s %s (%d bytes%s)" % (
        "OK  " if result["ok"] else "FAIL", result["path"], result["size"],
        "; " + facts if facts else ""))
    for problem in result["problems"]:
      lines.append("  - [%s] %s: %s" % (
          problem["severity"], problem["code"], problem["detail"]))
  lines.append("RESULT: %s" % ("all files pass the format checks"
                               if summary["ok"] else "errors found"))
  return "\n".join(lines) + "\n"


def main(argv=None):
  parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
  parser.add_argument("paths", nargs="+")
  parser.add_argument("--json", action="store_true")
  args = parser.parse_args(argv)
  common.safe_output()
  summary = validate_many(args.paths)
  if args.json:
    sys.stdout.write(json.dumps(summary, indent=1, sort_keys=True) + "\n")
  else:
    sys.stdout.write(format_text(summary))
  return 0 if summary["ok"] else 1


if __name__ == "__main__":
  sys.exit(main())
