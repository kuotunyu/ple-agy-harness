"""Last check before finishing: are the deliverables on disk and readable?

  python3 gate.py [--out OUT] [--root DIR] [--deliverable PATH ...]
                  [--ledger] [--notes] [--strict] [--json]

Deliverables are the paths given with --deliverable plus the path of every
"deliverable" row in the requirement ledger (OUT/requirements.jsonl). Each one
is opened again from disk with validate.py.

By default only the deliverables can block. --ledger also wants a ledger with
rows, no format errors, every hard row marked met or waived, and no
requirement clause or line of the task statement or a cited document left
unread (see reqs.py check). --notes also wants OUT/scoring_notes.md.
--results checks OUT/results.json against the deliverables (results.py): a
reported number that disagrees with it, a failed check, or a case not checked
blocks. --method checks OUT/method_check.json (method.py check): the
prescribed procedure is listed and the published example reproduced within
tolerance. --strict is ledger, notes and results.

Exit code 0 when nothing blocks, 1 otherwise. A pass means the files are there
and readable and the bookkeeping is closed, not that the engineering is right.
"""

import argparse
import json
import os
import re
import sys

try:
  from . import _common as common
  from . import method as method_mod
  from . import reqs
  from . import results as results_mod
  from . import validate
except ImportError:  # run as a plain script
  sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
  import _common as common
  import method as method_mod
  import reqs
  import results as results_mod
  import validate

NOTES_NAME = "scoring_notes.md"
MIN_NOTES_CHARS = 100
MAX_LISTED = 20
# A document with more open requirement items than this only warns.
MAX_TODO_BLOCK = 100
# More current documents than this nobody cites only warns (a large corpus).
MAX_UNREAD_BLOCK = 40


def collect_deliverables(paths, rows, root):
  """Returns the absolute deliverable paths, without duplicates, in order."""
  wanted = list(paths or [])
  wanted += [r.get("path", "") for r in rows if r.get("kind") == "deliverable"]
  out = []
  for path in wanted:
    path = _archive_member(str(path).strip())[0]
    if not path:
      continue
    if not os.path.isabs(path):
      path = os.path.join(root, path)
    path = os.path.normpath(path)
    if path not in out:
      out.append(path)
  return out


def _archive_member(path):
  """Splits "out/package.zip!calc.pdf" into ("out/package.zip", "calc.pdf")."""
  match = re.match(r"^(.*?\.zip)!(.+)$", path, re.I)
  if match:
    return match.group(1), match.group(2).strip("/")
  return path, None


def _norm(word):
  return word[:-1] if len(word) > 3 and word.endswith("s") else word


def missing_contents(rows, root):
  """Required content that a deliverable row lists but its file lacks.

  A deliverable row may list, in "contains" (";"-separated), the sections,
  sheets, tables, columns or layers its file must hold. A phrase is found
  when every content word of it appears on one line of the file's text (a
  heading, a sheet name, a header row). The
  path may name one member of a zip archive as "package.zip!member".

  Returns:
    [(row id, file label, [missing phrases])].
  """
  found = []
  for row in rows:
    if row.get("kind") != "deliverable" or not row.get("contains"):
      continue
    path, member = _archive_member(str(row.get("path") or "").strip())
    if not path:
      continue
    if not os.path.isabs(path):
      path = os.path.normpath(os.path.join(root, path))
    texts = []
    for label, lines in results_mod.readable_files([path]):
      if lines is None:
        continue
      if member and not label.lower().endswith("!" + member.lower()):
        continue
      texts.append("\n".join(lines))
    if not texts:
      continue  # a missing or unreadable file is reported on its own
    lines = [{_norm(w) for w in reqs._content_words(line)}  # pylint: disable=protected-access
             for text in texts for line in text.splitlines()]
    phrases = [p.strip() for p in str(row["contains"]).split(";") if p.strip()]
    lacking = []
    for phrase in phrases:
      need = {_norm(w) for w in reqs._content_words(phrase)}  # pylint: disable=protected-access
      if need and not any(need <= words for words in lines):
        lacking.append(phrase)
    if lacking:
      found.append((str(row.get("id")), path + ("!" + member if member else ""),
                    lacking))
  return found


def _ledger_todo(checked, target, warnings):
  """Blocks on requirement clauses and lines nobody has gone through yet.

  Only in the task statement and in documents the ledger already cites, and
  only for a document with at most MAX_TODO_BLOCK open items: a long
  reference standard the task touches in one place would otherwise hold the
  gate for hundreds of clauses that do not apply.
  """
  for source, item in sorted(checked.get("todo", {}).items()):
    if not (item["cited"] or item["instruction"]):
      continue
    line = ("%s: %d requirement clause(s) or line(s) neither in the ledger"
            " nor skipped as not applicable: run reqs.py check, then add rows"
            " or reqs.py skip" % (source, item["open"]))
    (target if item["open"] <= MAX_TODO_BLOCK else warnings).append(line)
  # A document nobody cites is not gone through clause by clause above; a
  # drawing's notes or a catalogue's table then never reach the ledger.
  unread = [d["path"] for d in checked.get("unread_documents") or ()]
  if unread:
    line = ("%d current document(s) that no ledger row cites and that were not"
            " skipped as a whole: %s%s. Add rows for what each requires, or"
            ' reqs.py skip --source PATH --why "..." document' % (
                len(unread), ", ".join(unread[:MAX_LISTED]),
                " ..." if len(unread) > MAX_LISTED else ""))
    (target if len(unread) <= MAX_UNREAD_BLOCK else warnings).append(line)


def run(out, root=".", deliverables=(), need_ledger=False, need_notes=False,
        need_results=False, need_method=False):
  """Runs the gate.

  Args:
    out: Folder holding the ledger and the scoring notes.
    root: Folder that relative deliverable paths are resolved against.
    deliverables: Paths known to the caller.
    need_ledger: Block on an empty ledger, ledger format errors, and hard
      rows that are not settled (otherwise those are warnings).
    need_notes: Block when the scoring notes are missing.

  Returns:
    {"ok", "blocking": [str], "warnings": [str],
     "deliverables": [validate results], "ledger": {...} or None,
     "notes": bool}.
  """
  blocking, warnings = [], []
  ledger_file = reqs.ledger_path(out)
  rows, bad = reqs.read_ledger(ledger_file)
  paths = collect_deliverables(deliverables, rows, os.path.abspath(root))

  results = [validate.validate_path(p) for p in paths]
  if not paths:
    blocking.append(
        "no deliverable is known: pass --deliverable PATH, or add a "
        '"deliverable" row with its path to the ledger')
  for result in results:
    for problem in result["problems"]:
      line = "%s: %s (%s)" % (
          result["path"], problem["code"], problem["detail"])
      if problem["severity"] == "error":
        blocking.append("deliverable " + line)
      else:
        warnings.append(line)

  ledger = None
  if rows or bad:
    checked = reqs.check(rows, out, bad)
    by_id = {str(r.get("id")): r for r in rows}
    ledger = {"rows": len(rows), "open_hard": checked["open_hard"],
              "errors": len(checked["errors"]),
              "warnings": len(checked["warnings"]),
              "uncited_clauses": checked["uncited_clause_total"]}
    target = blocking if need_ledger else warnings
    if checked["errors"]:
      target.append("the ledger has %d format error(s): run reqs.py check"
                    % len(checked["errors"]))
    for rid in checked["open_hard"][:MAX_LISTED]:
      target.append("hard requirement not settled: %s %s" % (
          rid, common.clip(by_id[rid].get("text", ""), 120)))
    extra = len(checked["open_hard"]) - MAX_LISTED
    if extra > 0:
      target.append("... and %d more hard requirement(s) not settled" % extra)
    hard = [r for r in rows if r.get("kind") == "hard"]
    if rows and not hard:
      # a register of info rows only lets the gate pass without any check
      target.append("the ledger has no hard requirement: add the binding"
                    " limits from the task and its documents as kind hard")
    unproven = checked["flagged"].get("met_without_evidence", [])
    hard_ids = {str(r.get("id")) for r in hard}
    unproven_hard = [rid for rid in unproven if rid in hard_ids]
    if unproven_hard:
      target.append("hard row(s) marked met with no evidence: %s" % (
          ", ".join(unproven_hard[:MAX_LISTED])))
    unproven_other = [rid for rid in unproven if rid not in hard_ids]
    if unproven_other:
      warnings.append("%d row(s) marked met with no evidence: %s" % (
          len(unproven_other), ", ".join(unproven_other[:MAX_LISTED])))
    _ledger_todo(checked, target, warnings)
    # wording can differ from the documents' list, so this only warns
    for rid, label, lacking in missing_contents(rows, os.path.abspath(root)):
      warnings.append("%s %s may lack required content: %s" % (
          rid, label, "; ".join(lacking[:MAX_LISTED])))
    doubtful = sum(len(checked["flagged"].get(code, []))
                   for code in reqs.DOUBTFUL)
    if doubtful:
      warnings.append("%d ledger row(s) cite a file, clause or number that "
                      "could not be confirmed: run reqs.py check" % doubtful)
  elif need_ledger:
    blocking.append("the requirement ledger is empty: %s" % ledger_file)

  notes_file = os.path.join(out, NOTES_NAME)
  notes = (os.path.isfile(notes_file) and
           len("".join(common.read_text(notes_file).split())) >= MIN_NOTES_CHARS)
  if need_notes and not notes:
    blocking.append("scoring notes are missing or too short: %s" % notes_file)

  numbers = None
  if need_results:
    numbers = results_mod.run(out, [r["path"] for r in results])
    if not numbers["present"] and numbers["problem"] == "missing":
      # removing the file must not be a way past the check
      blocking.append(
          "no %s: write the reported values, the cases and every check there"
          " (results.py --help shows the format), then run the gate again"
          % results_mod.results_path(out))
    blocking.extend("results: " + item for item in numbers["blocking"])
    warnings.extend("results: " + item for item in numbers["warnings"])

  method = None
  if need_method:
    method = method_mod.check(out)
    blocking.extend("method: " + item for item in method["blocking"])

  return {"ok": not blocking, "blocking": blocking, "warnings": warnings,
          "deliverables": results, "ledger": ledger, "notes": bool(notes),
          "method": None if method is None else method["ok"],
          "results": None if numbers is None else {
              "present": numbers["present"],
              "mismatches": len(numbers.get("mismatches") or []),
              "failed_checks": len(numbers.get("failed") or [])}}


def format_text(result, max_lines=40):
  """Renders a gate result for a terminal."""
  lines = ["GATE: %s" % ("PASS" if result["ok"] else "FAIL")]
  for item in result["deliverables"]:
    lines.append("  %s %s (%d bytes)" % (
        "ok  " if item["ok"] else "FAIL", item["path"], item["size"]))
  for title, key in (("Blocking", "blocking"), ("Warnings", "warnings")):
    items = result[key]
    if items:
      lines.append("%s (%d):" % (title, len(items)))
      lines.extend("  - %s" % item for item in items[:max_lines])
      if len(items) > max_lines:
        lines.append("  ... and %d more" % (len(items) - max_lines))
  ledger = result["ledger"]
  if ledger:
    lines.append(
        "Ledger: %d rows, %d hard not settled, %d clause(s) with requirement "
        "wording not cited" % (ledger["rows"], len(ledger["open_hard"]),
                               ledger["uncited_clauses"]))
  return "\n".join(lines) + "\n"


def main(argv=None):
  parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
  parser.add_argument("--out", default=reqs.DEFAULT_OUT)
  parser.add_argument("--root", default=".")
  parser.add_argument("--deliverable", action="append", default=[])
  parser.add_argument("--ledger", action="store_true")
  parser.add_argument("--notes", action="store_true")
  parser.add_argument("--results", action="store_true")
  parser.add_argument("--method", action="store_true")
  parser.add_argument("--strict", action="store_true")
  parser.add_argument("--json", action="store_true")
  args = parser.parse_args(argv)
  common.safe_output()
  result = run(args.out, args.root, args.deliverable,
               need_ledger=args.ledger or args.strict,
               need_notes=args.notes or args.strict,
               need_results=args.results or args.strict,
               need_method=args.method)
  if args.json:
    sys.stdout.write(json.dumps(result, indent=1, sort_keys=True) + "\n")
  else:
    sys.stdout.write(format_text(result))
  return 0 if result["ok"] else 1


if __name__ == "__main__":
  sys.exit(main())
