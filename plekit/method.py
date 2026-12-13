"""Prescribed analysis method: find it in the documents, prove it on the example.

  python3 method.py find [--out OUT] [--max N]
  python3 method.py check [--out OUT] [--json]

`find` lists the lines of the current documents that prescribe how a result
must be computed (a required procedure, model, element, support or boundary
condition, stiffness basis, load application, mesh or convergence rule) and
the lines that publish a verification or worked example. It writes
OUT/method_candidates.md. It reads the text cache and inventory that
extract.py and inventory.py left in OUT; superseded files are left out.

`check` reads OUT/method_check.json, which the agent writes:

  {"procedure": [{"source": "...", "clause": "...", "prescribes": "...",
                  "implemented_in": "script.py:function"}],
   "examples": [{"source": "...", "clause": "...", "quantity": "...",
                 "published": 0.0, "yours": 0.0, "tolerance_pct": 1.0}],
   "example_script": "script.py",
   "not_compared": [{"quantity": "...", "why": "..."}],
   "equilibrium": [{"case": "...", "direction": "X", "applied": 0.0,
                    "reactions": 0.0}],
   "no_equilibrium": "why, if no result is a force balance",
   "load_directions": {"footprint": [[0, 0], [10, 0], [10, 5], [0, 5]],
                       "faces": [{"face": "...", "p0": [0, 0], "p1": [10, 0],
                                  "applied": [0, 1], "convention": "inward"}]},
   "no_load_directions": "why, if no load acts on a face of a plan outline",
   "no_example": "why, if the documents publish none"}

It blocks when the procedure list is empty or a step names no source, clause
or implementation; when no example row is given and `no_example` does not say
why; and when a reproduced value differs from the published one by more than
its tolerance (default DEFAULT_TOL_PCT percent, or an absolute ABS_FLOOR for a
published value near zero). `find` also reads the table of values printed
under each example heading (OUT/method_examples.json); every value there must
be compared, or listed in not_compared with the reason, so that a statics
total alone (applied load = sum of reactions) does not pass for a check of
the method. `example_script` is the script that reproduced the example; it
must be one of the files the procedure steps name in implemented_in, so the
example runs through the code that produces the deliverable. Each
`equilibrium` row holds, for one load case and direction, the signed sum of
the applied loads and the signed sum of the reactions as the deliverable
reports them; their magnitudes must agree within DEFAULT_TOL_PCT percent (a
total of magnitudes, |a| + |b|, where the members push opposite ways does not
balance). Without rows, `no_equilibrium` must say why. `load_directions`
lists each face load in plan with the direction the script applies it
(`applied`, a vector) and the documents' convention (`inward` or `outward`);
check steps a short way from the face midpoint along `applied` and blocks
when the point falls on the wrong side of the footprint polygon. Without it,
`no_load_directions` must say why. Exit code 0 when nothing blocks.
"""

import argparse
import json
import os
import re
import sys

try:
  from . import _common as common
  from . import reqs
except ImportError:  # run as a plain script
  sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
  import _common as common
  import reqs

CHECK_NAME = "method_check.json"
CANDIDATES_NAME = "method_candidates.md"
EXAMPLES_NAME = "method_examples.json"
DEFAULT_TOL_PCT = 1.0
# |published| below this is compared as an absolute difference of this size
ABS_FLOOR = 1e-6
MAX_FIND = 120

_EXAMPLE = re.compile(
    r"\b(?:verification|worked|benchmark|validation|calibration|test)\s+"
    r"(?:example|problem|case|model)s?\b|\bexample\s+(?:calculation|problem)\b",
    re.I)
_PRESCRIBE = re.compile(
    r"\b(?:shall|must|is to|are to|required to)\b[^.]{0,80}?\b(?:"
    r"analy[sz]\w*|model+\w*|idealis\w*|idealiz\w*|mesh\w*|discreti[sz]\w*|"
    r"element|support|boundary|restrain\w*|spring|stiffness|rigid|flexible|"
    r"distribut\w*|procedure|method|algorithm|solver|converg\w*|"
    r"refine\w*|integrat\w*|interpolat\w*|calculat\w*|comput\w*)\b"
    r"|\b(?:analysis|design|calculation)\s+(?:procedure|method)\b"
    r"|\b(?:required|prescribed|mandatory)\s+(?:method|procedure|analysis|model)\b"
    r"|\b(?:method|procedure|model|analysis|distribution)\b[^.]{0,60}?\b(?:"
    r"is|are)\s+(?:required|not accepted|not permitted)\b",
    re.I)
# A numbered heading about how something is computed ("9.4 Supports.",
# "Analysis procedure", "Mesh convergence"): procedures are often written as
# plain numbered steps with no "shall".
_METHOD_HEAD = re.compile(
    r"\b(?:analy[sz]\w*|model+\w*|method\w*|procedure\w*|mesh\w*|elements?|"
    r"supports?|boundary|restraints?|springs?|stiffness|loads?|loading|"
    r"recovery|converg\w*|verification|refinement|discreti[sz]\w*|"
    r"idealis\w*|idealiz\w*|algorithm|solver|calculation\w*)\b", re.I)
# Path parts that mark a reference library rather than the project's own set.
_LIBRARY = re.compile(r"(?:^|/)(?:library|libraries|standards?|codes?|"
                      r"references?|public)(?:/|$)", re.I)
PER_DOC = 25
_TOC = re.compile(r"(?:\.\s?){5,}\s*\d*\s*$")
# A published value row under an example heading: "label   12.5 kips",
# "elements / nodes   240 / 273" (two or more spaces before the value).
_NUMBER = r"-?\d[\d,]*(?:\.\d+)?"
_VALUE_ROW = re.compile(r"^(?P<label>\S.*?\S)\s{2,}(?P<value>%s(?:\s*/\s*%s)*)"
                        r"\s*[^\d\s][^\d]{0,14}$|^(?P<label2>\S.*?\S)\s{2,}"
                        r"(?P<value2>%s(?:\s*/\s*%s)*)$" % ((_NUMBER,) * 4))
EXAMPLE_SPAN = 60
MATCH_PCT = 0.5


def check_path(out):
  return os.path.join(out, CHECK_NAME)


def examples_path(out):
  return os.path.join(out, EXAMPLES_NAME)


def _values(lines, start):
  """The published value rows printed below an example heading at start."""
  rows = []
  for line in lines[start + 1:start + 1 + EXAMPLE_SPAN]:
    if not line:
      continue
    match = _VALUE_ROW.match(line)
    if match:
      label = match.group("label") or match.group("label2")
      value = match.group("value") or match.group("value2")
      nums = [float(v.replace(",", "")) for v in re.findall(_NUMBER, value)]
      rows.append({"label": common.clip(label, 80), "values": nums,
                   "text": common.clip(line, 160)})
    elif rows and reqs._head(line):  # pylint: disable=protected-access
      break  # the next clause starts after the table
    elif _EXAMPLE.search(line):
      break  # another example starts
  return rows


def _scan(text):
  """Returns (examples, sections, prescriptions) hits of one document."""
  found = {"examples": [], "sections": [], "prescriptions": []}
  clause = None
  lines = [raw.strip() for raw in text.splitlines()]
  for i, line in enumerate(lines):
    if not line:
      continue
    head = reqs._head(line)  # pylint: disable=protected-access
    if head:
      clause = head
    if _TOC.search(line):
      continue  # a table-of-contents entry, not the clause itself
    hit = {"clause": clause, "line": common.clip(line, 220)}
    if _EXAMPLE.search(line):
      found["examples"].append(dict(hit, published=_values(lines, i)))
    if head and _METHOD_HEAD.search(line[:80]):
      found["sections"].append(hit)
    # a sentence wrapped onto the next line is matched across the break
    # (when the next line matches on its own, it is listed itself instead)
    nxt = lines[i + 1] if i + 1 < len(lines) else ""
    if _PRESCRIBE.search(line) or (
        _PRESCRIBE.search(line + " " + nxt) and not _PRESCRIBE.search(nxt)):
      found["prescriptions"].append(hit)
  return found


def find(out, max_hits=MAX_FIND, per_doc=PER_DOC):
  """Returns {"examples", "sections", "prescriptions": [...], "searched": int}.

  Each hit is {"path", "clause", "line"}; the clause is the last heading seen
  above the line, as reqs.py recognises headings. The project's own documents
  come before a reference library, documents that publish an example come
  first, and one document gives at most per_doc hits of each kind, so a long
  standard cannot crowd out the project's criteria.
  """
  corpus = reqs.load_corpus(out)
  docs = []
  searched = 0
  for path in sorted(corpus["files"]):
    entry = corpus["files"][path]
    if reqs.stale_reason(entry, corpus):
      continue
    text = reqs.doc_text(entry, corpus, out)
    if not text:
      continue
    searched += 1
    found = _scan(text)
    docs.append((bool(_LIBRARY.search(path)), not found["examples"], path, found))
  docs.sort(key=lambda d: d[:3])
  hits = {"examples": [], "sections": [], "prescriptions": [],
          "searched": searched}
  for _, _, path, found in docs:
    for key in ("examples", "sections", "prescriptions"):
      for hit in found[key][:per_doc]:
        if len(hits[key]) < max_hits:
          hits[key].append(dict(hit, path=path))
  return hits


def format_find(hits):
  lines = ["# Prescribed method: candidate lines (%d documents searched)" %
           hits["searched"], ""]
  for title, key in (("Verification / worked examples", "examples"),
                     ("Clauses about how results are computed", "sections"),
                     ("Lines that prescribe how to compute", "prescriptions")):
    lines.append("## %s (%d)" % (title, len(hits[key])))
    for hit in hits[key]:
      lines.append("- %s [%s]: %s" % (hit["path"], hit["clause"] or "-",
                                      hit["line"]))
    lines.append("")
  tables = [h for h in hits["examples"] if h.get("published")]
  if tables:
    lines.append("## Published example values to reproduce")
    for hit in tables:
      lines.append("%s [%s]:" % (hit["path"], hit["clause"] or "-"))
      for row in hit["published"]:
        lines.append("  - %s" % row["text"])
    lines.append("Compare every value above in method_check.json, or list it in"
                 " not_compared with the reason.")
    lines.append("")
  if not hits["searched"]:
    lines.append("No extracted documents were found in this --out folder:"
                 " run extract.py and inventory.py first, then find again.")
  lines.append(
      "Read each hit in its document. Put every prescribed step in"
      " method_check.json with the script that implements it, and reproduce"
      " each published example through the same code before you use it.")
  return "\n".join(lines) + "\n"


def _num(value):
  if isinstance(value, bool):
    return None
  if isinstance(value, (int, float)):
    return float(value)
  try:
    return float(str(value).replace(",", "").strip())
  except ValueError:
    return None


def check(out):
  """Returns {"present", "ok", "blocking": [str], "rows": [compared rows]}."""
  path = check_path(out)
  result = {"present": os.path.isfile(path), "ok": False, "blocking": [],
            "rows": []}
  if not result["present"]:
    result["blocking"].append(
        "no %s: list the prescribed procedure and the reproduced example"
        " (method.py --help shows the format)" % path)
    return result
  try:
    with open(path, "r", encoding="utf-8") as f:
      data = json.load(f)
  except (OSError, ValueError) as err:
    result["blocking"].append("%s is not valid JSON: %s" % (path, err))
    return result
  if not isinstance(data, dict):
    result["blocking"].append("%s must hold a JSON object" % path)
    return result
  block = result["blocking"]
  steps = data.get("procedure") or []
  if not isinstance(steps, list) or not steps:
    block.append("procedure is empty: list each step the governing documents"
                 " prescribe, with source, clause and implemented_in")
    steps = []
  for i, step in enumerate(steps, 1):
    if not isinstance(step, dict):
      block.append("procedure step %d is not an object" % i)
      continue
    lacking = [k for k in ("source", "clause", "prescribes", "implemented_in")
               if not str(step.get(k) or "").strip()]
    if lacking:
      block.append("procedure step %d lacks %s" % (i, ", ".join(lacking)))
  examples = data.get("examples") or []
  if not isinstance(examples, list):
    block.append("examples must be a list")
    examples = []
  if not examples and not str(data.get("no_example") or "").strip():
    block.append("no reproduced example: compare your code's output with the"
                 " published verification example, or say in no_example why"
                 " the documents publish none")
  for i, row in enumerate(examples, 1):
    if not isinstance(row, dict):
      block.append("example row %d is not an object" % i)
      continue
    name = str(row.get("quantity") or "row %d" % i)
    pub, got = _num(row.get("published")), _num(row.get("yours"))
    tol = _num(row.get("tolerance_pct"))
    tol = DEFAULT_TOL_PCT if tol is None or tol <= 0 else tol
    if pub is None or got is None:
      block.append("example %s: published and yours must both be numbers" % name)
      continue
    diff = abs(got - pub)
    pct = 100.0 * diff / abs(pub) if abs(pub) > ABS_FLOOR else None
    ok = diff <= ABS_FLOOR if pct is None else pct <= tol
    result["rows"].append({"quantity": name, "published": pub, "yours": got,
                           "diff_pct": pct, "tolerance_pct": tol, "ok": ok})
    if not ok:
      block.append(
          "example %s: yours %g vs published %g (%s, tolerance %g%%): find the"
          " prescribed step your model does differently; do not tune factors"
          " to force the match" % (
              name, got, pub,
              "%.2f%%" % pct if pct is not None else "abs %g" % diff, tol))
  _check_coverage(out, data, examples, steps, block)
  _check_equilibrium(data, block, result)
  _check_directions(data, block)
  result["ok"] = not block
  return result


def _check_equilibrium(data, block, result):
  rows = data.get("equilibrium") or []
  if not isinstance(rows, list):
    block.append("equilibrium must be a list")
    return
  if not rows:
    if not str(data.get("no_equilibrium") or "").strip():
      block.append(
          "no equilibrium rows: for each load case and direction give the"
          " signed sum of the applied loads and of the reported reactions, or"
          " say in no_equilibrium why no result is a force balance")
    return
  for i, row in enumerate(rows, 1):
    if not isinstance(row, dict):
      block.append("equilibrium row %d is not an object" % i)
      continue
    name = "%s %s" % (row.get("case") or "row %d" % i, row.get("direction") or "")
    app, rea = _num(row.get("applied")), _num(row.get("reactions"))
    if app is None or rea is None:
      block.append("equilibrium %s: applied and reactions must both be numbers"
                   % name.strip())
      continue
    diff = abs(abs(app) - abs(rea))
    ok = diff <= max(ABS_FLOOR, abs(app) * DEFAULT_TOL_PCT / 100.0)
    result["rows"].append({"quantity": "equilibrium " + name.strip(),
                           "published": app, "yours": rea,
                           "diff_pct": 100.0 * diff / abs(app) if abs(app) > ABS_FLOOR else None,
                           "tolerance_pct": DEFAULT_TOL_PCT, "ok": ok})
    if not ok:
      block.append(
          "equilibrium %s: reported reactions sum to %g but the applied load"
          " is %g: a total over several members is the signed sum (take the"
          " magnitude last), and each load acts in the direction the"
          " documents define" % (name.strip(), rea, app))


def _inside(pt, poly):
  """Even-odd rule point-in-polygon test."""
  x, y = pt
  inside = False
  for i in range(len(poly)):
    (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % len(poly)]
    if (y1 > y) != (y2 > y):
      xc = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
      if x < xc:
        inside = not inside
  return inside


def _pair(v):
  try:
    a, b = float(v[0]), float(v[1])
    return a, b
  except (TypeError, ValueError, IndexError):
    return None


def _check_directions(data, block):
  spec = data.get("load_directions")
  if not spec:
    if not str(data.get("no_load_directions") or "").strip():
      block.append(
          "no load_directions: give the footprint polygon and, for each face"
          " load, its end points and the direction your script applies it"
          " in, or say in no_load_directions why no load acts on a face")
    return
  if not isinstance(spec, dict):
    block.append("load_directions must be an object")
    return
  poly = [_pair(p) for p in spec.get("footprint") or []]
  if len(poly) < 3 or any(p is None for p in poly):
    block.append("load_directions.footprint needs at least three [x, y] points")
    return
  faces = spec.get("faces") or []
  if not isinstance(faces, list) or not faces:
    block.append("load_directions.faces is empty")
    return
  xs, ys = [p[0] for p in poly], [p[1] for p in poly]
  step = 1e-3 * max(max(xs) - min(xs), max(ys) - min(ys), 1e-9)
  for i, face in enumerate(faces, 1):
    if not isinstance(face, dict):
      block.append("load_directions face %d is not an object" % i)
      continue
    name = str(face.get("face") or "face %d" % i)
    p0, p1, d = _pair(face.get("p0")), _pair(face.get("p1")), _pair(face.get("applied"))
    conv = str(face.get("convention") or "").strip().lower()
    if p0 is None or p1 is None or d is None or conv not in ("inward", "outward"):
      block.append("load_directions %s needs p0, p1, applied [x, y] and"
                   " convention inward or outward" % name)
      continue
    norm = (d[0] ** 2 + d[1] ** 2) ** 0.5
    if norm == 0:
      block.append("load_directions %s: applied direction is zero" % name)
      continue
    mid = ((p0[0] + p1[0]) / 2.0, (p0[1] + p1[1]) / 2.0)
    pt = (mid[0] + step * d[0] / norm, mid[1] + step * d[1] / norm)
    if _inside(pt, poly) != (conv == "inward"):
      block.append(
          "load_directions %s: the applied direction (%g, %g) points %s the"
          " footprint, but the documents say %s: fix the load's sign in the"
          " script that computes the deliverable" % (
              name, d[0], d[1], "out of" if conv == "inward" else "into", conv))


def _base(path):
  return os.path.basename(str(path or "").replace("\\", "/")).lower()


def _same_clause(a, b):
  a, b = str(a or "").strip().lower(), str(b or "").strip().lower()
  return not a or not b or a == b or a in b or b in a


def _published_tables(out):
  try:
    with open(examples_path(out), "r", encoding="utf-8") as f:
      tables = json.load(f)
  except (OSError, ValueError):
    try:  # find was not run: read the example tables now
      tables = find(out)["examples"]
    except Exception:  # pylint: disable=broad-except
      return []
  if not isinstance(tables, list):
    return []
  return [t for t in tables if isinstance(t, dict) and t.get("published")]


def _check_coverage(out, data, examples, steps, block):
  """Every published example value compared; the example run by the code."""
  rows = [r for r in examples if isinstance(r, dict)]
  tables = _published_tables(out)
  skipped = [str(n.get("quantity") or "").lower()
             for n in (data.get("not_compared") or []) if isinstance(n, dict)
             and str(n.get("why") or "").strip()]
  used = [t for t in tables if any(
      _base(r.get("source")) == _base(t.get("path"))
      and _same_clause(r.get("clause"), t.get("clause")) for r in rows)]
  if not rows:
    if str(data.get("no_example") or "").strip():
      for t in tables:
        if not _LIBRARY.search(t.get("path") or ""):
          block.append(
              "%s [%s] publishes a verification example (%d values):"
              " reproduce it; no_example is only for documents that publish"
              " none" % (t["path"], t.get("clause") or "-", len(t["published"])))
    return
  pubs = [_num(r.get("published")) for r in rows]
  pubs = [p for p in pubs if p is not None]
  for t in used:
    for row in t["published"]:
      label = row["label"].lower()
      if any(label in s or s in label for s in skipped if s):
        continue
      if all(any(abs(p - v) <= max(ABS_FLOOR, abs(v) * MATCH_PCT / 100.0)
                 for p in pubs) for v in row["values"]):
        continue
      block.append(
          "example %s [%s] publishes '%s' but method_check.json does not"
          " compare it: reproduce every published value (equal load and"
          " reaction totals alone do not test the method), or list it in"
          " not_compared with why" % (_base(t["path"]), t.get("clause") or "-",
                                      row["text"]))
  script = str(data.get("example_script") or "").strip()
  files = [_base(str(s.get("implemented_in") or "").split(":")[0])
           for s in steps if isinstance(s, dict)]
  if not script:
    block.append("example_script is missing: name the script that reproduced"
                 " the example; it must be the code that computes the"
                 " deliverable")
  elif _base(script.split(":")[0]) not in files:
    block.append("example_script %s is not one of the files named in the"
                 " procedure's implemented_in: run the example through the"
                 " code that computes the deliverable, not a separate copy"
                 % script)


def format_check(result):
  lines = ["METHOD: %s" % ("PASS" if result["ok"] else "FAIL")]
  for row in result["rows"]:
    lines.append("  %s %-40s published %-12g yours %-12g %s" % (
        "ok  " if row["ok"] else "FAIL", common.clip(row["quantity"], 40),
        row["published"], row["yours"],
        "-" if row["diff_pct"] is None else "%.2f%%" % row["diff_pct"]))
  for item in result["blocking"]:
    lines.append("  - " + item)
  return "\n".join(lines) + "\n"


def main(argv=None):
  parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
  sub = parser.add_subparsers(dest="cmd")
  p_find = sub.add_parser("find")
  p_find.add_argument("--out", default=reqs.DEFAULT_OUT)
  p_find.add_argument("--max", type=int, default=MAX_FIND)
  p_check = sub.add_parser("check")
  p_check.add_argument("--out", default=reqs.DEFAULT_OUT)
  p_check.add_argument("--json", action="store_true")
  args = parser.parse_args(argv)
  common.safe_output()
  if args.cmd == "find":
    hits = find(args.out, args.max)
    text = format_find(hits)
    common.write_text(text, os.path.join(args.out, CANDIDATES_NAME))
    common.write_json([h for h in hits["examples"] if h.get("published")],
                      examples_path(args.out))
    sys.stdout.write(text)
    return 0 if hits["searched"] else 1
  if args.cmd == "check":
    result = check(args.out)
    if args.json:
      sys.stdout.write(json.dumps(result, indent=1, sort_keys=True) + "\n")
    else:
      sys.stdout.write(format_check(result))
    return 0 if result["ok"] else 1
  parser.print_help()
  return 2


if __name__ == "__main__":
  sys.exit(main())
