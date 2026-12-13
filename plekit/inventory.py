"""Inventories a project folder: what each file is, and which look superseded.

  python3 inventory.py ROOT [--out DIR] [--max-files N]

Writes DIR/inventory.json (complete) and DIR/inventory.md (bounded summary) and
prints the summary. Revision and "superseded" detection are filename and folder
heuristics: treat them as leads to confirm against transmittals and title
blocks, not as facts.
"""

import argparse
import collections
import datetime
import email
import email.policy
import json
import os
import re
import struct
import sys
import zipfile

try:
  from . import _common as common
except ImportError:  # run as a plain script
  sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
  import _common as common

SKIP_DIRS = common.SKIP_DIRS
_SEP = r"[\s_\-.]"
_REV_PATTERNS = (
    re.compile(r"(?i)(?:^|%s)rev(?:ision)?%s?([a-z]{1,2}|\d{1,3})(?=$|%s)" % (
        _SEP, _SEP, _SEP)),
    # one or two digits only: V101 and R100 are equipment tags, not revisions
    re.compile(r"(?i)(?:^|%s)v(\d{1,2})(?=$|%s)" % (_SEP, _SEP)),
    re.compile(r"(?i)%sr(\d{1,2})$" % _SEP),
)
_HINTS = (
    ("superseded", re.compile(
        r"(?<![a-z])(superseded|obsolete|void|withdrawn|cancell?ed|rescinded|"
        r"do[\s_\-]not[\s_\-]use)"
        r"(?![a-z])")),
    ("archived", re.compile(r"(?<![a-z])(archive|archived|old)(?![a-z])")),
    ("draft", re.compile(r"(?<![a-z])(draft|preliminary)(?![a-z])")),
)


def parse_revision(filename):
  """Splits a file name into a normalised document id and a revision token.

  Args:
    filename: A file name, with or without extension.

  Returns:
    (doc_id, revision): revision is an upper-case letter code, a number without
    leading zeros, or None when the name carries no revision marker.
  """
  stem = os.path.splitext(os.path.basename(filename))[0]
  revision = None
  for pattern in _REV_PATTERNS:
    match = pattern.search(stem)
    if match:
      token = match.group(1)
      revision = str(int(token)) if token.isdigit() else token.upper()
      stem = stem[:match.start()] + stem[match.end():]
      break
  doc_id = re.sub(r"[\s_.]+", "-", stem.lower())
  doc_id = re.sub(r"-{2,}", "-", doc_id).strip("-")
  return doc_id, revision


def _status_hint(rel_path):
  """Returns "superseded", "archived", "draft" or None from path wording."""
  lowered = rel_path.lower()
  for label, pattern in _HINTS:
    if pattern.search(lowered):
      return label
  return None


def _rank(revision):
  """Orders revisions: letters before numbers, then by value."""
  if revision is None:
    return (-1, 0)
  if revision.isdigit():
    return (1, int(revision))
  value = 0
  for ch in revision:
    value = value * 26 + (ord(ch) - 64)
  return (0, value)


def _image_size(data):
  """Returns (width, height) for PNG, GIF and JPEG headers, else None."""
  if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
    return struct.unpack(">II", data[16:24])
  if data[:6] in (b"GIF87a", b"GIF89a") and len(data) >= 10:
    return struct.unpack("<HH", data[6:10])
  if data[:2] == b"\xff\xd8":
    i = 2
    while i + 9 < len(data):
      if data[i] != 0xFF:
        i += 1
        continue
      marker = data[i + 1]
      if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
        height, width = struct.unpack(">HH", data[i + 5:i + 9])
        return (width, height)
      i += 2 + struct.unpack(">H", data[i + 2:i + 4])[0]
  return None


def dxf_pairs(text):
  """Yields (group code, value) pairs of an ASCII DXF; raises ValueError if odd."""
  lines = text.splitlines()
  while lines and not lines[-1].strip():
    lines.pop()
  if len(lines) % 2:
    raise ValueError("odd number of lines: group codes and values do not pair")
  for i in range(0, len(lines), 2):
    yield lines[i].strip(), lines[i + 1].strip()


def _dxf_meta(path):
  layers, entities, section, pending = [], 0, None, None
  for code, value in dxf_pairs(common.read_text(path, 20)):
    if code == "0":
      pending = value
      if value == "ENDSEC":
        section = None
      elif section == "ENTITIES":
        entities += 1
    elif code == "2" and pending == "SECTION":
      section, pending = value, None
    elif code == "2" and pending == "LAYER" and section == "TABLES":
      if value not in layers and len(layers) < 50:
        layers.append(value)
      pending = None
  return {"layers": layers, "entities": entities}


def _ifc_meta(path):
  text = common.read_text(path, 50)
  schema = re.search(r"FILE_SCHEMA\s*\(\s*\(\s*'([^']+)'", text)
  types = collections.Counter(
      re.findall(r"(?m)^\s*#\d+\s*=\s*([A-Z0-9_]+)\s*\(", text))
  return {
      "schema": schema.group(1) if schema else None,
      "entities": sum(types.values()),
      "top_types": ["%s x%d" % kv for kv in types.most_common(8)],
  }


def _meta(path, ext):
  """Returns cheap, kind-specific facts about one file."""
  if ext == ".pdf":
    pages = len(re.findall(rb"/Type\s*/Page\b", common.read_bytes(path)))
    return {"pages": pages or None}
  if ext in (".xlsx", ".xlsm"):
    root = common.zip_xml(path, "xl/workbook.xml")
    return {"sheets": [e.get("name") for e in root.iter()
                       if common.local(e.tag) == "sheet"]}
  if ext == ".docx":
    root = common.zip_xml(path, "word/document.xml")
    lines = []
    for para in root.iter():
      if common.local(para.tag) == "p":
        text = "".join(t.text or "" for t in para.iter()
                       if common.local(t.tag) == "t").strip()
        if text:
          lines.append(text)
    return {"paragraphs": len(lines),
            "first_line": common.clip(lines[0], 120) if lines else ""}
  if ext == ".eml":
    message = email.message_from_bytes(
        common.read_bytes(path), policy=email.policy.default)
    return {"subject": common.clip(message.get("Subject", ""), 160),
            "from": common.clip(message.get("From", ""), 80),
            "date": common.clip(message.get("Date", ""), 40),
            "attachments": sum(1 for _ in message.iter_attachments())}
  if ext == ".dxf":
    return _dxf_meta(path)
  if ext == ".ifc":
    return _ifc_meta(path)
  if ext in (".csv", ".tsv"):
    lines = common.read_text(path).splitlines()
    return {"rows": len(lines),
            "header": common.clip(lines[0], 200) if lines else ""}
  if ext == ".json" and os.path.getsize(path) <= 5 * 1024 * 1024:
    data = json.loads(common.read_text(path))
    if isinstance(data, dict):
      return {"top_keys": sorted(str(k) for k in data)[:20]}
    return {"top_type": type(data).__name__,
            "length": len(data) if isinstance(data, list) else None}
  if ext in (".png", ".gif", ".jpg", ".jpeg"):
    size = _image_size(common.read_bytes(path, 1))
    return {"width": size[0], "height": size[1]} if size else {}
  if ext == ".zip":
    with zipfile.ZipFile(path) as z:
      names = z.namelist()
    return {"members": len(names), "sample": names[:10]}
  return {}


def _candidates(files):
  """Groups files that look like revisions of one document."""
  groups = collections.defaultdict(list)
  for entry in files:
    groups[(entry["kind"], entry["ext"], entry["doc_id"])].append(entry)
  out = []
  for (kind, _, doc_id), members in sorted(groups.items()):
    revisions = {m["revision"] for m in members}
    hinted = [m for m in members if m["status_hint"] == "superseded"]
    if len(members) < 2 or (len(revisions) < 2 and not hinted):
      continue
    # a file marked superseded, archived or draft never outranks a clean one
    ordered = sorted(members, key=lambda m: (
        m["status_hint"] not in ("superseded", "archived", "draft"),
        _rank(m["revision"]), m["mtime"]))
    out.append({
        "doc_id": doc_id,
        "kind": kind,
        "latest": ordered[-1]["path"],
        "older": [m["path"] for m in ordered[:-1]],
    })
  return out


def scan(root, max_files=5000):
  """Walks a folder and describes every file.

  Args:
    root: Folder to scan; it is never written to.
    max_files: Stop after this many files and set "truncated".

  Returns:
    A JSON-serialisable dict; see PLAN.md Task 2 for the keys.
  """
  root = os.path.abspath(root)
  files, truncated = [], False
  for folder, dirs, names in os.walk(root):
    dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
    for name in sorted(names):
      if len(files) >= max_files:
        truncated = True
        break
      path = os.path.join(folder, name)
      rel = os.path.relpath(path, root).replace(os.sep, "/")
      ext = common.ext_of(name)
      doc_id, revision = parse_revision(name)
      entry = {
          "path": rel, "ext": ext, "kind": common.kind_of(name), "meta": {},
          "doc_id": doc_id, "revision": revision,
          "status_hint": _status_hint(rel), "error": None,
          "size": 0, "mtime": "",
      }
      try:
        stat = os.stat(path)
        entry["size"] = stat.st_size
        entry["mtime"] = datetime.datetime.utcfromtimestamp(
            stat.st_mtime).strftime("%Y-%m-%dT%H:%M:%SZ")
        entry["meta"] = _meta(path, ext)
      except Exception as exc:  # pylint: disable=broad-except
        entry["error"] = "%s: %s" % (type(exc).__name__, common.clip(exc, 160))
      files.append(entry)
    if truncated:
      break
  files.sort(key=lambda e: e["path"])
  return {
      "root": root,
      "total_files": len(files),
      "total_bytes": sum(e["size"] for e in files),
      "truncated": truncated,
      "by_kind": dict(collections.Counter(e["kind"] for e in files)),
      "files": files,
      "superseded_candidates": _candidates(files),
  }


def _details(entry):
  """Summarises one file's meta in a few words."""
  if entry["error"]:
    return "ERROR: " + entry["error"]
  meta = entry["meta"]
  if meta.get("pages"):
    return "%d p" % meta["pages"]
  if "sheets" in meta:
    return "sheets: " + common.clip(", ".join(meta["sheets"]), 80)
  if "first_line" in meta:
    return common.clip(meta["first_line"], 80)
  if "subject" in meta:
    return "subject: " + common.clip(meta["subject"], 70)
  if "layers" in meta:
    return "%d layers, %d entities" % (len(meta["layers"]), meta["entities"])
  if "schema" in meta:
    return "%s, %d entities" % (meta["schema"], meta["entities"])
  if "rows" in meta:
    return "%d rows" % meta["rows"]
  if "width" in meta:
    return "%dx%d px" % (meta["width"], meta["height"])
  if "members" in meta:
    return "%d members" % meta["members"]
  return ""


def format_markdown(inv, max_rows=150):
  """Renders an inventory as a bounded Markdown summary."""
  kinds = ", ".join(
      "%s %d" % kv for kv in sorted(inv["by_kind"].items(), key=lambda kv: -kv[1]))
  lines = [
      "## Project files: %d files, %.1f MB" % (
          inv["total_files"], inv["total_bytes"] / 1048576.0),
      "Root: %s" % inv["root"],
      "By kind: %s" % (kinds or "none"),
  ]
  if inv["truncated"]:
    lines.append("NOTE: the scan stopped at the file limit; more files exist.")
  lines += ["", "### Superseded-revision candidates",
            "Heuristic from file names and folders. Confirm against "
            "transmittals, revision tables and title blocks before relying on it."]
  groups = inv["superseded_candidates"]
  for group in groups[:15]:
    lines.append("- %s (%s): latest `%s`; older: %s" % (
        group["doc_id"], group["kind"], group["latest"],
        ", ".join("`%s`" % p for p in group["older"][:4])))
  if len(groups) > 15:
    lines.append("- ... %d more groups in inventory.json" % (len(groups) - 15))
  if not groups:
    lines.append("- none found by name")
  flagged = [e["path"] for e in inv["files"] if e["status_hint"]]
  if flagged:
    lines.append("Paths worded as superseded/archived/draft: %d (see "
                 "status_hint in inventory.json)" % len(flagged))
  lines += ["", "### Files", "| path | kind | size | details | rev |",
            "|---|---|---|---|---|"]
  for entry in inv["files"][:max_rows]:
    lines.append("| %s | %s | %d | %s | %s |" % (
        entry["path"], entry["kind"], entry["size"],
        _details(entry).replace("|", "/"), entry["revision"] or ""))
  if len(inv["files"]) > max_rows:
    lines.append("... %d more files; see inventory.json" % (
        len(inv["files"]) - max_rows))
  return "\n".join(lines) + "\n"


def main(argv=None):
  parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
  parser.add_argument("root")
  parser.add_argument("--out", default="/tmp/plekit-out")
  parser.add_argument("--max-files", type=int, default=5000)
  args = parser.parse_args(argv)
  common.safe_output()
  inv = scan(args.root, args.max_files)
  text = format_markdown(inv)
  common.write_json(inv, os.path.join(args.out, "inventory.json"))
  common.write_text(text, os.path.join(args.out, "inventory.md"))
  sys.stdout.write(text)
  return 0


if __name__ == "__main__":
  sys.exit(main())
