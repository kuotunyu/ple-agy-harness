"""Builds a searchable plain-text copy of a project's documents.

  python3 extract.py ROOT --out DIR

Text goes to DIR/text/<relative path>.txt and DIR/text_manifest.json lists what
was extracted and how. Files that are already plain text are not copied. PDFs
need pdftotext, pypdf, PyMuPDF or pdfplumber in the container; without any of
them they are listed as having no extractable text.
"""

import argparse
import collections
import email
import email.policy
import html.parser
import os
import re
import shutil
import subprocess
import sys

try:
  from . import _common as common
  from . import inventory
except ImportError:  # run as a plain script
  sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
  import _common as common
  import inventory

PDF_BACKENDS = ("pdftotext", "pypdf", "fitz", "pdfplumber")
MAX_SHEET_ROWS = 5000
# A page with less text than this in an otherwise readable PDF is most likely a
# scan or a drawing; the agent is told to look at it as an image.
MIN_PAGE_CHARS = 40
NO_TEXT_PAGE = ("[little or no text layer on this page: probably scanned or"
                " drawn; render it or read it as an image before relying on it]")
_DXF_TEXT_ENTITIES = frozenset(
    ("TEXT", "MTEXT", "ATTRIB", "ATTDEF", "DIMENSION", "MULTILEADER", "LEADER"))


def _docx_text(path):
  import zipfile  # local: keeps the module import list short for script mode
  lines = []

  def para_text(elem):
    parts = []
    for t in elem.iter():
      tag = common.local(t.tag)
      if tag == "t":
        parts.append(t.text or "")
      elif tag in ("tab", "br", "cr"):
        parts.append(" ")
    return "".join(parts).strip()

  def cell_text(cell):
    # a cell may hold several paragraphs; keep them apart ("Item 1; Item 2")
    paras = [para_text(p) for p in cell.iter() if common.local(p.tag) == "p"]
    return "; ".join(p for p in paras if p)

  def walk(elem):
    tag = common.local(elem.tag)
    if tag == "tbl":
      for row in elem:
        if common.local(row.tag) == "tr":
          cells = [cell_text(c) for c in row if common.local(c.tag) == "tc"]
          lines.append(" | ".join(cells))
    elif tag == "p":
      text = para_text(elem)
      if text:
        lines.append(text)
    else:
      for child in elem:
        walk(child)

  walk(common.zip_xml(path, "word/document.xml"))
  # headers, footers and notes carry document numbers, revisions and caveats
  with zipfile.ZipFile(path) as z:
    extra = sorted(n for n in z.namelist() if re.match(
        r"word/(header\d*|footer\d*|footnotes|endnotes)\.xml$", n))
  for member in extra:
    before = len(lines)
    walk(common.zip_xml(path, member))
    if len(lines) > before:
      lines.insert(before, "[%s]" % member.split("/")[-1][:-4])
  return "\n".join(lines) + "\n"


def xlsx_sheets(path):
  """Yields (sheet name, worksheet root element) for every sheet of a workbook."""
  import zipfile  # local: keeps the module import list short for script mode
  import xml.etree.ElementTree as ET
  with zipfile.ZipFile(path) as z:
    names = z.namelist()
    book = ET.fromstring(z.read("xl/workbook.xml"))
    targets = {}
    if "xl/_rels/workbook.xml.rels" in names:
      for rel in ET.fromstring(z.read("xl/_rels/workbook.xml.rels")):
        targets[rel.get("Id")] = rel.get("Target", "")
    fallback = sorted(n for n in names
                      if re.match(r"xl/worksheets/sheet\d+\.xml$", n))
    for i, sheet in enumerate(e for e in book.iter()
                              if common.local(e.tag) == "sheet"):
      rid = next((v for k, v in sheet.attrib.items()
                  if common.local(k) == "id"), None)
      target = targets.get(rid, "")
      member = ("xl/" + target.lstrip("/")) if target else ""
      member = member.replace("xl/xl/", "xl/")
      if member not in names:
        member = fallback[i] if i < len(fallback) else None
      if member:
        yield sheet.get("name"), ET.fromstring(z.read(member))


def xlsx_shared_strings(path):
  """Returns the workbook's shared strings (empty when it has none)."""
  try:
    root = common.zip_xml(path, "xl/sharedStrings.xml")
  except KeyError:
    return []
  return ["".join(t.text or "" for t in si.iter() if common.local(t.tag) == "t")
          for si in root if common.local(si.tag) == "si"]


def xlsx_cells(sheet_root, shared):
  """Yields (ref, formula or None, value or None, type) for each cell."""
  for cell in sheet_root.iter():
    if common.local(cell.tag) != "c":
      continue
    kind, formula, value = cell.get("t"), None, None
    for child in cell:
      tag = common.local(child.tag)
      if tag == "f":
        formula = child.text or ""
      elif tag == "v":
        value = child.text
      elif tag == "is":
        value = "".join(t.text or "" for t in child.iter()
                        if common.local(t.tag) == "t")
    if kind == "s" and value is not None:
      try:
        value = shared[int(value)]
      except (ValueError, IndexError):
        pass
    yield cell.get("r") or "", formula, value, kind


def _xlsx_text(path):
  shared = xlsx_shared_strings(path)
  out = []
  for name, root in xlsx_sheets(path):
    out.append("# Sheet: %s" % name)
    rows = collections.OrderedDict()
    for ref, formula, value, _ in xlsx_cells(root, shared):
      if formula is not None:
        shown = "=%s -> %s" % (
            formula, value if value is not None else "(no cached value)")
      elif value is None:
        continue
      else:
        shown = value
      rows.setdefault(re.sub(r"[A-Z]+", "", ref), []).append(
          "%s: %s" % (ref, shown))
    for i, cells in enumerate(rows.values()):
      if i >= MAX_SHEET_ROWS:
        out.append("... %d more rows not shown" % (len(rows) - MAX_SHEET_ROWS))
        break
      out.append(" | ".join(cells))
  return "\n".join(out) + "\n"


class _HtmlText(html.parser.HTMLParser):

  def __init__(self):
    html.parser.HTMLParser.__init__(self)
    self.parts, self._skip = [], 0

  def handle_starttag(self, tag, attrs):
    if tag in ("script", "style"):
      self._skip += 1
    elif tag in ("p", "br", "div", "tr", "li", "h1", "h2", "h3", "h4"):
      self.parts.append("\n")

  def handle_endtag(self, tag):
    if tag in ("script", "style") and self._skip:
      self._skip -= 1

  def handle_data(self, data):
    if not self._skip:
      self.parts.append(data)


def html_to_text(markup):
  """Strips tags, scripts and styles from HTML."""
  parser = _HtmlText()
  parser.feed(markup)
  return "".join(parser.parts).strip() + "\n"


def _eml_text(path):
  message = email.message_from_bytes(
      common.read_bytes(path), policy=email.policy.default)
  lines = ["%s: %s" % (h, message.get(h, ""))
           for h in ("Subject", "From", "To", "Cc", "Date") if message.get(h)]
  body = message.get_body(preferencelist=("plain", "html"))
  content = body.get_content() if body is not None else ""
  if body is not None and body.get_content_type() == "text/html":
    content = html_to_text(content)
  attachments = [a.get_filename() or "(unnamed)"
                 for a in message.iter_attachments()]
  if attachments:
    lines.append("Attachments: " + ", ".join(attachments))
  return "\n".join(lines) + "\n\n" + content.strip() + "\n"


_MTEXT_CODES = re.compile(
    r"\\[ACcFfHhQTWp][^;\\{}]*;|\\[LlOoKkNn]|[{}]")
_DXF_SPECIAL = (("%%c", "\u00f8"), ("%%C", "\u00f8"), ("%%d", "\u00b0"),
                ("%%D", "\u00b0"), ("%%p", "\u00b1"), ("%%P", "\u00b1"))


def clean_dxf_text(text):
  """Turns MTEXT formatting into plain text (paragraph breaks become " / ")."""
  text = text.replace("\\P", " / ").replace("\\~", " ")
  text = re.sub(r"\\S([^;^#/]*)[\^#/]([^;]*);", r"\1/\2", text)  # stacked 1/2
  text = _MTEXT_CODES.sub("", text).replace("\\\\", "\\")
  for code, char in _DXF_SPECIAL:
    text = text.replace(code, char)
  return re.sub(r"[ \t]+", " ", text).strip(" /")


def _dxf_number(value):
  try:
    number = float(value)
  except ValueError:
    return value
  return ("%.4f" % number).rstrip("0").rstrip(".")


def _dxf_text(path):
  out, kind, layer, texts, measured = [], None, "", [], None

  def flush():
    if kind not in _DXF_TEXT_ENTITIES:
      return
    # code 3 holds the first chunks of a long MTEXT and code 1 the last one;
    # elsewhere (an ATTDEF's prompt and default) they are separate strings
    text = clean_dxf_text(("" if kind == "MTEXT" else " ").join(texts))
    if kind == "DIMENSION" and measured is not None:
      # "<>" (or no override) shows the measured length
      text = (text.replace("<>", measured) if "<>" in text
              else text or measured)
      text = "dim %s" % text
    if text:
      out.append("%s\t%s" % (layer, text))

  for code, value in inventory.dxf_pairs(common.read_text(path, 20)):
    if code == "0":
      flush()
      kind, layer, texts, measured = value, "", [], None
    elif code == "8":
      layer = value
    elif code in ("1", "3"):
      texts.append(value)
    elif code == "42" and kind == "DIMENSION":
      measured = _dxf_number(value)
  flush()
  return "\n".join(out) + "\n"


def _pdf_pages(path, backend):
  """Returns per-page text with one backend, or None if it cannot run."""
  if backend == "pdftotext":
    if not shutil.which("pdftotext"):
      return None
    done = subprocess.run(["pdftotext", "-layout", path, "-"],
                          capture_output=True, timeout=180, check=False)
    if done.returncode != 0:
      return None
    pages = common.decode(done.stdout).split("\f")
    if len(pages) > 1 and not pages[-1].strip():
      pages.pop()  # pdftotext ends every page, the last one too, with \f
    return pages
  try:
    if backend == "pypdf":
      import pypdf  # pylint: disable=import-outside-toplevel
      with open(path, "rb") as handle:  # PdfReader(path) leaves the file open
        return [p.extract_text() or "" for p in pypdf.PdfReader(handle).pages]
    if backend == "fitz":
      import fitz  # pylint: disable=import-outside-toplevel
      with fitz.open(stream=common.read_bytes(path, 500), filetype="pdf") as doc:
        return [page.get_text() for page in doc]
    if backend == "pdfplumber":
      import pdfplumber  # pylint: disable=import-outside-toplevel
      # Our own handle: pdfplumber.open(path) leaks its file when parsing fails.
      with open(path, "rb") as handle:
        with pdfplumber.open(handle) as doc:
          return [page.extract_text() or "" for page in doc.pages]
  except ImportError:
    return None
  return None


def _pdf_text(path, backends):
  ran = False
  for backend in backends:
    try:
      pages = _pdf_pages(path, backend)
    except Exception:  # pylint: disable=broad-except
      pages = None
    if pages is None:
      continue
    ran = True
    if "".join(pages).strip():
      text = "".join(
          "=== page %d ===\n%s\n" % (i + 1, p.strip()
                                     if len(p.strip()) >= MIN_PAGE_CHARS
                                     else (p.strip() + "\n" + NO_TEXT_PAGE).strip())
          for i, p in enumerate(pages))
      return text, backend
    if backend in ("pdftotext", "fitz"):
      break  # a reliable reader found no text; the others will not either
  return None, ("empty" if ran else "unavailable")


def extract_file(path, pdf_backends=None):
  """Extracts searchable text from one file.

  Args:
    path: File to read.
    pdf_backends: PDF extractors to try in order; None means all known ones.

  Returns:
    {"text": str or None, "method": str, "error": str or None}. method is
    "native" for files that are already plain text, "unsupported" for formats
    with no extractor, "unavailable" when no PDF extractor exists here and
    "empty" when an extractor ran but found no text (likely a scan).
  """
  ext = common.ext_of(path)
  backends = PDF_BACKENDS if pdf_backends is None else pdf_backends
  try:
    if ext == ".pdf":
      text, method = _pdf_text(path, backends)
    elif ext == ".docx":
      text, method = _docx_text(path), "docx-xml"
    elif ext in (".xlsx", ".xlsm"):
      text, method = _xlsx_text(path), "xlsx-xml"
    elif ext == ".eml":
      text, method = _eml_text(path), "eml"
    elif ext in (".html", ".htm"):
      text, method = html_to_text(common.read_text(path)), "html"
    elif ext == ".dxf":
      text, method = _dxf_text(path), "dxf-text"
    elif ext in common.NATIVE_TEXT:
      text, method = None, "native"
    else:
      text, method = None, "unsupported"
  except Exception as exc:  # pylint: disable=broad-except
    return {"text": None, "method": "error",
            "error": "%s: %s" % (type(exc).__name__, common.clip(exc, 160))}
  return {"text": text, "method": method, "error": None}


def build_cache(root, out_dir, pdf_backends=None, max_file_mb=50):
  """Extracts every document under root into out_dir/text.

  Args:
    root: Project folder; never written to (unless out_dir is inside it).
    out_dir: Where the cache and text_manifest.json go.
    pdf_backends: See extract_file.
    max_file_mb: Larger files are skipped and recorded as such.

  Returns:
    The manifest dict, also written to out_dir/text_manifest.json.
  """
  root, out_dir = os.path.abspath(root), os.path.abspath(out_dir)
  files = []
  for folder, dirs, names in os.walk(root):
    dirs[:] = sorted(
        d for d in dirs if d not in common.SKIP_DIRS
        and os.path.abspath(os.path.join(folder, d)) != out_dir)
    for name in sorted(names):
      path = os.path.join(folder, name)
      rel = os.path.relpath(path, root).replace(os.sep, "/")
      entry = {"path": rel, "cache": None, "chars": 0, "method": "",
               "error": None}
      if os.path.getsize(path) > max_file_mb * 1024 * 1024:
        entry["method"] = "skipped-too-large"
      else:
        result = extract_file(path, pdf_backends)
        entry["method"], entry["error"] = result["method"], result["error"]
        if result["text"] is not None:
          entry["cache"] = "text/" + rel + ".txt"
          entry["chars"] = len(result["text"])
          common.write_text(result["text"], os.path.join(out_dir, entry["cache"]))
      files.append(entry)
  files.sort(key=lambda e: e["path"])
  manifest = {
      "root": root,
      "files": files,
      "by_method": dict(collections.Counter(e["method"] for e in files)),
      "no_text": [e["path"] for e in files
                  if e["method"] in ("unavailable", "empty")],
  }
  common.write_json(manifest, os.path.join(out_dir, "text_manifest.json"))
  return manifest


def format_summary(manifest, out_dir):
  """Renders a short usage note for the cache."""
  methods = ", ".join("%s %d" % kv for kv in sorted(manifest["by_method"].items()))
  lines = [
      "## Text cache: %s" % os.path.join(out_dir, "text"),
      "Files by extraction method: %s" % (methods or "none"),
  ]
  errors = [e["path"] for e in manifest["files"] if e["error"]]
  if errors:
    lines.append("Could not be read (%d): %s" % (
        len(errors), ", ".join(errors[:20])))
  if manifest["no_text"]:
    lines.append(
        "No extractable text (%d; scanned or drawn pages need a viewer or "
        "OCR): %s" % (len(manifest["no_text"]),
                      ", ".join(manifest["no_text"][:30])))
  text_dir = os.path.join(out_dir, "text")
  if os.path.isdir(text_dir):
    lines.append('Search documents and native text together: grep -rn "keyword" '
                 "%s %s" % (text_dir, manifest["root"]))
  else:  # every file was already plain text, so nothing was cached
    lines.append("All files are plain text (nothing cached); search them directly: "
                 'grep -rn "keyword" %s' % manifest["root"])
  return "\n".join(lines) + "\n"


def main(argv=None):
  parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
  parser.add_argument("root")
  parser.add_argument("--out", default="/tmp/plekit-out")
  args = parser.parse_args(argv)
  common.safe_output()
  manifest = build_cache(args.root, args.out)
  sys.stdout.write(format_summary(manifest, args.out))
  return 0


if __name__ == "__main__":
  sys.exit(main())
