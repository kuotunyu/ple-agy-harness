"""Requirement ledger: every requirement, limit and deliverable of a task.

  python3 reqs.py load ROWS.jsonl      add many rows (JSON Lines, JSON or CSV)
  python3 reqs.py add --kind hard --text "..." --source FILE --clause 4.2
  python3 reqs.py set R003 R004 --status met --evidence "0.82 <= 1.0"
  python3 reqs.py list [--open] [--kind hard]
  python3 reqs.py check                problems, and clauses no row cites yet
  python3 reqs.py skip --source FILE --why "..." 4.2 "line 17"
                                       read, and does not apply to this task
  python3 reqs.py export --csv OUT.csv [--columns document=source,...]

The ledger is OUT/requirements.jsonl; OUT defaults to /tmp/plekit-out, the
folder inventory.py and extract.py write to. One row per requirement:

  kind     hard (a miss fails the work), soft, deliverable, or info
  text     the requirement in one sentence
  source   the file it comes from (path as listed in the inventory), or
           "instruction"
  clause   where in that file (section, table, note number)
  value, units, items   the limit it sets and what it binds
  path     for a deliverable row: where the file must be written
  status   open, met, not_met or waived; evidence says how it was checked

`check` uses the inventory and the text cache to verify that each cited file
exists, is not a superseded revision, and really contains the cited clause and
numbers. It lists numbered clauses with requirement wording that no row cites
yet, and, in the task statement (OUT/instruction.md) and the documents the
ledger cites, requirement lines under no numbered clause that no row records.
It reads documents; it never decides whether a requirement is met.
"""

import argparse
import collections
import csv
import json
import os
import re
import sys

try:
  from . import _common as common
except ImportError:  # run as a plain script
  sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
  import _common as common

DEFAULT_OUT = "/tmp/plekit-out"
LEDGER_NAME = "requirements.jsonl"
# Clauses and lines the agent read and decided do not apply (reqs.py skip).
REVIEWED_NAME = "reviewed.jsonl"
# A copy of the task statement that the harness leaves in OUT, scanned like a
# document under the source name "instruction".
INSTRUCTION_NAME = "instruction.md"
FIELDS = ("id", "kind", "status", "text", "source", "clause", "value", "units",
          "items", "path", "contains", "evidence", "note")
KINDS = ("hard", "soft", "deliverable", "info")
STATUSES = ("open", "met", "not_met", "waived")
INSTRUCTION = "instruction"
# Sources that name one of the task's apps (MCP servers), not a file
APP_PREFIXES = ("app:", "mcp:")
ALIASES = {
    "document": "source", "doc": "source", "file": "source",
    "requirement": "text", "description": "text", "section": "clause",
    "unit": "units", "type": "kind", "item": "items",
    "sections": "contains", "must_contain": "contains",
}
# Warnings that mean a row is wrong; export --verified leaves those out. The
# softer ones (source_ambiguous, source_maybe_stale, clause_not_found,
# value_not_near_clause) are often false alarms, and dropping a true hard
# limit costs far more than keeping a doubtful one, so they only warn.
DOUBTFUL = ("source_missing", "source_superseded")
# Kinds of file that carry requirements.
SCAN_KINDS = ("pdf", "document", "spreadsheet", "email", "web", "cad")
# How a kind of file is read for clauses: plain text, a spreadsheet extract
# ("A2: Note 1 | B2: ..."), or a drawing extract ("S-ANNO<tab>4. DECK ZONES ...").
SCAN_MODES = {"spreadsheet": "sheet", "cad": "drawing"}
# Skipping this item marks a whole document as read and not applicable.
WHOLE_DOCUMENT = "document"
STALE_HINTS = ("superseded", "archived", "draft")

_NORMATIVE = re.compile(
    r"\b(?:shall|must|required|requires?|minimum|maximum|"
    r"not\s+(?:to\s+)?exceed|(?:no|not)\s+(?:less|more|greater|fewer)\s+than|"
    r"at\s+least|at\s+most|limited\s+to|not\s+permitted|prohibited|may\s+not|"
    r"is\s+to\s+be|are\s+to\s+be|min\.|max\.)(?:\b|(?<=\.))"
    # comparison signs written as limits: <=, >=, and the Unicode forms
    r"|(?:<=|>=|\u2264|\u2265)\s*\d", re.I)
# Bullets, quote marks and table bars before a heading. One flat character class: a nested
# repeat such as (?:[-*#>|]+\s*)* backtracks exponentially on a long line of dashes.
_LEAD = r"^[\s\-*#>|]*"
_HEAD_WORD = re.compile(
    _LEAD + r"(section|sect\.?|sec\.?|clause|cl\.?|article|art\.?|paragraph|"
    r"para\.?|\xa7+|table|figure|fig\.?|note|appendix|annex|rule|"
    r"requirement|req\.?|item)\s*"
    r"((?:[A-Za-z]{1,6}[-.]?)?\d+[A-Za-z]?(?:[.\-]\d+[A-Za-z]?){0,5}|[A-Z])"
    r"(?![\w])", re.I)
_HEAD_ID = re.compile(
    _LEAD + r"(\d+(?:\.\d+){1,5}[a-z]?|"
    r"[A-Z]{1,6}[-.]?\d+[A-Za-z]?(?:[.\-]\d+[A-Za-z]?){0,5})[.):]?(?:\s+|$)")
# A bare letter-prefixed heading id counts as a clause (B-17.5, F-4, A1.2) only when the
# prefix is one letter or is joined by - or ., and no number part has four or more digits.
_LETTER_CLAUSE = re.compile(
    r"^(?:[A-Za-z][-.]?|[A-Za-z]{2,6}[-.])\d{1,3}[A-Za-z]?(?:[.\-]\d{1,3}[A-Za-z]?)*$")
# Heading words that add nothing to the number ("Section 4.2" is cited as 4.2).
_GENERIC = ("sec", "cl", "art", "para", "\xa7", "rule", "req", "item")
_CLAUSE_SPLIT = re.compile(r"\s*(?:[;,/&]|\band\b)\s*", re.I)
_CLAUSE_STRIP = re.compile(
    r"^(?:section|sect\.?|sec\.?|clause|cl\.?|article|art\.?|paragraph|"
    r"para\.?|\xa7+)\s*", re.I)
_NUMBER = re.compile(r"(?<![\w.])-?(?:\d[\d,]*(?:\.\d+)?|\.\d+)")
_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")
_AUTO_ID = re.compile(r"^R(\d+)$")
# A table-of-contents line: dot leaders, then a page number.
_CONTENTS = re.compile(r"\.{4,}\s*\d*\s*$|(?:\.\s){4,}\d*\s*$")
# Extract prefixes: a spreadsheet cell reference, a drawing layer name.
_CELL_PREFIX = re.compile(r"^[A-Z]{1,3}\d+:\s*")
_LAYER_PREFIX = re.compile(r"^[^\t]{1,60}\t")
# A drawing's general notes: "4. DECK ZONES ..." is note 4.
_DRAWING_NOTE = re.compile(r"^(\d{1,2})[.)]\s+\S")
# "line 12": a requirement line under no numbered clause
_LINE_REF = re.compile(r"^line\s*(\d+)$", re.I)
# A cited clause with this many requirement lines and only one row is listed
# as possibly holding more requirements than the ledger records.
THIN_LINES = 4
# A cited document with at most this many numbered clauses has all of them
# listed, not only those with requirement wording.
FULL_CLAUSES = 120


def ledger_path(out):
  return os.path.join(out, LEDGER_NAME)


def read_ledger(path):
  """Returns (rows, bad_lines); a missing file is an empty ledger."""
  rows, bad = [], 0
  if not os.path.isfile(path):
    return rows, bad
  for line in common.read_text(path, 50).splitlines():
    line = line.strip()
    if not line:
      continue
    try:
      row = json.loads(line)
    except ValueError:
      row = None
    if isinstance(row, dict):
      rows.append(row)
    else:
      bad += 1
  return rows, bad


def reviewed_path(out):
  return os.path.join(out, REVIEWED_NAME)


def read_reviewed(out):
  """Returns {source: {item: why}} for the clauses and lines marked skipped."""
  found = collections.defaultdict(dict)
  path = reviewed_path(out)
  if not os.path.isfile(path):
    return found
  for line in common.read_text(path, 20).splitlines():
    try:
      entry = json.loads(line)
    except ValueError:
      continue
    if isinstance(entry, dict) and entry.get("source") and entry.get("item"):
      found[entry["source"]][entry["item"]] = entry.get("why", "")
  return found


def normalize_item(item):
  """Writes a clause or line reference the way check() lists it."""
  text = " ".join(str(item).lower().split())
  if text in (WHOLE_DOCUMENT, "whole document", "all"):
    return WHOLE_DOCUMENT
  match = _LINE_REF.match(text)
  if match:
    return "line %d" % int(match.group(1))
  tokens = clause_tokens(item)
  return tokens[0] if tokens else ""


def skip_items(out, source, items, why):
  """Records clauses or lines of one source as read and not applicable.

  Returns:
    (recorded items, the source name as recorded, or None if no document of
    that name was found).
  """
  name = source.strip()
  if name.lower() == INSTRUCTION:
    name = INSTRUCTION
  else:
    entry, _ = find_source(name, load_corpus(out))
    if entry is None:
      return [], None
    name = entry["path"]
  done = []
  lines = []
  for item in items:
    norm = normalize_item(item)
    if norm and norm not in done:
      done.append(norm)
      lines.append(json.dumps({"source": name, "item": norm, "why": why}))
  if lines:
    path = reviewed_path(out)
    old = common.read_text(path, 20) if os.path.isfile(path) else ""
    common.write_text(old + "".join(l + "\n" for l in lines), path)
  return done, name


def write_ledger(rows, path):
  lines = [json.dumps(collections.OrderedDict(
      (name, row.get(name, "")) for name in FIELDS)) for row in rows]
  common.write_text("".join(line + "\n" for line in lines), path)


def clean_row(raw):
  """Maps a loose dict onto the ledger fields.

  Returns:
    (row, problems, ignored): problems is a list of reasons the row cannot be
    used, ignored the keys that are not ledger fields.
  """
  row = dict.fromkeys(FIELDS, "")
  ignored = []
  for key, value in raw.items():
    name = str(key).strip().lower()
    name = ALIASES.get(name, name)
    if name not in FIELDS:
      ignored.append(str(key))
      continue
    if value is None:
      value = ""
    if isinstance(value, (list, tuple)):
      value = "; ".join(str(v) for v in value)
    row[name] = str(value).strip()
  row["kind"] = row["kind"].lower()
  row["status"] = row["status"].lower() or "open"
  problems = []
  if not row["text"]:
    problems.append("text is empty")
  if row["kind"] not in KINDS:
    problems.append('kind "%s" is not one of %s' % (
        row["kind"], ", ".join(KINDS)))
  if row["status"] not in STATUSES:
    problems.append('status "%s" is not one of %s' % (
        row["status"], ", ".join(STATUSES)))
  if row["kind"] == "deliverable" and not row["path"]:
    problems.append("a deliverable row needs path")
  return row, problems, ignored


def _next_number(rows):
  top = 0
  for row in rows:
    match = _AUTO_ID.match(str(row.get("id", "")))
    if match:
      top = max(top, int(match.group(1)))
  return top + 1


def add_rows(path, raws):
  """Appends rows to the ledger, giving ids to rows that have none.

  Returns:
    {"added": [ids], "rejected": [{"row": n, "reason": str}],
     "ignored_fields": [names]}; row numbers start at 1.
  """
  rows, _ = read_ledger(path)
  taken = {str(row.get("id", "")) for row in rows}
  number = _next_number(rows)
  added, rejected, ignored_all = [], [], set()
  for index, raw in enumerate(raws, 1):
    if not isinstance(raw, dict):
      rejected.append({"row": index, "reason": "not an object"})
      continue
    row, problems, ignored = clean_row(raw)
    ignored_all.update(ignored)
    if row["id"] and row["id"] in taken:
      problems.append('id "%s" is already used' % row["id"])
    if problems:
      rejected.append({"row": index, "reason": "; ".join(problems)})
      continue
    if not row["id"]:
      while "R%03d" % number in taken:
        number += 1
      row["id"] = "R%03d" % number
    taken.add(row["id"])
    rows.append(row)
    added.append(row["id"])
  if added:
    write_ledger(rows, path)
  return {"added": added, "rejected": rejected,
          "ignored_fields": sorted(ignored_all)}


def parse_rows_file(path):
  """Reads rows from a .csv (with a header), a .json list or JSON Lines."""
  text = common.read_text(path, 50)
  if common.ext_of(path) == ".csv":
    return [dict(r) for r in csv.DictReader(text.splitlines())]
  stripped = text.strip()
  if stripped.startswith("["):
    data = json.loads(stripped)
    return data if isinstance(data, list) else [data]
  rows = []
  for number, line in enumerate(text.splitlines(), 1):
    if not line.strip():
      continue
    try:
      rows.append(json.loads(line))
    except ValueError as exc:
      rows.append("line %d: %s" % (number, exc))
  return rows


def set_rows(path, ids, changes):
  """Applies changes (field -> value) to the rows with the given ids.

  Returns:
    (changed ids, ids that are not in the ledger).
  """
  rows, _ = read_ledger(path)
  by_id = {str(row.get("id", "")): row for row in rows}
  changed, unknown = [], []
  for rid in ids:
    row = by_id.get(rid)
    if row is None:
      unknown.append(rid)
      continue
    row.update(changes)
    changed.append(rid)
  if changed:
    write_ledger(rows, path)
  return changed, unknown


def _read_json(path):
  try:
    with open(path, "r", encoding="utf-8") as f:
      return json.load(f)
  except (OSError, ValueError):
    return None


def load_corpus(out):
  """Reads what inventory.py and extract.py left in out (either may be absent).

  Returns:
    {"root", "files": {path: {"path", "cache", "hint", "kind"}},
     "older": {path: newer path}, "found": bool}.
  """
  corpus = {"root": None, "files": {}, "older": {}, "found": False}

  def item(path):
    return corpus["files"].setdefault(path, {
        "path": path, "cache": None, "hint": None,
        "kind": common.kind_of(path)})

  inventory = _read_json(os.path.join(out, "inventory.json"))
  if isinstance(inventory, dict):
    corpus["found"] = True
    corpus["root"] = inventory.get("root")
    for entry in inventory.get("files", []):
      item(entry["path"])["hint"] = entry.get("status_hint")
    for group in inventory.get("superseded_candidates", []):
      for older in group.get("older", []):
        corpus["older"][older] = group.get("latest")
  manifest = _read_json(os.path.join(out, "text_manifest.json"))
  if isinstance(manifest, dict):
    corpus["found"] = True
    corpus["root"] = corpus["root"] or manifest.get("root")
    for entry in manifest.get("files", []):
      item(entry["path"])["cache"] = entry.get("cache")
  return corpus


def find_source(source, corpus):
  """Matches a row's source to one corpus file.

  Tries the exact relative path, then a path ending, then the file name with
  or without its extension.

  Returns:
    (entry, None), or (None, "missing"), or (None, [candidate paths]) when
    several files match.
  """
  want = source.strip().replace("\\", "/")
  while want.startswith("./"):
    want = want[2:]
  root = (corpus["root"] or "").replace("\\", "/").rstrip("/")
  if root and want.startswith(root + "/"):
    want = want[len(root) + 1:]
  files = corpus["files"]
  if want in files:
    return files[want], None
  low = want.lower().strip("/")
  hits = [p for p in files
          if p.lower() == low or p.lower().endswith("/" + low)]
  if not hits:
    base = low.rsplit("/", 1)[-1]
    stem = os.path.splitext(base)[0]
    for p in files:
      name = p.lower().rsplit("/", 1)[-1]
      if name == base or os.path.splitext(name)[0] in (base, stem):
        hits.append(p)
  if len(hits) == 1:
    return files[hits[0]], None
  return None, (sorted(hits) if hits else "missing")


def stale_reason(entry, corpus):
  """Says why a file looks like it is not the governing revision, or None."""
  newer = corpus["older"].get(entry["path"])
  if newer:
    return "looks superseded by %s" % newer
  if entry.get("hint") in STALE_HINTS:
    return "its path marks it as %s" % entry["hint"]
  return None


def doc_text(entry, corpus, out):
  """Returns the searchable text of a corpus file, or None."""
  candidates = []
  if entry.get("cache"):
    candidates.append(os.path.join(out, entry["cache"]))
  if corpus["root"] and common.ext_of(entry["path"]) in common.NATIVE_TEXT:
    candidates.append(os.path.join(corpus["root"], entry["path"]))
  for path in candidates:
    if os.path.isfile(path):
      return common.read_text(path, 20)
  return None


def clause_tokens(clause):
  """Splits "Section 4.2, Table 3 and 5.1" into ["4.2", "table 3", "5.1"]."""
  tokens = []
  for part in _CLAUSE_SPLIT.split(clause or ""):
    part = _CLAUSE_STRIP.sub("", part.strip()).strip(" .:()[]")
    if part:
      tokens.append(" ".join(part.lower().split()))
  return tokens


def _token_spans(token, text):
  pattern = (r"(?<![\w.])" + re.escape(token).replace(r"\ ", r"\s+")
             + r"(?![\w]|\.\d)")
  found = [m.start() for m in re.finditer(pattern, text, re.I)]
  note = re.match(r"note\s+(\d{1,2})$", token)
  if not found and note:
    # a drawing numbers its general notes "4. ..." without the word note
    found = [m.start() for m in re.finditer(
        r"(?m)^(?:[^\t\n]{1,60}\t)?\s*" + note.group(1) + r"[.)]\s+\S",
        text)]
  return found


def numbers(value):
  """Returns the numbers written in a value, without signs or separators."""
  found = []
  for m in _NUMBER.finditer(value or ""):
    n = m.group(0).replace(",", "").lstrip("-")
    found.append("0" + n if n.startswith(".") else n)  # .75 is 0.75
  return found


def _has_number(number, text):
  variants = {number}
  if "." in number:
    variants.add(number.rstrip("0").rstrip("."))
    variants.add(number + "0")
  else:
    variants.add(number + ".0")
  for variant in list(variants):
    if variant.startswith("0.") and len(variant) > 2:
      variants.add(variant[1:])  # documents often write .75 for 0.75
  for variant in variants:
    if variant and re.search(
        r"(?<![\d.])" + re.escape(variant) + r"(?![\d]|\.\d)", text):
      return True
  return False


def _head(line):
  """Returns the clause id a line starts, or None."""
  match = _HEAD_WORD.match(line)
  if match:
    word = match.group(1).lower().rstrip(".")
    ident = match.group(2).lower()
    if len(ident) == 1 and ident.isalpha() and (word not in ("appendix", "annex")
                            or not match.group(2).isupper()):
      return None  # "Note a ..." and the like are prose, not headings
    if word.startswith(_GENERIC):
      return ident
    return {"fig": "figure"}.get(word, word) + " " + ident
  match = _HEAD_ID.match(line)
  if not match:
    return None
  ident = match.group(1)
  if ident[0].isalpha() and not _LETTER_CLAUSE.match(ident):
    return None  # CO2, RP10, NVR100000, TM-22-500041: abbreviations and document numbers
  return ident.lower()


def scan_clauses(text, max_clauses=2000, numbered=True, max_loose=300,
                 mode=None):
  """Finds numbered clauses that contain requirement wording.

  mode "text" (the default) reads numbered headings. mode "sheet" (or
  numbered=False) reads an extracted spreadsheet: the cell reference that
  starts every line ("A15:") is dropped and only worded headings count
  ("Note 4", "Table 3"), since bare numbers in cells are values. mode
  "drawing" reads a drawing extract: the layer name before a tab is dropped,
  worded headings count, and a general note "4. ..." is "note 4".

  Returns:
    {"clauses": [[id, first requirement-like line], ...] in document order,
     "all": [[id, heading line], ...] every numbered clause, with or
       without requirement wording,
     "counts": {id: requirement lines in that clause},
     "loose": [[line number, line], ...] requirement lines that sit under no
       numbered clause (a brief without numbering, the task statement),
     "normative_lines": count of lines with requirement wording}.
  """
  clauses = collections.OrderedDict()
  every = collections.OrderedDict()
  counts = collections.Counter()
  loose = []
  mode = mode or ("text" if numbered else "sheet")
  current, count = None, 0
  for number, raw in enumerate(text.splitlines(), 1):
    line = raw.strip()
    if mode == "sheet":
      line = _CELL_PREFIX.sub("", line)
    elif mode == "drawing":
      line = _LAYER_PREFIX.sub("", raw).strip()
    if not line or _CONTENTS.search(line):
      continue
    if mode == "text":
      head = _head(line)
    else:
      note = _DRAWING_NOTE.match(line) if mode == "drawing" else None
      head = ("note " + note.group(1)) if note else (
          _head(line) if _HEAD_WORD.match(line) else None)
    if head:
      current = head
      if head not in every and len(every) < max_clauses:
        every[head] = common.clip(line, 160)
    if _NORMATIVE.search(line):
      count += 1
      if current:
        counts[current] += 1
        if current not in clauses and len(clauses) < max_clauses:
          clauses[current] = common.clip(line, 160)
      elif len(loose) < max_loose:
        loose.append([number, common.clip(line, 160)])
  return {"clauses": [[k, v] for k, v in clauses.items()],
          "all": [[k, v] for k, v in every.items()],
          "counts": dict(counts), "loose": loose,
          "normative_lines": count}


_STOP = frozenset((
    "the", "and", "for", "with", "shall", "must", "be", "is", "are", "of",
    "to", "in", "on", "at", "or", "a", "an", "by", "as", "not", "than", "each",
    "all", "any", "this", "that", "from", "into", "per", "its", "it", "no",
    "will", "should", "required", "minimum", "maximum", "least", "most"))
_WORD = re.compile(r"[a-z][a-z0-9]+")


def _content_words(text):
  return {w for w in _WORD.findall(text.lower()) if w not in _STOP}


def line_covered(line, rows):
  """Says whether some ledger row already records a requirement line.

  A row covers the line when a number of its value appears in the line, or
  when at least half of the line's content words are in the row's text.
  """
  words = _content_words(line)
  bare = _THOUSANDS.sub("", line)
  for row in rows:
    for n in numbers(row.get("value", "")):
      if n not in ("0", "1") and _has_number(n, bare):
        return True
    if words:
      shared = words & _content_words(
          "%s %s" % (row.get("text", ""), row.get("items", "")))
      if len(shared) * 2 >= len(words):
        return True
  return False


def _is_cited(clause, cited):
  for token in cited:
    if clause == token or clause.startswith(token + ".") or clause.startswith(
        token + "-"):
      return True
  return False


def clause_index(corpus, out):
  """Scans every current document once; the result is kept in out."""
  path = os.path.join(out, "clause_index.json")
  index = _read_json(path)
  if isinstance(index, dict):
    return index
  index = {}
  for rel, entry in sorted(corpus["files"].items()):
    if entry["kind"] not in SCAN_KINDS or stale_reason(entry, corpus):
      continue
    text = doc_text(entry, corpus, out)
    if text:
      index[rel] = scan_clauses(
          text, mode=SCAN_MODES.get(entry["kind"], "text"))
  # the task statement, when the harness left a copy of it
  instruction = os.path.join(out, INSTRUCTION_NAME)
  if os.path.isfile(instruction):
    index[INSTRUCTION] = scan_clauses(common.read_text(instruction))
  try:
    common.write_json(index, path)
  except OSError:
    pass
  return index


def check(rows, out, bad_lines=0, max_uncited=80, per_document=15):
  """Checks the ledger against the documents.

  Args:
    rows: Ledger rows.
    out: Folder holding inventory.json, text_manifest.json and text/.
    bad_lines: Ledger lines that were not JSON objects.
    max_uncited: Most uncited clauses to list.
    per_document: Most uncited clauses to list for one document.

  Returns:
    {"ok", "rows", "by_kind", "by_status", "open_hard": [ids], "errors",
     "warnings": [{"id", "code", "detail"}], "flagged": {code: [ids]},
     "corpus": bool, "uncited_documents": [{"path", "normative_lines"}],
     "unread_documents": [{"path", "clauses", "normative_lines"}] every
       current document (drawings and schedules too) that no row cites and
       that was not skipped as a whole,
     "uncited_clauses": [{"source", "clause", "snippet"}],
     "uncited_clause_total": int}. ok is False only when there are errors.
  """
  corpus = load_corpus(out)
  errors, warnings = [], []
  flagged = collections.defaultdict(list)
  texts = {}

  def text_of(entry):
    if entry["path"] not in texts:
      raw = doc_text(entry, corpus, out)
      texts[entry["path"]] = _THOUSANDS.sub("", raw) if raw else None
    return texts[entry["path"]]

  def warn(rid, code, detail):
    warnings.append({"id": rid, "code": code, "detail": detail})
    flagged[code].append(rid)

  if bad_lines:
    errors.append({"id": "-", "code": "bad_lines",
                   "detail": "%d ledger line(s) are not JSON objects"
                             % bad_lines})
  seen = set()
  cited = collections.defaultdict(set)
  rows_of = collections.defaultdict(list)
  open_hard = []
  for row in rows:
    rid = str(row.get("id") or "?")
    kind, status = row.get("kind", ""), row.get("status", "")
    if rid in seen:
      errors.append({"id": rid, "code": "duplicate_id",
                     "detail": "this id is used by more than one row"})
    seen.add(rid)
    if kind not in KINDS:
      errors.append({"id": rid, "code": "bad_kind",
                     "detail": 'kind "%s" is not one of %s'
                               % (kind, ", ".join(KINDS))})
    if status not in STATUSES:
      errors.append({"id": rid, "code": "bad_status",
                     "detail": 'status "%s" is not one of %s'
                               % (status, ", ".join(STATUSES))})
    if not row.get("text"):
      errors.append({"id": rid, "code": "no_text",
                     "detail": "the row has no requirement text"})
    if kind == "hard" and status in ("open", "not_met"):
      open_hard.append(rid)
    if status == "met" and not row.get("evidence"):
      warn(rid, "met_without_evidence", "marked met with no evidence")
    source = row.get("source", "")
    if not source:
      if kind in ("hard", "soft"):
        warn(rid, "no_source", "no source document is given")
      continue
    if source.strip().lower() == INSTRUCTION:
      cited[INSTRUCTION].update(clause_tokens(row.get("clause", "")))
      rows_of[INSTRUCTION].append(row)
      continue
    if not corpus["found"] or source.lower().startswith(APP_PREFIXES):
      continue  # the task's apps are not files
    entry, problem = find_source(source, corpus)
    if entry is None:
      if problem == "missing":
        warn(rid, "source_missing",
             '"%s" does not match any file in the inventory' % source)
      else:
        warn(rid, "source_ambiguous", '"%s" matches %d files (%s); write the '
             "full path" % (source, len(problem), ", ".join(problem[:4])))
      continue
    reason = stale_reason(entry, corpus)
    if reason:
      # a newer revision or a "superseded" mark is firm; a path that only
      # says draft or archive (Induced_Draft_Fan, 90_archive) may be current
      firm = corpus["older"].get(entry["path"]) or entry.get("hint") == "superseded"
      warn(rid, "source_superseded" if firm else "source_maybe_stale",
           "%s %s" % (entry["path"], reason))
    tokens = clause_tokens(row.get("clause", ""))
    cited[entry["path"]].update(tokens)
    rows_of[entry["path"]].append(row)
    tokens = [t for t in tokens if not _LINE_REF.match(t)]
    text = text_of(entry)
    if text is None:
      continue
    spans = []
    for token in tokens:
      found = _token_spans(token, text)
      if not found:
        warn(rid, "clause_not_found", '"%s" does not appear in %s'
             % (token, entry["path"]))
      spans.extend(found[:20])
    wanted = numbers(row.get("value", ""))
    if wanted and spans:
      windows = [text[max(0, s - 200):s + 1500] for s in spans]
      missing = [n for n in wanted
                 if not any(_has_number(n, w) for w in windows)]
      if missing:
        warn(rid, "value_not_near_clause",
             "%s not found near the cited clause in %s"
             % (", ".join(missing), entry["path"]))

  uncited_documents, uncited_clauses, total = [], [], 0
  unread_documents = []
  loose_lines, loose_total, thin, todo = [], 0, [], {}
  reviewed = read_reviewed(out)
  index = {}
  if corpus["found"] or os.path.isfile(os.path.join(out, INSTRUCTION_NAME)):
    index = clause_index(corpus, out)
  # the task statement first, then cited documents, then short ones, so that
  # a long reference standard does not push the project's own documents off
  # the list
  order = sorted(index, key=lambda p: (
      p != INSTRUCTION, p not in cited, len(index[p]["clauses"]), p))
  for rel in order:
    scan = index[rel]
    skipped = reviewed.get(rel, {})
    if WHOLE_DOCUMENT in skipped:
      continue  # read and set aside as a whole
    own = cited.get(rel, set())
    if rel not in cited and rel != INSTRUCTION:
      unread_documents.append({"path": rel,
                               "clauses": len(scan.get("all") or ()),
                               "normative_lines": scan["normative_lines"]})
    if rel not in cited and rel != INSTRUCTION and scan["normative_lines"]:
      uncited_documents.append(
          {"path": rel, "normative_lines": scan["normative_lines"]})
    listed, open_items = 0, 0
    # A project's own criteria and specifications state most requirements
    # plainly ("4.5 Wind is considered from eight azimuths"), without shall
    # or must. In a document the ledger already relies on, every numbered
    # clause is listed, unless the document is a long reference standard.
    everything = scan.get("all") or []
    if rel in cited and rel != INSTRUCTION and len(everything) <= FULL_CLAUSES:
      items = everything
    else:
      items = scan["clauses"]
    for clause, snippet in items:
      if _is_cited(clause, own):
        rows_here = sum(1 for r in rows_of.get(rel, ())
                        if _is_cited(clause, clause_tokens(r.get("clause", "")))
                        or any(_is_cited(t, [clause]) for t in
                               clause_tokens(r.get("clause", ""))))
        lines_here = scan.get("counts", {}).get(clause, 0)
        if lines_here >= THIN_LINES and rows_here <= 1:
          thin.append({"source": rel, "clause": clause,
                       "requirement_lines": lines_here, "rows": rows_here})
        continue
      if clause in skipped:
        continue
      total += 1
      open_items += 1
      cap = per_document * 3 if rel in cited else per_document
      if listed < cap and len(uncited_clauses) < max_uncited:
        uncited_clauses.append(
            {"source": rel, "clause": clause, "snippet": snippet})
        listed += 1
    # Requirement lines under no numbered clause are matched to the rows
    # citing that source (or the task statement) by number or by wording.
    # Only documents the ledger relies on are gone through line by line: in a
    # document nobody cites the lines are counted, not listed.
    if rel in cited or rel == INSTRUCTION:
      listed = 0
      for number, line in scan.get("loose", ()):
        item = "line %d" % number
        if item in skipped or line_covered(line, rows_of.get(rel, ())):
          continue
        loose_total += 1
        open_items += 1
        if listed < per_document and len(loose_lines) < max_uncited:
          loose_lines.append({"source": rel, "clause": item, "snippet": line})
          listed += 1
    if open_items:
      todo[rel] = {"open": open_items, "cited": rel in cited,
                   "instruction": rel == INSTRUCTION}
  return {
      "ok": not errors,
      "rows": len(rows),
      "by_kind": dict(collections.Counter(r.get("kind", "") for r in rows)),
      "by_status": dict(collections.Counter(r.get("status", "") for r in rows)),
      "open_hard": open_hard,
      "errors": errors,
      "warnings": warnings,
      "flagged": {code: ids for code, ids in sorted(flagged.items())},
      "corpus": corpus["found"],
      "uncited_documents": uncited_documents,
      "unread_documents": unread_documents,
      "uncited_clauses": uncited_clauses,
      "uncited_clause_total": total,
      "loose_lines": loose_lines,
      "loose_line_total": loose_total,
      "thin_clauses": thin[:max_uncited],
      "todo": todo,
      "reviewed": sum(len(v) for v in reviewed.values()),
  }


def format_check(result, max_lines=40):
  """Renders a check result for a terminal."""
  kinds = ", ".join("%s %d" % (k, result["by_kind"].get(k, 0)) for k in KINDS)
  lines = ["LEDGER: %d rows (%s); hard rows still open: %d" % (
      result["rows"], kinds, len(result["open_hard"]))]
  if not result["corpus"]:
    lines.append("No inventory or text cache in the output folder: sources "
                 "were not checked against the documents.")
  for title, key in (("Errors", "errors"), ("Warnings", "warnings")):
    items = result[key]
    if items:
      lines.append("%s (%d):" % (title, len(items)))
      for item in items[:max_lines]:
        lines.append("  - %s %s: %s" % (item["id"], item["code"],
                                        item["detail"]))
      if len(items) > max_lines:
        lines.append("  ... and %d more" % (len(items) - max_lines))
  documents = result.get("unread_documents") or []
  if documents:
    lines.append(
        "Current documents that no row cites (%d; drawings, schedules and"
        " catalogues set requirements in their notes and tables too):"
        % len(documents))
    for doc in documents[:max_lines]:
      lines.append("  - %s (%d numbered items, %d requirement lines)" % (
          doc["path"], doc["clauses"], doc["normative_lines"]))
    lines.append(
        "  Read each one: add rows for what it requires, or record that it"
        " sets nothing for this task: reqs.py skip --source PATH --why"
        ' "..." document')
  for key, total_key, title in (
      ("uncited_clauses", "uncited_clause_total",
       "Numbered clauses that no row cites (every clause of a document you"
       " already cite; elsewhere those with requirement wording)"),
      ("loose_lines", "loose_line_total",
       "Requirement lines (under no numbered clause) in the task statement and"
       " the documents you cite that no row records")):
    items = result.get(key) or []
    if not items:
      continue
    lines.append("%s (%d shown of %d):" % (title, len(items),
                                            result.get(total_key, len(items))))
    last = None
    for item in items:
      if item["source"] != last:
        last = item["source"]
        lines.append("  %s" % last)
      lines.append("    %s  %s" % (item["clause"], item["snippet"]))
  thin = result.get("thin_clauses") or []
  if thin:
    lines.append("Cited clauses with several requirement lines but one row"
                 " (check they hold no further requirement):")
    for item in thin[:max_lines]:
      lines.append("  %s %s: %d requirement lines, %d row" % (
          item["source"], item["clause"], item["requirement_lines"],
          item["rows"]))
  if result.get("uncited_clauses") or result.get("loose_lines"):
    lines.append(
        "For each item above: add a row if it applies to this task. If it"
        " does not, record that you read it: reqs.py skip --source SOURCE"
        ' --why "..." ITEM [ITEM ...] (ITEM as listed, e.g. 4.2 or "line 17").')
  lines.append("RESULT: %s" % (
      "ledger format is valid" if result["ok"] else "fix the errors above"))
  return "\n".join(lines) + "\n"


def format_list(rows):
  lines = []
  for row in rows:
    where = row.get("source", "")
    if row.get("clause"):
      where += " " + row["clause"]
    lines.append("%s  %-11s %-7s %s | %s" % (
        row.get("id", "?"), row.get("kind", ""), row.get("status", ""),
        common.clip(where or row.get("path", ""), 50),
        common.clip(row.get("text", ""), 110)))
  lines.append("%d row(s)" % len(rows))
  return "\n".join(lines) + "\n"


def parse_columns(spec):
  """Parses "document=source,clause" into [("document", "source"), ...]."""
  columns = []
  for part in (spec or "").split(","):
    part = part.strip()
    if not part:
      continue
    header, _, field = part.partition("=")
    field = (field or header).strip().lower()
    field = ALIASES.get(field, field)
    if field not in FIELDS:
      raise ValueError('"%s" is not a ledger field (%s)'
                       % (field, ", ".join(FIELDS)))
    columns.append((header.strip(), field))
  return columns or [(name, name) for name in FIELDS]


def export_csv(rows, path, columns):
  """Writes the rows as CSV with the given (header, field) columns."""
  parent = os.path.dirname(os.path.abspath(path))
  os.makedirs(parent, exist_ok=True)
  with open(path, "w", encoding="utf-8", newline="") as f:
    writer = csv.writer(f, lineterminator="\n")
    writer.writerow([header for header, _ in columns])
    for row in rows:
      writer.writerow([row.get(field, "") for _, field in columns])
  return len(rows)


def main(argv=None):
  parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
  parser.add_argument("--out", default=DEFAULT_OUT)
  sub = parser.add_subparsers(dest="command")
  p = sub.add_parser("load")
  p.add_argument("file")
  p = sub.add_parser("add")
  for name in FIELDS:
    p.add_argument("--" + name, default="")
  p = sub.add_parser("set")
  p.add_argument("ids", nargs="+")
  for name in ("status", "evidence", "note", "kind"):
    p.add_argument("--" + name)
  p = sub.add_parser("list")
  p.add_argument("--open", action="store_true")
  p.add_argument("--kind")
  p = sub.add_parser("check")
  p.add_argument("--json", action="store_true")
  p = sub.add_parser("skip")
  p.add_argument("--source", required=True)
  p.add_argument("--why", required=True)
  p.add_argument("items", nargs="+")
  p = sub.add_parser("export")
  p.add_argument("--csv", required=True)
  p.add_argument("--columns", default="")
  p.add_argument("--kinds", default="")
  p.add_argument("--verified", action="store_true")
  args = parser.parse_args(argv)
  common.safe_output()
  if not args.command:
    parser.print_help()
    return 2
  path = ledger_path(args.out)
  write = sys.stdout.write

  if args.command in ("load", "add"):
    if args.command == "load":
      try:
        raws = parse_rows_file(args.file)
      except (OSError, ValueError) as exc:
        write("could not read %s: %s\n" % (args.file, exc))
        return 1
    else:
      raws = [{name: getattr(args, name) for name in FIELDS}]
    result = add_rows(path, raws)
    write("added %d row(s)%s to %s\n" % (
        len(result["added"]),
        " (%s..%s)" % (result["added"][0], result["added"][-1])
        if result["added"] else "", path))
    for item in result["rejected"][:30]:
      write("  rejected row %d: %s\n" % (item["row"], item["reason"]))
    if result["ignored_fields"]:
      write("  ignored fields: %s (ledger fields: %s)\n" % (
          ", ".join(result["ignored_fields"]), ", ".join(FIELDS)))
    return 1 if result["rejected"] else 0

  if args.command == "set":
    changes = {name: getattr(args, name)
               for name in ("status", "evidence", "note", "kind")
               if getattr(args, name) is not None}
    if changes.get("status") not in (None,) + STATUSES:
      write("status must be one of %s\n" % ", ".join(STATUSES))
      return 1
    if changes.get("kind") not in (None,) + KINDS:
      write("kind must be one of %s\n" % ", ".join(KINDS))
      return 1
    changed, unknown = set_rows(path, args.ids, changes)
    write("updated %d row(s)\n" % len(changed))
    if unknown:
      write("  not in the ledger: %s\n" % ", ".join(unknown))
    return 1 if unknown else 0

  if args.command == "skip":
    if not args.why.strip():
      write("--why must say why the items do not apply\n")
      return 1
    done, name = skip_items(args.out, args.source, args.items, args.why.strip())
    if name is None:
      write('"%s" does not match one document in the inventory; use the path'
            ' as reqs.py check lists it, or "instruction"\n' % args.source)
      return 1
    write("recorded %d item(s) of %s as not applicable\n" % (len(done), name))
    return 0

  rows, bad = read_ledger(path)
  if args.command == "list":
    if args.open:
      rows = [r for r in rows if r.get("status") in ("open", "not_met")]
    if args.kind:
      rows = [r for r in rows if r.get("kind") == args.kind]
    write(format_list(rows))
    return 0

  result = check(rows, args.out, bad)
  if args.command == "check":
    if args.json:
      write(json.dumps(result, indent=1, sort_keys=True) + "\n")
    else:
      write(format_check(result))
    return 0 if result["ok"] else 1

  # export
  try:
    columns = parse_columns(args.columns)
  except ValueError as exc:
    write("%s\n" % exc)
    return 1
  kinds = [k.strip() for k in args.kinds.split(",") if k.strip()]
  if kinds:
    rows = [r for r in rows if r.get("kind") in kinds]
  dropped = 0
  if args.verified:
    doubtful = set()
    for code in DOUBTFUL:
      doubtful.update(result["flagged"].get(code, ()))
    kept = [r for r in rows if str(r.get("id")) not in doubtful]
    dropped, rows = len(rows) - len(kept), kept
  count = export_csv(rows, args.csv, columns)
  write("wrote %d row(s) to %s%s\n" % (
      count, args.csv,
      "; left out %d row(s) that check flags as doubtful" % dropped
      if dropped else ""))
  return 0


if __name__ == "__main__":
  sys.exit(main())
