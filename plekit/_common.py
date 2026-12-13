"""Helpers shared by the plekit modules (standard library only, Python 3.8+)."""

import json
import os
import sys
import xml.etree.ElementTree as ET
import zipfile

_KIND_EXTS = {
    "pdf": (".pdf",),
    "spreadsheet": (".xlsx", ".xlsm", ".xls", ".csv", ".tsv", ".ods"),
    "document": (".docx", ".doc", ".md", ".txt", ".rtf", ".odt"),
    "email": (".eml", ".msg"),
    "cad": (".dxf", ".dwg", ".fcstd"),
    "bim": (".ifc",),
    "image": (".png", ".jpg", ".jpeg", ".gif", ".tif", ".tiff", ".bmp", ".svg"),
    "data": (".json", ".yaml", ".yml", ".xml", ".toml"),
    "code": (".py", ".cc", ".cpp", ".c", ".h", ".js", ".ts", ".sh", ".ipynb"),
    "web": (".html", ".htm"),
    "archive": (".zip", ".tar", ".gz", ".tgz", ".7z"),
}
KINDS = {ext: kind for kind, exts in _KIND_EXTS.items() for ext in exts}

# Folders never descended into when walking a project.
SKIP_DIRS = frozenset((".git", "__pycache__", "node_modules", ".venv"))

# Extensions whose content is already plain text and can be searched directly.
NATIVE_TEXT = frozenset((
    ".md", ".txt", ".csv", ".tsv", ".json", ".yaml", ".yml", ".xml", ".toml",
    ".py", ".cc", ".cpp", ".c", ".h", ".js", ".ts", ".sh", ".ifc", ".svg"))


def ext_of(path):
  """Returns the lower-case extension of a path, including the dot."""
  return os.path.splitext(path)[1].lower()


def kind_of(path):
  """Classifies a path by extension into one of the plekit kinds."""
  return KINDS.get(ext_of(path), "other")


def read_bytes(path, limit_mb=50):
  """Reads at most limit_mb megabytes of a file."""
  with open(path, "rb") as f:
    return f.read(int(limit_mb * 1024 * 1024))


def decode(data):
  """Decodes bytes as UTF-8 (with or without BOM), falling back to Latin-1."""
  try:
    return data.decode("utf-8-sig")
  except UnicodeDecodeError:
    return data.decode("latin-1")


def read_text(path, limit_mb=5):
  """Reads a text file, tolerating unknown encodings."""
  return decode(read_bytes(path, limit_mb))


def zip_xml(path, member):
  """Parses one XML member of a zip container (docx, xlsx, ...)."""
  with zipfile.ZipFile(path) as z:
    return ET.fromstring(z.read(member))


def local(tag):
  """Strips the XML namespace from an element tag."""
  return tag.rsplit("}", 1)[-1]


def write_json(obj, path):
  """Writes deterministic JSON, creating parent directories."""
  parent = os.path.dirname(os.path.abspath(path))
  os.makedirs(parent, exist_ok=True)
  with open(path, "w", newline="\n") as f:
    json.dump(obj, f, indent=1, sort_keys=True)
    f.write("\n")


def write_text(text, path):
  """Writes UTF-8 text with LF endings, creating parent directories."""
  parent = os.path.dirname(os.path.abspath(path))
  os.makedirs(parent, exist_ok=True)
  with open(path, "w", encoding="utf-8", newline="\n") as f:
    f.write(text)


def safe_output():
  """Keeps a report printing when the console cannot encode a character.

  Document text carries symbols such as a one-half sign; under a non-UTF-8
  console encoding one of them would otherwise end the script with a traceback.
  """
  for stream in (sys.stdout, sys.stderr):
    try:
      stream.reconfigure(errors="backslashreplace")
    except (AttributeError, ValueError):
      pass


def clip(text, n):
  """Collapses whitespace and truncates to n characters."""
  text = " ".join(str(text).split())
  return text if len(text) <= n else text[:max(0, n - 3)] + "..."
