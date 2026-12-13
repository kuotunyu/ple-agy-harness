"""One results file for every reported number, checked against the deliverables.

  python3 results.py check [--out OUT] [--deliverable PATH ...] [--json]

The agent computes its results by script and writes them to
OUT/results.json (OUT defaults to /tmp/plekit-out):

  {"values": [{"name": "base shear", "aliases": ["V_base"],
               "value": 812.4, "units": "kN", "case": "wind N"}, ...],
   "cases":  ["wind N", "wind E", "seismic"],
   "checks": [{"case": "wind N", "check": "chord tension", "demand": 410,
               "capacity": 520, "limit": "max", "pass": true}, ...]}

`values` may also be a plain {"name": number} mapping. `check` then

  - finds every place a deliverable writes a value's name (or an alias) with
    a number after it on the same line, and reports the places where none of
    those numbers is a value declared under that name (unit factors of 1000
    and percent are allowed): the same quantity written differently in two
    deliverables, or not as computed;
  - reports every check that fails (`pass` false, or demand over capacity for
    a "max" limit, under it for a "min" limit), every declared case with no
    check, and every case that lacks a check made for another case (a limit
    that does not apply to a case is recorded with "applies": false).

It compares numbers; it does not judge the engineering.
"""

import argparse
import collections
import csv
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

DEFAULT_OUT = "/tmp/plekit-out"
RESULTS_NAME = "results.json"
# Relative tolerance when a written number is compared to a declared value;
# a number shown with few decimals also passes when it is the rounded value.
REL_TOL = 0.005
SCALES = (1.0, 1000.0, 0.001)
# Characters after a name in which its number is looked for.
WINDOW = 80
MAX_LISTED = 25
# Ratio of demand to capacity above which a passing check gets a warning.
TIGHT_RATIO = 0.99

_NUM = re.compile(
    r"(?<![A-Za-z0-9_.])[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][-+]?\d+)?"
    r"|(?<![A-Za-z0-9_.])[-+]?\.\d+")
# Numbers that follow these words are references, not values.
_REF_BEFORE = re.compile(
    r"(?:table|section|sect|sec|clause|cl|figure|fig|eq|eqn|equation|case|"
    r"level|page|sheet|step|note|item|appendix|annex|no|row|line|rev|"
    r"revision|version|v|r|#|\xa7)\.?\s*$", re.I)
_CELL_REF = re.compile(r"\b[A-Z]{1,3}\d+:\s")
_FORMULA = re.compile(r"=[^|]*?->\s*")
_SENTENCE = re.compile(r"[.;](?:\s|$)")


def results_path(out):
  return os.path.join(out, RESULTS_NAME)


def _number(value):
  if isinstance(value, bool):
    return None
  if isinstance(value, (int, float)):
    return float(value)
  match = _NUM.search(str(value or ""))
  if not match:
    return None
  try:
    return float(match.group(0).replace(",", ""))
  except ValueError:
    return None


def load(out):
  """Reads OUT/results.json.

  Returns:
    (data, problem): data is {"values": [...], "cases": [...], "checks": [...]}
    or None; problem says why the file could not be used, or None.
  """
  path = results_path(out)
  if not os.path.isfile(path):
    return None, "missing"
  try:
    raw = json.loads(common.read_text(path, 20))
  except ValueError as exc:
    return None, "not valid JSON (%s)" % common.clip(exc, 120)
  if not isinstance(raw, dict):
    return None, "not a JSON object"
  values = raw.get("values") or []
  if isinstance(values, dict):
    values = [dict(v, name=k) if isinstance(v, dict) else {"name": k, "value": v}
              for k, v in values.items()]
  clean = []
  for item in values if isinstance(values, list) else []:
    if not isinstance(item, dict) or not item.get("name"):
      continue
    number = _number(item.get("value"))
    if number is None:
      continue
    aliases = item.get("aliases") or []
    if isinstance(aliases, str):
      aliases = [aliases]
    clean.append({"name": str(item["name"]).strip(), "value": number,
                  "aliases": [str(a).strip() for a in aliases if str(a).strip()],
                  "case": str(item.get("case") or "")})
  cases = [str(c).strip() for c in (raw.get("cases") or []) if str(c).strip()]
  checks = [c for c in (raw.get("checks") or []) if isinstance(c, dict)]
  return {"values": clean, "cases": cases, "checks": checks}, None


def _name_pattern(name):
  words = [re.escape(w) for w in re.split(r"[\s_\-]+", name.strip()) if w]
  if not words:
    return None
  return re.compile(r"(?<![A-Za-z0-9])" + r"[\s_\-]+".join(words)
                    + r"(?![A-Za-z0-9])", re.I)


def _flatten_json(node, prefix=""):
  if isinstance(node, dict):
    for key, value in node.items():
      for line in _flatten_json(value, "%s%s " % (prefix, key)):
        yield line
  elif isinstance(node, list):
    for value in node:
      for line in _flatten_json(value, prefix):
        yield line
  else:
    yield "%s: %s" % (prefix.strip(), node)


def _table_lines(text, delimiter):
  """Writes each cell of a table as "first cell, header: value"."""
  rows = list(csv.reader(text.splitlines(), delimiter=delimiter))
  if len(rows) < 2:
    return [", ".join(r) for r in rows]
  header = rows[0]
  lines = []
  for row in rows[1:]:
    label = row[0] if row else ""
    for col, cell in enumerate(row[1:], 1):
      title = header[col] if col < len(header) else ""
      lines.append("%s, %s: %s" % (label, title, cell))
  return lines


# Members of a zip deliverable read at most; larger members are skipped.
MAX_MEMBERS = 50
MAX_MEMBER_BYTES = 50 * 1024 * 1024


def readable_files(paths):
  """Yields (label, lines) for each deliverable; a zip yields its members.

  A deliverable that is a .zip archive is opened and every member is read
  like a file of its own, labelled "archive.zip!member". Unreadable files
  yield (label, None).
  """
  for path in paths:
    if not os.path.isfile(path):
      continue
    if common.ext_of(path) != ".zip":
      try:
        yield path, deliverable_lines(path)
      except Exception:  # pylint: disable=broad-except
        yield path, None
      continue
    tmp = tempfile.mkdtemp(prefix="plekit-zip-")
    try:
      with zipfile.ZipFile(path) as archive:
        members = [m for m in archive.infolist() if not m.is_dir()]
        for member in members[:MAX_MEMBERS]:
          label = "%s!%s" % (path, member.filename)
          name = os.path.basename(member.filename)
          if (member.file_size > MAX_MEMBER_BYTES or not name
              or name.startswith(".")):
            continue
          target = os.path.join(tmp, "%03d_%s" % (len(os.listdir(tmp)), name))
          with archive.open(member) as src, open(target, "wb") as dst:
            shutil.copyfileobj(src, dst)
          try:
            yield label, deliverable_lines(target)
          except Exception:  # pylint: disable=broad-except
            yield label, None
    except (OSError, zipfile.BadZipFile):
      yield path, None
    finally:
      shutil.rmtree(tmp, ignore_errors=True)


def deliverable_lines(path):
  """Returns the text lines of a deliverable in which values are looked for."""
  ext = common.ext_of(path)
  if ext == ".json":
    try:
      return list(_flatten_json(json.loads(common.read_text(path, 20))))
    except ValueError:
      return common.read_text(path, 20).splitlines()
  if ext in (".csv", ".tsv"):
    return _table_lines(common.read_text(path, 20),
                        "\t" if ext == ".tsv" else ",")
  if ext in common.NATIVE_TEXT:
    return common.read_text(path, 20).splitlines()
  result = extract.extract_file(path)
  text = result.get("text") or ""
  if ext in (".xlsx", ".xlsm"):
    text = _FORMULA.sub("", _CELL_REF.sub("", text))
  return text.splitlines()


def _not_a_value(window, match, full=None):
  """True for a number that is part of a formula, a date or a document number.

  An exponent or a factor ("V^2", "x * 3", "/ 2"), a term of a formula that
  goes on after it ("0.00256 Kz Kzt Kd V^2 = 21.3": 0.00256 is a term, 21.3
  the result), and digits joined by "/" or "-" to more digits ("2026/02",
  "2026-02-15") are not results.
  """
  head = window[:match.start()]
  after = window[match.end():]
  if head.rstrip().endswith(("^", "*", "\xd7", "\xb7", "/")):
    return True
  if re.match(r"[/\-]\d", after) or re.search(r"\d[/\-]$", head):
    return True
  # the name is one factor of a formula ("Ke V^2 = 21.3"): the result is not its
  if "=" in head and re.search(r"[*\xd7\xb7^/]", head.split("=", 1)[0]):
    return True
  # the rest of this expression, up to the next "=", read past the window's
  # cut at the next declared name (FULL is the uncut text the window starts)
  rest = (full if full is not None else window)[match.end():].split("=", 1)[0]
  return bool(re.search(r"[*\xd7\xb7^]", rest) and re.search(r"[A-Za-z]", rest))


def _numbers_after(line, start, stop_names):
  """Numbers in the window after a name, cut at the next declared name."""
  window = line[start:start + WINDOW]
  cut = _SENTENCE.search(window)
  if cut and cut.start() > 0:
    window = window[:cut.start()]
  for pattern in stop_names:
    match = pattern.search(window)
    if match and match.start() > 0:
      window = window[:match.start()]
  found = []
  for match in _NUM.finditer(window):
    if _REF_BEFORE.search(window[:match.start()]):
      continue
    if _not_a_value(window, match, line[start:start + WINDOW]):
      continue
    try:
      found.append((match.group(0),
                    float(match.group(0).replace(",", ""))))
    except ValueError:
      continue
  return found, window


def _matches(shown, number, wanted, percent):
  decimals = len(shown.split(".", 1)[1].split("e")[0].split("E")[0]) if (
      "." in shown) else 0
  for value in wanted:
    for scale in SCALES + ((100.0, 0.01) if percent else ()):
      target = value * scale
      tol = max(abs(target) * REL_TOL, 0.5 * 10 ** -decimals * 1.0001)
      if abs(number - target) <= tol or abs(abs(number) - abs(target)) <= tol:
        return True
  return False


def compare(data, paths):
  """Looks for the declared values in the deliverables.

  Returns:
    {"mismatches": [{"path", "line", "name", "shown", "declared", "text"}],
     "found": {name: count of places that agree}, "unreadable": [paths]}.
  """
  groups = collections.OrderedDict()
  for item in data["values"]:
    group = groups.setdefault(item["name"].lower(), {
        "name": item["name"], "values": [], "patterns": []})
    group["values"].append(item["value"])
    for label in [item["name"]] + item["aliases"]:
      pattern = _name_pattern(label)
      if pattern and pattern.pattern not in [p.pattern for p in group["patterns"]]:
        group["patterns"].append(pattern)
  every = [p for g in groups.values() for p in g["patterns"]]
  mismatches, found, unreadable = [], collections.Counter(), []
  for path, lines in readable_files(paths):
    if lines is None:
      unreadable.append(path)
      continue
    for number, line in enumerate(lines, 1):
      for group in groups.values():
        others = [p for p in every if p not in group["patterns"]]
        for pattern in group["patterns"]:
          for match in pattern.finditer(line):
            shown, window = _numbers_after(line, match.end(), others)
            if not shown:
              continue
            percent = "%" in window
            if any(_matches(s, n, group["values"], percent) for s, n in shown):
              found[group["name"]] += 1
            else:
              mismatches.append({
                  "path": path, "line": number, "name": group["name"],
                  "shown": [s for s, _ in shown][:4],
                  "declared": group["values"][:4],
                  "text": common.clip(line, 140)})
  return {"mismatches": mismatches, "found": dict(found),
          "unreadable": unreadable}


def _verdict(check):
  """True, False, or None (not applicable / not enough to decide)."""
  if check.get("applies") is False:
    return None
  if isinstance(check.get("pass"), bool):
    return check["pass"]
  demand, capacity = _number(check.get("demand")), _number(check.get("capacity"))
  if demand is None or capacity is None:
    return None
  if str(check.get("limit") or "max").lower().startswith("min"):
    return demand >= capacity
  return demand <= capacity


def check_cases(data):
  """Reports failed checks and cases that were not checked for every limit."""
  failed, tight, unchecked, gaps, unknown = [], [], [], [], []
  cases = data["cases"]
  by_case = collections.defaultdict(set)
  names = set()
  for check in data["checks"]:
    case = str(check.get("case") or "").strip()
    name = str(check.get("check") or check.get("name") or "").strip()
    names.add(name)
    by_case[case].add(name)
    if cases and case and case not in cases:
      unknown.append(case)
    verdict = _verdict(check)
    label = "%s%s" % (name or "check", " [%s]" % case if case else "")
    if verdict is False:
      failed.append("%s: demand %s, capacity %s" % (
          label, check.get("demand"), check.get("capacity")))
    elif verdict:
      demand = _number(check.get("demand"))
      capacity = _number(check.get("capacity"))
      if demand is not None and capacity:
        ratio = demand / capacity
        if str(check.get("limit") or "max").lower().startswith("min"):
          ratio = capacity / demand if demand else 0.0
        if ratio > TIGHT_RATIO:
          tight.append("%s: ratio %.3f" % (label, ratio))
  for case in cases:
    if case not in by_case:
      unchecked.append(case)
    else:
      missing = sorted(n for n in names - by_case[case] if n)
      if missing:
        gaps.append("%s: no %s" % (case, ", ".join(missing[:8])))
  return {"failed": failed, "tight": tight, "unchecked_cases": unchecked,
          "case_gaps": gaps, "unknown_cases": sorted(set(unknown))}


def run(out, paths):
  """Checks the results file against the deliverables.

  Returns:
    {"present", "problem", "blocking": [str], "warnings": [str], ...}.
  """
  data, problem = load(out)
  result = {"present": data is not None, "problem": problem,
            "blocking": [], "warnings": []}
  if data is None:
    if problem != "missing":
      result["blocking"].append("%s is %s" % (results_path(out), problem))
    return result
  compared = compare(data, paths)
  # A name written on many lines of one file with many different numbers is a
  # per-item list (one row per wall, per member) that results.json does not
  # itemise; that is not evidence of a wrong value, so it only warns.
  groups = collections.defaultdict(list)
  for item in compared["mismatches"]:
    groups[(item["path"], item["name"])].append(item)
  kept = []
  for (path, name), items in groups.items():
    shown = {s for item in items for s in item["shown"]}
    if len(items) >= 3 and len(shown) > len(items[0]["declared"]) + 1:
      result["warnings"].append(
          "%s writes %s on %d lines with %d different numbers; if these are"
          " results, declare each one (with its case) in results.json" % (
              path, name, len(items), len(shown)))
    else:
      kept.extend(items)
  compared["mismatches"] = kept
  cases = check_cases(data)
  result.update(compared)
  result.update(cases)
  for item in compared["mismatches"][:MAX_LISTED]:
    result["blocking"].append(
        "%s line %d writes %s as %s, but results.json has %s: %s" % (
            item["path"], item["line"], item["name"],
            "/".join(item["shown"]),
            "/".join("%g" % v for v in item["declared"]), item["text"]))
  extra = len(compared["mismatches"]) - MAX_LISTED
  if extra > 0:
    result["blocking"].append("... and %d more value mismatch(es)" % extra)
  for line in cases["failed"][:MAX_LISTED]:
    result["blocking"].append("check fails: " + line)
  for case in cases["unchecked_cases"]:
    result["blocking"].append("case %s has no check in results.json" % case)
  for line in cases["case_gaps"][:MAX_LISTED]:
    result["blocking"].append(
        "case not checked for every limit (%s); add the check, or record it"
        ' with "applies": false if that limit does not apply' % line)
  for line in cases["tight"][:MAX_LISTED]:
    result["warnings"].append("check met with almost no margin: " + line)
  for case in cases["unknown_cases"]:
    result["warnings"].append('check case "%s" is not in "cases"' % case)
  for path in compared["unreadable"]:
    result["warnings"].append("could not read %s for the value check" % path)
  if data["values"] and not compared["found"] and not compared["mismatches"]:
    result["warnings"].append(
        "no declared value name was found in any deliverable: use the labels"
        " the deliverables use as names or aliases")
  return result


def format_text(result):
  lines = ["RESULTS: %s" % (
      "no results file" if not result["present"] else
      "PASS" if not result["blocking"] else "FAIL")]
  for title, key in (("Blocking", "blocking"), ("Warnings", "warnings")):
    if result[key]:
      lines.append("%s (%d):" % (title, len(result[key])))
      lines.extend("  - %s" % item for item in result[key])
  if result.get("found"):
    lines.append("Values that agree: " + ", ".join(
        "%s x%d" % (k, v) for k, v in sorted(result["found"].items())))
  return "\n".join(lines) + "\n"


def main(argv=None):
  parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
  parser.add_argument("command", choices=("check",))
  parser.add_argument("--out", default=DEFAULT_OUT)
  parser.add_argument("--deliverable", action="append", default=[])
  parser.add_argument("--json", action="store_true")
  args = parser.parse_args(argv)
  common.safe_output()
  result = run(args.out, args.deliverable)
  if args.json:
    sys.stdout.write(json.dumps(result, indent=1, sort_keys=True) + "\n")
  else:
    sys.stdout.write(format_text(result))
  return 0 if not result["blocking"] else 1


if __name__ == "__main__":
  sys.exit(main())
