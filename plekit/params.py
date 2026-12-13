"""Traces the parameters the calculation uses into the delivered register.

  python3 params.py check --params OUT/params.json --register PATH

`params.json` is the one file the calculation scripts read their inputs from:
a list of objects (or `{"params": [...]}`) with the fields `name`, `value`,
`units`, `source` and `clause`. The register is the requirements, constraints
or assumptions table the task asks for: a .csv, .tsv, .xlsx or .xlsm file, a
.zip that holds one, or one member of a zip written as `package.zip!file`.

A parameter is traced when one register row both holds its value (a number
within 0.1%, also when it stands inside a text cell; a value that is not a
number must appear as text) and mentions its source or its clause. Rows whose
value cell holds more than one number are listed as well, because a register
row is meant to state one requirement with one value.

Only the two files are compared. Nothing is matched against the text of the
source documents: whether the row quotes its document correctly is for the
engineer (and the reviewer) to check by reading it.

Exit code 0 when every parameter is traced, 1 otherwise.
"""

import argparse
import csv
import io
import json
import os
import re
import shutil
import sys
import tempfile
import zipfile

try:
  from . import _common as common
  from . import extract
except ImportError:  # run as a plain script
  sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
  import _common as common
  import extract

REL_TOL = 1e-3
TABLE_EXTS = (".csv", ".tsv", ".xlsx", ".xlsm")
MAX_ROWS = 20000
MAX_LISTED = 40
# A source name shorter than this is too weak to stand for the document.
MIN_SOURCE_CHARS = 4
# Header words that mark the column holding a row's value, best first.
_VALUE_HEADERS = ("value", "limit", "magnitude", "threshold")
# A number that is not part of an identifier (M12, R007) or a dotted clause
# number (4.3.2). A hyphen straight after a letter or digit is not a sign.
_NUMBER = re.compile(
    r"(?<![A-Za-z0-9_.])(?:(?<![A-Za-z0-9_.)\]])[-+\u2212])?"
    r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][-+]?\d+)?"
    r"(?!\d|\.\d)(\s*%)?")
_DOTTED = re.compile(r"\d+(?:\.\d+){2,}")


def load_params(path):
  """Reads params.json.

  Returns:
    (params, problems): the list of parameter dicts and the format problems
    found (entries that are not objects, entries without a name).

  Raises:
    ValueError: If the file is not a JSON list (or `{"params": [...]}`).
  """
  data = json.loads(common.read_text(path, 20))
  if isinstance(data, dict):
    data = data.get("params", data.get("parameters"))
  if not isinstance(data, list):
    raise ValueError(
        'expected a list of objects, or {"params": [...]}, with the fields'
        " name, value, units, source, clause")
  params, problems = [], []
  for index, item in enumerate(data, 1):
    if not isinstance(item, dict):
      problems.append("entry %d is not an object" % index)
      continue
    if not str(item.get("name") or "").strip():
      problems.append("entry %d has no name" % index)
      item = dict(item, name="entry %d" % index)
    params.append(item)
  return params, problems


def _xlsx_rows(path):
  """Yields (sheet name, row number, cells) for every row of a workbook."""
  shared = extract.xlsx_shared_strings(path)
  for name, root in extract.xlsx_sheets(path):
    rows = {}
    for ref, _, value, _ in extract.xlsx_cells(root, shared):
      match = re.match(r"([A-Z]+)(\d+)$", ref)
      if not match or value is None:
        continue
      col = 0
      for letter in match.group(1):
        col = col * 26 + ord(letter) - 64
      rows.setdefault(int(match.group(2)), {})[col - 1] = str(value)
    for number in sorted(rows):
      cells = rows[number]
      yield name, number, [cells.get(i, "") for i in range(max(cells) + 1)]


def _table_rows(path, label):
  """Returns the rows of one table file as dicts (label, row, cells).

  Each sheet of a workbook counts as a table of its own.
  """
  ext = common.ext_of(path)
  tables = {}
  if ext in (".csv", ".tsv"):
    text = common.read_text(path, 20)
    reader = csv.reader(io.StringIO(text, newline=""),
                        delimiter="\t" if ext == ".tsv" else ",")
    for number, cells in enumerate(reader, 1):
      tables.setdefault(label, []).append((number, cells))
  else:
    for sheet, number, cells in _xlsx_rows(path):
      tables.setdefault("%s [%s]" % (label, sheet), []).append((number, cells))
  rows = []
  for name, table in tables.items():
    value_col = _value_column(table)
    for number, cells in table:
      if not any(str(c).strip() for c in cells):
        continue
      rows.append({
          "label": name, "row": number,
          "cells": [str(c) for c in cells],
          "value_col": value_col[1] if value_col and number > value_col[0]
                       else None,
      })
      if len(rows) >= MAX_ROWS:
        return rows
  return rows


def _value_column(table):
  """Finds the header row and the column that holds each row's value.

  Returns:
    (header row number, column index), or None when no header among the
    first rows names such a column.
  """
  for number, cells in table[:10]:
    heads = [re.sub(r"[^a-z]+", " ", str(c).lower()).split() for c in cells]
    for word in _VALUE_HEADERS:
      for col, words in enumerate(heads):
        if word in words or word + "s" in words:
          return number, col
  return None


def read_register(path):
  """Reads the register rows from a table file or from a zip that holds one.

  Args:
    path: A .csv, .tsv, .xlsx or .xlsm file, a .zip (every table in it is
      read), or `archive.zip!member` for one member.

  Returns:
    A list of row dicts with `label`, `row`, `cells` and `value_col`.

  Raises:
    ValueError: If the path cannot be read as a register.
  """
  match = re.match(r"^(.*?\.zip)!(.+)$", path, re.I)
  archive, member = (match.group(1), match.group(2).strip("/")) if match else (
      path, None)
  if not os.path.isfile(archive):
    raise ValueError("no such file: %s" % archive)
  ext = common.ext_of(archive)
  if ext in TABLE_EXTS:
    return _table_rows(archive, os.path.basename(archive))
  if ext != ".zip":
    raise ValueError(
        "%s is not a csv, tsv, xlsx or zip file; export the register as a"
        " table to check it" % archive)
  rows = []
  tmp = tempfile.mkdtemp(prefix="plekit-params-")
  try:
    with zipfile.ZipFile(archive) as z:
      for index, info in enumerate(z.infolist()):
        name = info.filename
        if info.is_dir() or common.ext_of(name) not in TABLE_EXTS:
          continue
        if member and name.strip("/").lower() != member.lower() and (
            os.path.basename(name).lower() != member.lower()):
          continue
        target = os.path.join(
            tmp, "%03d%s" % (index, common.ext_of(name)))
        with z.open(info) as src, open(target, "wb") as dst:
          shutil.copyfileobj(src, dst)
        rows += _table_rows(
            target, "%s!%s" % (os.path.basename(archive), name))
  except zipfile.BadZipFile as exc:
    raise ValueError("%s is not a readable zip (%s)" % (archive, exc)) from exc
  finally:
    shutil.rmtree(tmp, ignore_errors=True)
  if not rows:
    raise ValueError("no csv or xlsx table%s in %s" % (
        " named " + member if member else "", archive))
  return rows


def numbers_in(text):
  """Returns the numbers written in a text; `5%` gives both 5 and 0.05."""
  found = []
  text = _DOTTED.sub(" ", str(text))
  for match in _NUMBER.finditer(text):
    raw = match.group(0)
    percent = bool(match.group(1))
    if percent:
      raw = raw[:match.start(1) - match.start(0)]
    try:
      number = float(raw.replace(",", "").replace("\u2212", "-"))
    except ValueError:
      continue
    found.append(number)
    if percent:
      found.append(number / 100.0)
  return found


def count_numbers(text):
  """Counts the numbers written in a cell (a percentage counts once)."""
  text = _DOTTED.sub(" ", str(text))
  return sum(1 for _ in _NUMBER.finditer(text))


def as_number(value):
  """Returns a parameter value as a float, or None when it is not one number."""
  if isinstance(value, bool) or value is None:
    return None
  if isinstance(value, (int, float)):
    return float(value)
  text = str(value).strip()
  try:
    return float(text.replace(",", ""))
  except ValueError:
    pass
  shown = numbers_in(text)  # "25 mm" is one number, "1.2D + 1.6L" is a rule
  return shown[0] if len(shown) == 1 and "%" not in text else None


def _close(a, b, rel_tol=REL_TOL):
  return abs(a - b) <= rel_tol * max(abs(a), abs(b)) or abs(a - b) < 1e-12


def _squash(text):
  return " ".join(str(text).lower().split())


def num_match(value, row, rel_tol=REL_TOL):
  """Says whether a register row holds the parameter's value.

  A number matches any number written in any cell within `rel_tol`. A value
  that is not a number (a rule, a combination, a choice) must appear in the
  row as text, ignoring case and spacing. A parameter without a value has
  nothing to compare, so only its source decides.
  """
  if value is None or (isinstance(value, str) and not value.strip()):
    return True
  number = as_number(value)
  if number is None:
    if isinstance(value, bool):
      return True
    if isinstance(value, (list, tuple)):
      return all(num_match(item, row, rel_tol) for item in value)
    if isinstance(value, dict):
      return all(num_match(item, row, rel_tol) for item in value.values())
    return _squash(value) in _squash(" | ".join(row["cells"]))
  return any(_close(number, shown, rel_tol)
             for cell in row["cells"] for shown in numbers_in(cell))


def _mentions(needle, haystack):
  """Case-insensitive substring; a digit edge must not continue a number."""
  needle = _squash(needle)
  if not needle:
    return False
  pattern = re.escape(needle)
  if needle[0].isdigit():
    pattern = r"(?<!\d)(?<!\d\.)" + pattern
  if needle[-1].isdigit():
    pattern += r"(?!\d)"
  return re.search(pattern, haystack) is not None


def source_match(param, row):
  """Says whether a register row mentions the parameter's source or clause.

  The source also matches by its file name, with or without the extension,
  since a register usually cites a document by name rather than by path.
  """
  text = _squash(" | ".join(row["cells"]))
  source = str(param.get("source") or "").strip()
  clause = str(param.get("clause") or "").strip()
  names = [source]
  base = re.split(r"[\\/]", source)[-1]
  if base != source:
    names.append(base)
  stem = os.path.splitext(base)[0]
  if stem != base and len(stem) >= MIN_SOURCE_CHARS:
    names.append(stem)
  return any(_mentions(name, text) for name in names) or _mentions(clause, text)


def check(params, register_rows, rel_tol=REL_TOL):
  """Compares the parameters with the register rows.

  Args:
    params: Parameter dicts (name, value, units, source, clause).
    register_rows: Rows from `read_register`.
    rel_tol: Relative tolerance of a numeric match.

  Returns:
    A dict: `missing` (one dict per parameter with no row holding its value
    and its source or clause: name, value, units, source, clause, why),
    `multi_value_rows` (rows whose value cell holds several numbers: label,
    row, cell), `value_column` (whether any table has one), and the counts
    `params` and `rows`.
  """
  missing = []
  for param in params:
    source = str(param.get("source") or "").strip()
    clause = str(param.get("clause") or "").strip()
    if not source and not clause:
      why = "params.json gives neither a source nor a clause for it"
    else:
      cited = [row for row in register_rows if source_match(param, row)]
      if any(num_match(param.get("value"), row, rel_tol) for row in cited):
        continue
      why = ("rows cite its source or clause, but none holds this value"
             if cited else "no row mentions its source or clause")
    missing.append({
        "name": str(param.get("name")), "value": param.get("value"),
        "units": param.get("units") or "", "source": source,
        "clause": clause, "why": why,
    })
  multi = []
  for row in register_rows:
    col = row.get("value_col")
    if col is None or col >= len(row["cells"]):
      continue
    if count_numbers(row["cells"][col]) > 1:
      multi.append({"label": row["label"], "row": row["row"],
                    "cell": row["cells"][col]})
  return {
      "missing": missing,
      "multi_value_rows": multi,
      "value_column": any(r.get("value_col") is not None
                          for r in register_rows),
      "params": len(params),
      "rows": len(register_rows),
  }


def format_check(result, problems=(), max_lines=MAX_LISTED):
  """Renders the result of `check` as a short report."""
  missing, multi = result["missing"], result["multi_value_rows"]
  lines = [
      "params check: %d parameter(s), %d register row(s); %d not traced,"
      " %d row(s) with several values" % (
          result["params"], result["rows"], len(missing), len(multi))
  ]
  for problem in problems:
    lines.append("params.json: %s" % problem)
  if missing:
    lines.append("")
    lines.append(
        "MISSING from the register (add one row per item, with its value and"
        " the document and clause it was read from; or correct params.json"
        " if the register is right):")
    for item in missing[:max_lines]:
      lines.append("- %s = %s %s [%s%s]: %s" % (
          item["name"], common.clip(item["value"], 60), item["units"],
          common.clip(item["source"], 60) or "no source",
          (", " + common.clip(item["clause"], 40)) if item["clause"] else "",
          item["why"]))
    if len(missing) > max_lines:
      lines.append("- ... and %d more" % (len(missing) - max_lines))
  if multi:
    lines.append("")
    lines.append(
        "Rows whose value cell holds more than one number (split them: one"
        " requirement and one value per row):")
    for item in multi[:max_lines]:
      lines.append("- %s row %d: %s" % (
          item["label"], item["row"], common.clip(item["cell"], 80)))
    if len(multi) > max_lines:
      lines.append("- ... and %d more" % (len(multi) - max_lines))
  elif not result["value_column"] and result["rows"]:
    lines.append(
        "(no column headed value or limit was found, so rows with several"
        " values were not looked for)")
  if not missing and not problems:
    lines.append("")
    lines.append("OK: every parameter has a register row.")
  return "\n".join(lines)


def main(argv=None):
  common.safe_output()
  parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
  sub = parser.add_subparsers(dest="command", required=True)
  p_check = sub.add_parser(
      "check", help="list the parameters the register does not record")
  p_check.add_argument("--params", default="/tmp/plekit-out/params.json")
  p_check.add_argument("--register", required=True,
                       help="csv/tsv/xlsx file, a zip, or archive.zip!member")
  p_check.add_argument("--json", action="store_true")
  args = parser.parse_args(argv)
  try:
    params, problems = load_params(args.params)
  except (OSError, ValueError) as exc:
    print("params check: cannot read %s (%s)" % (args.params, exc))
    return 1
  try:
    rows = read_register(args.register)
  except Exception as exc:  # pylint: disable=broad-except
    print("params check: cannot read the register (%s)" % exc)
    return 1
  if not params:
    print("params check: %s lists no parameters; write every constant, limit"
          " and rule the calculation uses into it first" % args.params)
    return 1
  result = check(params, rows)
  if args.json:
    print(json.dumps(dict(result, problems=problems), indent=1,
                     sort_keys=True))
  else:
    print(format_check(result, problems))
  return 1 if result["missing"] or problems else 0


if __name__ == "__main__":
  sys.exit(main())
