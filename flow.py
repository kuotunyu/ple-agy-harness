"""Flow control around the agent: preparation, working protocol and the gate.

The flow knows nothing about the model or the command-line agent. `serve.py`
gives it the task session and one coroutine, `turn(prompt, thread="main",
budget_sec=None)`, which sends a prompt to the agent and returns when the
agent stops. Prompts with the same `thread` share one conversation; another
thread is a fresh conversation. `budget_sec` caps how long the turn may run.

Each mechanism is switched by name through `PLE_MECHS` (comma separated, or
`all`; `DEFAULT_MECHS` applies when it is not set). With none of them the
harness is the unmodified baseline:

  prep     inventory of the task files, searchable text cache, environment
           probe, all done by the harness before the agent starts
  scoring  the agent first writes down how the task is scored
  ledger   the agent keeps a requirement ledger and checks it against the
           documents
  gate     after the agent stops, the harness opens the deliverables again,
           compares the numbers they report with one results file (and
           every case with its checks), and sends the agent back when
           something blocks
  early    a complete first version early, and a final message even when the
           agent gave none
  conservative  compliance before optimisation, margin on hard limits
  review   when the first pass ends with more than half of the time left,
           a second, fresh conversation checks the work against the
           documents; its findings go to a conversation that fixes them
  rules    a short list of general engineering working rules
  thrift   habits that keep the conversation small (and shorter tool
           output, see serve.py); the fixes after the review run in a fresh
           conversation that picks up from the files on disk
  trace    when the task asks for a requirements register, the calculation
           reads its constants from one params.json and a helper lists the
           ones the register does not record
  meter    cached task time and tool count on tool results only
  loopguard  warn on the next result after repeated failures or full writes
  evfix    enable review with evidence-only local corrections
  basics   only the five general working rules appended to the instruction,
           without helper scripts, prep, checkpoint, gate or review

Nothing here is specific to a task: the same text and the same checks are
applied to every task, and no grader or reference answer is ever read.
"""

from __future__ import annotations

import json
import os
import pathlib
import posixpath
import re
import shlex
from typing import Any, Awaitable, Callable

MECHS = (
    "prep",
    "scoring",
    "ledger",
    "gate",
    "early",
    "conservative",
    "review",
    "rules",
    "thrift",
    "modelcheck",
    "method",
    "trace",
    "basics",
    "meter",
    "evfix",
    "loopguard",
)
# The review runs when the first pass ends with more than this share of the
# run's time still left (a first pass that used most of the time was not cut
# short, and a review then would only crowd it), and with at least
# MIN_REVIEW_SEC left. It takes at most REVIEW_SHARE of what is left, and
# never longer than MAX_REVIEW_SEC.
REVIEW_MIN_LEFT_SHARE = 0.5
MIN_REVIEW_SEC = 2400
REVIEW_SHARE = 0.2
MAX_REVIEW_SEC = 1800
REVIEW_FILE = "/tmp/plekit-out/review.md"
MAX_REVIEW_CHARS = 8000
# Conversations that answer the task; serve.py counts every thread whose name
# starts with "main" as one (its last text is the final message).
MAIN_THREAD = "main"
FIX_THREAD = "main-fix"
# characters of one tool result the agent sees when thrift is on
THRIFT_MAX_TEXT = 12000
# What runs when PLE_MECHS is not set: empty is the baseline. The evaluation
# cannot set environment variables, so the mechanisms a submission uses are
# written here once the comparisons have decided them.
DEFAULT_MECHS = "basics"  # 12/13: five basic rules only; best measured setting on the dev pairs
KIT_DIR = "/tmp/plekit"
OUT_DIR = "/tmp/plekit-out"
KIT_FILES = (
    "__init__.py",
    "_common.py",
    "probe.py",
    "inventory.py",
    "extract.py",
    "validate.py",
    "reqs.py",
    "results.py",
    "gate.py",
    "method.py",
    "params.py",
)
PARAMS_FILE = OUT_DIR + "/params.json"
INSTRUCTION_COPY = OUT_DIR + "/instruction.md"
RESULTS_FILE = OUT_DIR + "/results.json"
HERE = pathlib.Path(__file__).resolve().parent
# seconds one preparation command may run
PREP_TIMEOUT_SEC = 600
# the agent is sent back to fix gate findings at most this many times
MAX_GATE_ROUNDS = 2
# and only with at least this much time left
MIN_TURN_SEC = 900
MAX_SUMMARY_CHARS = 6000
MAX_SCORING_CHARS = 3000
MAX_LISTED = 25

# An absolute path, or a relative one with at least one folder
# (output/solution.py), ending in a file extension.
_PATH = re.compile(
    r"(?<![\w/.\-:])(/?(?:[\w.\-]+/)+[\w.\-]+\.[A-Za-z][A-Za-z0-9]{0,4}|"
    r"/[\w.\-]+\.[A-Za-z][A-Za-z0-9]{0,4})(?![\w/])"
)
# Standalone filename without a folder (e.g. report.xlsx), matched only next to
# a write verb and restricted to known file extensions.
_BARE_FILE = re.compile(
    r"(?<![\w/.\-:@])([A-Za-z0-9][\w.\-]*\.([A-Za-z][A-Za-z0-9]{1,5}))(?![\w/])"
)
_BARE_EXTS = frozenset((
    "md", "txt", "pdf", "docx", "doc", "rtf", "odt", "tex", "html", "htm",
    "xlsx", "xls", "xlsm", "csv", "tsv", "ods", "pptx", "ppt", "odp",
    "json", "jsonl", "yaml", "yml", "xml", "toml", "ini", "sql", "db",
    "sqlite", "zip", "tar", "gz", "tgz", "py", "sh", "js", "ts", "cpp",
    "ipynb", "dxf", "dwg", "ifc", "step", "stp", "iges", "igs", "stl", "obj",
    "vtk", "vtu", "msh", "inp", "fds", "png", "jpg", "jpeg", "svg", "tif",
    "tiff", "webp", "gif", "bmp", "eps", "eml", "msg",
))
_BARE_VERB_MAX_GAP = 120
_WRITE = re.compile(
    r"\b(?:write|save|deliver|output|produce|submit|export|create|store|"
    r"place)\w*\b",
    re.IGNORECASE,
)
_SCORING = re.compile(
    r"\b(?:scor(?:e|es|ed|ing)|graded?|grading|credit|penalt\w+|"
    r"penali[sz]ed|void(?:ed)?|zero(?:es|ed)?|partial|wrong row|neutral|"
    r"precision|counts? only|judged)\b",
    re.IGNORECASE,
)


def enabled(env: dict[str, str] | None = None) -> frozenset[str]:
  """Returns the mechanisms switched on by `PLE_MECHS`.

  Args:
    env: Environment to read; defaults to `os.environ`.

  Raises:
    ValueError: If a name is not a mechanism, so that a misspelt ablation
      setting cannot silently run something else.
  """
  raw = (os.environ if env is None else env).get("PLE_MECHS", DEFAULT_MECHS)
  names = {name.strip().lower() for name in raw.split(",") if name.strip()}
  if "all" in names:
    return frozenset(MECHS)
  names.discard("none")
  unknown = sorted(names - set(MECHS))
  if unknown:
    raise ValueError(
        f"PLE_MECHS: unknown mechanism(s) {', '.join(unknown)};"
        f" choose from {', '.join(MECHS)}, all, none"
    )
  return frozenset(names)


_SENTENCE_END = re.compile(r"(?<!\be\.g)(?<!\bi\.e)(?<!\betc)\.(?:\s)|\n\s*\n", re.I)
# Words between the verb and the path that make the path an input
# ("write a note based on /data/loads.csv").
_INPUT_LEAD = re.compile(
    r"\b(?:from|using|based on|according to|per|see|read|given in|listed in|"
    r"provided in|found in|described in|in accordance with)\b",
    re.IGNORECASE,
)
_OPTIONAL = re.compile(r"\b(?:optional(?:ly)?|you may|if you wish|may also)\b",
                       re.IGNORECASE)
# A heading or label line that introduces a list of outputs.
_OUTPUT_HEADING = re.compile(
    r"^\s*(?:#+\s*)?(?:\*\*)?[^\n]{0,60}\b(?:deliverables?|outputs?|"
    r"submissions?|submit|files? to (?:produce|write|deliver))\b[^\n]{0,60}$",
    re.IGNORECASE | re.MULTILINE,
)
_HEADING_LINE = re.compile(r"^\s*(?:#+\s|\*\*[^*\n]+\*\*\s*:?\s*$|[^\n]{1,80}:\s*$)",
                           re.MULTILINE)


def _under_output_heading(instruction: str, pos: int) -> bool:
  """Says whether the nearest heading or label above `pos` names outputs."""
  above = instruction[max(0, pos - 2000) : pos]
  headings = list(_HEADING_LINE.finditer(above))
  if not headings:
    return False
  line = above[headings[-1].start() :].split("\n", 1)[0]
  return bool(_OUTPUT_HEADING.search(line))


def deliverable_paths(instruction: str, workdir: str = "") -> list[str]:
  """Returns the absolute file paths the instruction asks to be written.

  A path counts when the same sentence, before the path, has a verb such as
  write, save or deliver and no input word ("from", "based on") sits between
  that verb and the path, or when the path is listed under a heading such as
  "Deliverables" or "Outputs:". Bare filenames without a folder (such as
  "report.xlsx") count only when `workdir` is a non-root folder and a write
  verb sits nearby in the same sentence.
  """
  found: list[str] = []
  relative: list[str] = []
  path_spans: list[tuple[int, int]] = []
  for match in _PATH.finditer(instruction):
    path_spans.append((match.start(), match.end()))
    path = match.group(1)
    bucket = found
    if not path.startswith("/"):
      if not workdir or workdir == "/" or path.startswith("../"):
        continue  # a relative path needs the task folder to be checked
      path = posixpath.normpath(posixpath.join(workdir, path))
      bucket = relative
    if path in bucket:
      continue
    before = instruction[max(0, match.start() - 300) : match.start()]
    ends = list(_SENTENCE_END.finditer(before))
    sentence = before[ends[-1].end() :] if ends else before
    line = instruction[instruction.rfind("\n", 0, match.start()) + 1 : match.start()]
    if _OPTIONAL.search(sentence) or _OPTIONAL.search(line):
      continue  # an optional side file must not be required by the gate
    verbs = list(_WRITE.finditer(sentence))
    if verbs and not _INPUT_LEAD.search(sentence[verbs[-1].end() :]):
      bucket.append(path)
    elif _under_output_heading(instruction, match.start()):
      bucket.append(path)
  if workdir and workdir != "/":
    for match in _BARE_FILE.finditer(instruction):
      if any(s <= match.start() and match.end() <= e for s, e in path_spans):
        continue
      name = match.group(1)
      ext = match.group(2).lower()
      if ext not in _BARE_EXTS:
        continue
      stem = name[: -(len(ext) + 1)]
      if stem.endswith(".") or not re.search(r"[A-Za-z]", stem):
        continue
      path = posixpath.normpath(posixpath.join(workdir, name))
      if path in relative or path in found:
        continue
      before = instruction[max(0, match.start() - 300) : match.start()]
      ends = list(_SENTENCE_END.finditer(before))
      sentence = before[ends[-1].end() :] if ends else before
      line = instruction[instruction.rfind("\n", 0, match.start()) + 1 : match.start()]
      if _OPTIONAL.search(sentence) or _OPTIONAL.search(line):
        continue
      verbs = list(_WRITE.finditer(sentence))
      if (
          verbs
          and len(sentence) - verbs[-1].end() <= _BARE_VERB_MAX_GAP
          and not _INPUT_LEAD.search(sentence[verbs[-1].end() :])
      ):
        relative.append(path)
  # Absolute paths are exact. Relative ones are used only when there are none:
  # the task folder may not be where they are rooted, and a deliverable that
  # does not exist would block the gate for nothing.
  return found or relative


def scoring_statements(instruction: str, limit: int = MAX_SCORING_CHARS) -> str:
  """Returns the instruction's paragraphs that talk about scoring, verbatim."""
  kept = [
      block.strip()
      for block in re.split(r"\n\s*\n", instruction)
      if _SCORING.search(block)
  ]
  text = "\n\n".join(kept)
  if len(text) > limit:
    text = text[:limit].rstrip() + "\n[...]"
  return text


def _quote_block(text: str) -> str:
  return "\n".join("> " + line if line else ">" for line in text.splitlines())


BASIC_RULES = (
    "- In helper modules, put `print` calls under"
    ' `if __name__ == "__main__":` so importing a module produces no'
    " output.\n"
    "- Modify existing files with `edit_file`; do not rewrite a large file"
    " from scratch.\n"
    "- Write Python scripts to files (e.g. via a heredoc) and run them,"
    " rather than passing multi-line code or nested quotes to"
    " `python3 -c`.\n"
    "- If the task asks questions, open the deliverable with a"
    " direct-answer table: one row per question, one plain-language"
    " conclusion, no hedging.\n"
    "- If the specification gives a verbatim output format, emit one entry"
    " per line as specified, with no markdown decoration."
)


def protocol(
    mechs: frozenset[str],
    summary: str = "",
    deliverables: list[str] | None = None,
    minutes: int | None = None,
) -> str:
  """Builds the working protocol appended to the task instruction."""
  basics = BASIC_RULES
  if "evfix" in mechs:
    basics = basics.replace(
        "If the task asks questions,",
        "A specified format always takes priority over the answer table."
        " Only if compatible and the task asks questions,")
  if mechs == frozenset({"basics"}):
    return basics
  kit, out = KIT_DIR, OUT_DIR
  parts = [
      "# Working protocol (added by the harness; the task statement above"
      " always takes precedence)\n\n"
      f"Helper scripts are in `{kit}` in the task container (python3,"
      f" standard library only). They write to `{out}`, which is not part of"
      " any deliverable.\n\n"
      + basics
  ]
  if "prep" in mechs and summary:
    parts.append(
        "## Already prepared for you\n\n"
        f"{summary.strip()}\n\n"
        f"The full inventory is `{out}/inventory.md`. Files it flags as"
        " superseded, archived or draft may not govern: decide which revision"
        " governs before you rely on a document."
    )
  if "scoring" in mechs:
    parts.append(
        "## First: write down how this task is scored\n\n"
        "Before you design or draft anything, read the task statement (and"
        f" any brief it points to) and write `{out}/scoring_notes.md`: a short"
        " list, quoting the task's own words, of\n"
        "- every file to deliver: exact path, name, format, and what must be"
        " in it;\n"
        "- how the result is scored and what earns partial credit;\n"
        "- what makes part of the score zero or void (a missed hard limit, a"
        " missing or unreadable file, a wrong entry, an exceeded count);\n"
        "- what is explicitly not penalised, so that doing more of it is"
        " safe;\n"
        "- whether a record you produce (a register, log or schedule of what"
        " you applied) is itself scored, what makes one of its entries count,"
        " and any limit on their number;\n"
        "- every case the work must hold for: scenarios, load cases or"
        " combinations, operating modes, alternatives, directions. A design"
        " that fails any one of them usually fails as a whole;\n"
        "- what the task says is out of scope.\n"
        "If the task does not say how it is scored, write that, and list"
        " instead what the reader has to decide and every point the task asks"
        " you to address.\n\n"
        "Re-read these notes before each major decision and before you"
        " finish. Where two readings of a rule are both plausible and"
        " satisfying both costs little, satisfy both and say so in the"
        " deliverable."
    )
  if "ledger" in mechs:
    parts.append(
        "## Keep a requirement ledger\n\n"
        "List every requirement, limit and deliverable, one JSON object per"
        " line, in a file of your own, and add the rows with"
        f" `python3 {kit}/reqs.py load ROWS.jsonl` (repeat as you find more)."
        " Fields: `kind` (`hard` = a miss fails the work, `soft`,"
        " `deliverable`, `info`), `text`, `source` (the file's path as the"
        ' inventory shows it, "instruction", or `app:NAME` for a value read'
        " from one of the task's own apps or tools), `clause` (section, table or"
        " note number), `value`, `units`, `items` (what it binds), and `path`"
        " for a deliverable row. On a deliverable row, list in `contains`"
        " (`;`-separated) every section, sheet, table, column or layer the"
        " documents require it to hold, worded as they word it; the gate"
        " looks for each one (`package.zip!file` names a file in an"
        " archive).\n"
        "- Cite only the revision that governs: never a superseded one, never"
        " a document about another project.\n"
        "- Register every requirement, not only the ones your design is"
        " sized by: each limit, each required check, each required item of"
        " content, from the task statement and from every governing"
        " document. One row per requirement; a clause holding several"
        " requirements gets several rows.\n"
        f"- Run `python3 {kit}/reqs.py check`. It verifies every cited file,"
        " clause and number against the documents and lists what no row"
        " records yet: current documents no row cites (drawings, schedules"
        " and catalogues state requirements in their notes and tables too),"
        " numbered clauses with requirement wording, and the requirement"
        " lines of the task statement and of each document you cite. Go"
        " through the whole list: add a row for each item that"
        " applies to this task; for one that does not, record that you read"
        f' it with `python3 {kit}/reqs.py skip --source SOURCE --why "..."'
        " ITEM ...` (ITEM `document` sets a whole document aside). Repeat"
        " until the list is empty; the gate holds on items left open.\n"
        "- If the task asks you to deliver a register, log or matrix of the"
        " requirements you applied, build it from the ledger"
        f" (`python3 {kit}/reqs.py export --csv FILE --columns ... --verified`"
        " writes the verified rows), in the columns the task specifies, so"
        " that nothing you relied on is left out. When your scoring notes say"
        " extra genuine entries are not penalised, include every verified row"
        " up to any stated limit.\n"
        "- Record each check as you make it:"
        f' `python3 {kit}/reqs.py set R012 --status met --evidence "..."`.'
        " Mark a hard row met only after re-computing or re-reading the"
        " evidence from the files on disk."
    )
  if "early" in mechs:
    when = (
        f"within about {max(10, minutes // 3)} minutes"
        if minutes
        else "early, well before half of your time is gone"
    )
    parts.append(
        "## Never end with nothing delivered\n\n"
        f"- Have a complete version of every deliverable on disk {when}, at"
        " the exact path and in the exact format asked, even if it is rough."
        " Then improve it in place; what is on disk when time runs out is"
        " what counts.\n"
        "- Run anything that may take more than a few minutes in the"
        " background (`nohup ... > log 2>&1 &`) and poll its log, so one long"
        " command can never use up the session.\n"
        "- When the task offers its own apps or services through tools, use"
        " those tools for them; do not go around them to the services behind"
        " them.\n"
        "- Always end with a final message: what you delivered and where, the"
        " key results, and your assumptions."
    )
  if "conservative" in mechs:
    parts.append(
        "## Comply first, optimise second\n\n"
        "- First reach a version that meets every hard requirement, then"
        " improve cost or performance. Never give up a hard requirement for"
        " a better objective: when a hard miss cancels the objective credit,"
        " a cheaper design that misses one limit is worth less than a"
        " compliant one.\n"
        "- Keep a margin on every hard limit (do not design to 100.0% of a"
        " capacity or exactly to a minimum); rounding and a checker's"
        " re-analysis can differ slightly from yours.\n"
        "- Where a rule can be read two ways and you cannot settle it from"
        " the documents, satisfy the stricter reading if the extra cost is"
        " small, and record the choice. If you notice that your design"
        " passes only under one reading, change the design.\n"
        "- Before you overwrite a compliant deliverable with an improved one,"
        " check every hard requirement again on the new version."
    )
  if "rules" in mechs:
    parts.append(
        "## General engineering working rules\n\n"
        "- Units: write the unit next to every number, convert explicitly,"
        " and check each formula's units before you trust its result. Follow"
        " the unit system and the sign convention the task documents use.\n"
        "- Sources: cite document, revision and clause for every criterion."
        " When documents disagree, find out which one governs (later"
        " revision, order of precedence, an authority's letter) and state the"
        " conflict and how you resolved it.\n"
        "- Numbers you report must be recomputed from the final design, by"
        " script, after the last change; never carry a value over from an"
        " earlier iteration.\n"
        "- If the documents give a verification example or a required"
        " method, reproduce the example first, then use exactly that"
        " method.\n"
        "- Spreadsheets: keep live formulas where the task wants them and"
        " make sure computed values are stored too; no error cells; use the"
        " sheet and column names given, in the given order.\n"
        "- Drawings and models: use the layers, names, coordinate system and"
        " units specified; re-open the file after writing it and check that"
        " the entities are there.\n"
        "- Reports and memos: answer the question asked in the first lines,"
        " then give the basis; state every key number with its source; say"
        " plainly what is outside your scope or could not be confirmed.\n"
        "- Use the templates the task provides rather than a layout of your"
        " own."
    )
  if "modelcheck" in mechs:
    # 11/26 failure analysis: in all 16 wind runs the reported reactions
    # disagreed with the re-analysis of the agent's own design, from two model
    # errors any of these checks catches (supports resisting a direction their
    # element cannot, and about a quarter of the applied load missing).
    parts.append(
        "## Check every analysis model before you trust it\n\n"
        "Before you report any number from a model you built (a frame, a"
        " finite-element mesh, a network, a load path), write a short script"
        " that checks it, run it, and fix the model until every check passes:\n"
        "- Equilibrium: for every load case, the reactions balance the applied"
        " load in each direction (and the moment about one point); print both"
        " sums and the difference.\n"
        "- Supports: each spring or support restrains only the directions the"
        " element it stands for can resist. For a load along one axis, the"
        " supports that resist only the other axis must carry next to nothing;"
        " print them.\n"
        "- Known answers: a symmetric case gives symmetric results; one simple"
        " case (a single load, a uniform load) matches a hand calculation;"
        " a worked example in the documents is reproduced.\n"
        "- Every number in the deliverables comes from the checked model's"
        " output, written by the same script, not typed in by hand.\n"
        "Keep the check script and its output with your working files."
    )
  if "method" in mechs:
    # 11/27 failure analysis: with modelcheck the agent's reactions balanced
    # but were still distributed differently from the re-analysis; it had named
    # the required procedure yet left no sign of reproducing the published
    # example, so its model was never shown to be that procedure.
    parts.append(
        "## Use the prescribed method, proven on its example\n\n"
        "When the documents prescribe how a result is computed, the checker"
        " recomputes it that way from your design; a different method gives"
        " different numbers even when it balances.\n"
        f"- Run `python3 {kit}/method.py find`. It lists the lines of the"
        " current documents that prescribe a procedure, model, element,"
        " support or boundary condition, stiffness basis, load application,"
        " mesh or convergence rule, and those that publish a verification or"
        " worked example. Read each hit in its document.\n"
        "- Implement the procedure step by step exactly as written: each"
        " modelling input comes from where the procedure says, computed by the"
        " formula it gives from the design you chose, and is recomputed when"
        " the design changes. Do not substitute a simpler or a more refined"
        " method.\n"
        "- Run each published example through the same code path as the"
        " design, before you use that code for the design. Compare every"
        " published output; when one differs beyond the stated tolerance"
        " (else 1%), find the prescribed step you do"
        " differently and fix it. Never tune a factor to force a match.\n"
        f"- Record it in `{out}/method_check.json`:"
        ' `{"procedure": [{"source": "...", "clause": "...", "prescribes":'
        ' "...", "implemented_in": "script.py:function"}], "examples":'
        ' [{"source": "...", "clause": "...", "quantity": "...", "published":'
        ' 0, "yours": 0, "tolerance_pct": 1}], "example_script":'
        ' "script.py"}` (if no example is published, `"no_example": "why"`),'
        " generated by the script that ran the example, and run"
        f" `python3 {kit}/method.py check` until it passes. One row per"
        " published value that `find` lists (element counts, totals,"
        " reactions, peak shears and forces, displacements): totals that"
        " balance prove nothing about the method. `example_script` must be a"
        " file named in implemented_in, so the example runs through the code"
        " that computes the deliverable.\n"
        "- Load directions: for loads on the faces of a plan outline, add"
        ' `"load_directions": {"footprint": [[x, y], ...], "faces":'
        ' [{"face": "...", "p0": [x, y], "p1": [x, y], "applied": [dx, dy],'
        ' "convention": "inward"}]}` to the same file, written by the script'
        " from the load vectors it actually applies (the force direction for a"
        " positive load), with the convention the documents give (inward or"
        " outward). `check` steps from each face's midpoint along `applied`"
        " and blocks when it lands on the wrong side of the footprint. A wall"
        " bounding a notch or courtyard faces the opposite way from the outer"
        " wall parallel to it, and an equilibrium check cannot catch a"
        " reversed load: the reactions balance whatever was applied. If no"
        ' load acts on a face of a plan outline, write `"no_load_directions":'
        ' "why"`.\n'
        "- Totals over several members (the reaction of a line, a storey"
        " shear, a group force) are the signed sum of the member values; when"
        " the documents ask for magnitudes, take the magnitude after summing,"
        " never sum magnitudes.\n"
        '- Add `"equilibrium": [{"case": "...", "direction": "X",'
        ' "applied": 0, "reactions": 0}]` to the same file, one row per'
        " load case and direction: the signed sum of the applied loads and the"
        " signed sum of the reported totals (each line or group with its sign,"
        " from the same output the deliverable's numbers come from). If no"
        ' result is a force balance, write `"no_equilibrium": "why"`.\n'
        "- Register the procedure clauses and the example as requirements,"
        " and show the example comparison table in the calculation"
        " deliverable."
    )
  if "trace" in mechs:
    # 12/06 failure analysis: the most common loss was a delivered register
    # that left out parameters the calculation had actually used. The check
    # goes from the scripts' inputs to the register, never to document text.
    parts.append(
        "## Trace every parameter into the register\n\n"
        "This applies only if the task asks you to deliver a requirements,"
        " constraints or assumptions register (any table that lists"
        " requirements with their sources). If it does not, skip this"
        " section.\n"
        "- Keep every constant, limit, factor, geometry override and load or"
        " combination rule your calculation scripts use in"
        f" `{PARAMS_FILE}`: a list of"
        ' `{"name": "...", "value": 0, "units": "...", "source": "...",'
        ' "clause": "..."}`. The scripts read these values from that file;'
        " none is hard-coded in a script.\n"
        "- `source` and `clause` name the document, and the clause, table or"
        " note in it, where you actually read the value in this workspace.\n"
        "- In the register, one row states one requirement with one value"
        " and cites that same document and clause. A clause that gives"
        " several values gets several rows.\n"
        f"- Before you finish, run `python3 {kit}/params.py check --params"
        f" {PARAMS_FILE} --register <register path>` (csv or xlsx;"
        " `package.zip!file` for a file inside an archive). It lists every"
        " parameter that no register row records with both its value and its"
        " source or clause. Fix every item it lists as missing (add the row,"
        " or correct the parameter) and run it again until none is left."
    )
  if "thrift" in mechs:
    parts.append(
        "## Keep the conversation small\n\n"
        "- Send long command output to a file and look at it with `grep`,"
        " `head` or `tail`; print only the lines you need.\n"
        "- Search the documents with `grep` (the text cache, if one was"
        " prepared) before opening a whole file, and read a document once:"
        f" write the facts you take from it into `{out}/state.md` as you go"
        " (key inputs, decisions, results, what is left to do) and consult"
        " that file instead of re-reading.\n"
        "- Put calculations in script files and re-run them, rather than"
        " retyping code in each command."
    )
  if "gate" in mechs:
    parts.append(
        "## One source for every number\n\n"
        "- Compute every result in script files, and have the same scripts"
        f" write `{RESULTS_FILE}`:\n"
        '  `{"values": [{"name": "...", "aliases": ["..."], "value": 0,'
        ' "units": "...", "case": "..."}], "cases": ["..."], "checks":'
        ' [{"case": "...", "check": "...", "demand": 0, "capacity": 0,'
        ' "limit": "max", "pass": true}]}`.\n'
        "  `values` are the numbers your deliverables report, named with the"
        " labels the deliverables use (other spellings as `aliases`).\n"
        "  `cases` are every scenario, load case or combination, mode or"
        " alternative the task defines (one entry if there is only one), and"
        " `checks` holds each hard limit checked in each case; a limit that"
        ' does not apply to a case is listed with `"applies": false`.\n'
        "- Write every deliverable from those script results, never by"
        " retyping a number, and regenerate all of them after the last"
        " design change, so that the same quantity is the same everywhere:"
        " in the calculation, the schedule, the drawing, the register and the"
        " summary.\n"
        "- The gate compares every number the deliverables write next to one"
        " of these names with the results file, and holds on a mismatch, on"
        " a failed check, on a case that was not checked for every"
        " limit, and when the results file is missing. It reads the files"
        " inside a zip deliverable too. Declare every reported quantity, not"
        " a few totals: a stale number left in a drawing or a table is what"
        " this check is for.\n\n"
        "## Before you finish\n\n"
        f"Run `{gate_command(mechs, deliverables or [], as_json=False)}`. It"
        " opens every deliverable again from disk and lists what still"
        " blocks. Fix what it reports and run it again. Then end with the"
        " summary the task asks for."
    )
  return "\n\n".join(parts)


def gate_command(
    mechs: frozenset[str], deliverables: list[str], as_json: bool = True
) -> str:
  """Returns the shell command that runs the gate in the task container."""
  args = ["python3", f"{KIT_DIR}/gate.py"]
  if "ledger" in mechs:
    args.append("--ledger")
  if "scoring" in mechs:
    args.append("--notes")
  args.append("--results")
  if "method" in mechs:
    args.append("--method")
  for path in deliverables:
    args += ["--deliverable", path]
  if as_json:
    args.append("--json")
  return " ".join(shlex.quote(arg) for arg in args)


def kickoff(
    instruction: str,
    mechs: frozenset[str],
    summary: str = "",
    deliverables: list[str] | None = None,
    minutes: int | None = None,
) -> str:
  """Builds the first prompt: the instruction, then the working protocol."""
  mechs = mechs - {"meter", "loopguard"}
  if not mechs:
    return instruction
  return (
      instruction.rstrip()
      + "\n\n---\n\n"
      + protocol(mechs, summary, deliverables, minutes)
  )


def review_prompt(
    instruction: str,
    mechs: frozenset[str],
    deliverables: list[str],
    minutes: int | None,
) -> str:
  """Builds the prompt for the independent reviewer (a fresh conversation)."""
  lines = [
      "You are an independent checking engineer. Another engineer has worked"
      " the task below and left the deliverables on disk in the task"
      " container. You have not seen their reasoning, and you must not trust"
      " their summary: work only from the task statement, the task documents"
      " and the files on disk.",
      "",
      "Do NOT change, move or delete any deliverable or any task file. Your"
      f" only output is the file `{REVIEW_FILE}`.",
      "",
      "Look, in this order, for what would change the result:",
      "1. Requirements that were missed. Read the task statement and the"
      " governing documents for requirements, limits and requested content"
      " that the deliverables do not address, or that a required register or"
      " list of applied requirements leaves out.",
  ]
  if "ledger" in mechs:
    lines.append(
        f"   `python3 {KIT_DIR}/reqs.py check` lists numbered clauses with"
        " requirement wording that the requirement ledger does not cite, and"
        " ledger rows whose file, clause or number could not be confirmed;"
        f" `python3 {KIT_DIR}/reqs.py list` shows the ledger."
    )
  lines += [
      "2. Wrong sources: a superseded revision, a document about another"
      " project, or a clause or number that is not in the cited document.",
      "3. Hard limits: pick the few checks that decide pass or fail and"
      " recompute them yourself from the deliverable files, independently."
      " Do this for every case the task defines (scenarios, load cases or"
      " combinations, modes, alternatives), not only the one that looks"
      " governing. Flag every limit that is missed, met with no margin, or"
      " met only under one reading of an ambiguous rule.",
      "4. Reported values that do not match what you recompute from the"
      " final files, the same quantity written with different values in"
      " two places (calculation, schedule, drawing, register, summary), and"
      " deliverables that are missing, misnamed, in the wrong format or"
      " incomplete against what the task asks for.",
      "",
      "How to check:",
      "- Do not import or run the engineer's scripts: an error in them would"
      " repeat in your check. Write a short script of your own for each"
      " formula you need, from the documents, and take only the inputs and"
      " the reported results from the deliverable files.",
      "- Before you recompute a hard limit, list every scenario, stage and"
      " state the task defines (load cases, construction or operating"
      " stages, modes, alternatives), and write next to each one which"
      " equipment, conditions and rule branches apply in it. Then recompute"
      " the limit in each one, with the rules of that one.",
      "- For every value, range or limit a deliverable states with a"
      " citation, open the cited clause: the value must be the same, and a"
      " range must lie within the range the clause gives.",
      "- The same identifier (an equipment tag, a drawing or sheet number, a"
      " stage, a member or node name) must have identical attributes in"
      " every file it appears in. Compare them one by one and report each"
      " difference.",
      "",
      f"Write `{REVIEW_FILE}` with two headings, `## MUST FIX` (would fail a"
      " hard requirement, void a deliverable, or leave a requested item"
      " out) and `## SHOULD FIX`. One bullet per finding: what is wrong,"
      " the evidence (file, clause, the numbers you got), and the fix. If"
      " you find nothing under a heading, write `none`. Report only what you"
      " verified; do not pad the list.",
  ]
  if "evfix" in mechs:
    lines[-1] = (
        f"Write {REVIEW_FILE} with ## MUST FIX and ## SHOULD FIX headings."
        " Check each finding against the original source. Under MUST FIX list"
        " only explicit contradictions with the source, physics or units."
        " For each give Evidence (filename, page or table number and exact"
        " quotation, or a reproducible physical law or unit calculation),"
        " Before (location and value), After (minimal proposed correction)."
        " Use one line per correction exactly as follows:\n"
        "- Evidence: ... | Before: ... | After: ...\n"
        "Put all unproven doubts under SHOULD FIX as observations only."
        " Write none for empty sections. Do not change any deliverable.")
  if deliverables:
    lines += ["", "Deliverable paths named by the task: " + ", ".join(deliverables)]
  if minutes is not None:
    lines += [
        "",
        f"You have about {minutes} minutes. Write the file early and extend"
        " it as you go.",
    ]
  lines += ["", "---", "", "The task statement given to the engineer:", "", instruction.rstrip()]
  return "\n".join(lines)


# Share of the time left that the first turn always keeps, however much the
# later checks would like to reserve.
MIN_FIRST_SHARE = 0.6


def first_turn_budget(left: float | None, mechs: frozenset[str]) -> int | None:
  """Caps the first turn so the gate still gets its time.

  Without a cap the agent may work until just before the deadline, and the
  check that follows is skipped on exactly the long tasks it matters for.
  The cap keeps one fix turn for the gate, but never takes more than 40% of
  the time from the first turn. Nothing is kept back for the review: it runs
  only when the first pass ends with more than half of the time left (see
  `review_due`), so a first turn that reaches a cap is never reviewed anyway.
  """
  if left is None:
    return None
  reserve = MIN_TURN_SEC if "gate" in mechs else 0
  if not reserve:
    return None
  return int(max(left * MIN_FIRST_SHARE, left - reserve))


def review_due(left: float | None, total: float | None) -> bool:
  """Says whether the independent review runs after the first pass.

  Args:
    left: Seconds left now, when the first pass (and its gate) has ended.
    total: Seconds that were left when the run started.

  Returns:
    True when more than `REVIEW_MIN_LEFT_SHARE` of the run's time is still
    left and at least `MIN_REVIEW_SEC`. Without a deadline the review runs;
    when only the starting time is unknown, the minimum alone decides.
  """
  if left is None:
    return True
  if left < MIN_REVIEW_SEC:
    return False
  return total is None or left > REVIEW_MIN_LEFT_SHARE * total


# The first-version checkpoint: this share of the time left, but at least
# EARLY_MIN_SEC and never more than EARLY_MAX_SEC.
EARLY_SHARE = 0.25
EARLY_MIN_SEC = 1200
EARLY_MAX_SEC = 5400
CARRY_ON = ("The harness paused you for a progress check; your deliverables are"
            " on disk. Continue where you left off.")


def early_checkpoint(left: float | None, budget: int | None,
                     mechs: frozenset[str], deliverables: list[str]) -> int | None:
  """Seconds into the first turn at which the deliverables are checked.

  None when there is no checkpoint: the early mechanism is off, no deliverable
  path is known, the time is unknown, or the turn is too short to split.
  """
  if "early" not in mechs or not deliverables or left is None:
    return None
  limit = budget if budget is not None else left
  point = int(min(EARLY_MAX_SEC, max(EARLY_MIN_SEC, left * EARLY_SHARE)))
  if point >= limit - 600:
    return None
  return point


def early_push(missing: list[str], minutes_left: int | None) -> str:
  """Tells the agent to put a complete first version on disk now."""
  lines = [
      "Progress check by the harness: these deliverables are not on disk yet:",
      *(f"- `{path}`" for path in missing),
      "",
      "Write a complete first version of each now, at exactly that path and in"
      " the requested format, using what you have worked out so far: a rough"
      " but complete deliverable scores, a missing one scores nothing. Run it"
      " or open it once to make sure it is valid. Then keep improving it in"
      " place with the time that is left.",
  ]
  if minutes_left is not None:
    lines += ["", f"You have about {minutes_left} minutes left."]
  return "\n".join(lines)


_NOTHING = re.compile(
    r"^[\s\-*>`_]*(?:none|nothing|n/?a|no (?:findings|issues))\b[\s.`_]*$",
    re.I)


def review_has_findings(text: str) -> bool:
  """Says whether a review file asks for any change.

  A file whose MUST FIX and SHOULD FIX sections hold only `none` (or nothing)
  asks for none, so the agent is not sent back for another turn. Text outside
  the two headings (a title before them is ignored), or a file without them,
  counts as findings.
  """
  sections = re.split(r"(?im)^\s*#+\s*(?:must|should)\s+fix\b.*$", text)
  if len(sections) < 2:
    return bool(text.strip())
  for body in sections[1:]:
    for line in body.splitlines():
      if line.strip() and not _NOTHING.match(line):
        return True
  return False


def fresh_fix_prompt(
    feedback_text: str,
    instruction: str,
    mechs: frozenset[str],
    deliverables: list[str],
) -> str:
  """Wraps the review findings for a conversation that starts with no history.

  It gets the task and the working protocol again, and is told where the
  earlier work is, so that it continues it instead of starting over.
  """
  notes = [
      "You are continuing a task another session has already worked on. Its"
      " deliverables are on disk"
      + (" (" + ", ".join(deliverables) + ")" if deliverables else "")
      + f", and its working files are in {OUT_DIR}: the scoring notes, the"
      " requirement ledger, the results file and the scripts it wrote. Read"
      " those first and keep what is correct; do not start over."
      + ("" if "evfix" in mechs else
         " Change a result by fixing the script that makes it and running it"
         " again, then regenerate every deliverable that reports it."),
      "",
      feedback_text,
      "",
      "---",
      "",
      kickoff(instruction, mechs, "", deliverables),
  ]
  return "\n".join(notes)


def review_feedback(
    findings: str,
    mechs: frozenset[str],
    deliverables: list[str],
    minutes_left: int | None,
) -> str:
  """Builds the prompt that hands the reviewer's findings to the agent."""
  lines = [
      "An independent checking engineer went through your deliverables on"
      " disk against the task documents. Their findings are below. For each"
      " MUST FIX item: check it against the documents and the files, fix it"
      " if it is real, and if it is not, note in one line why. Take the"
      " SHOULD FIX items that are cheap. After each change, check the hard"
      " requirements again.",
  ]
  if "evfix" in mechs:
    lines[0] = (
        "Recheck each MUST FIX against the original documents. Only fix"
        " explicit contradictions with the source, physics or units."
        " Make local edits only, never rewrite a whole deliverable."
        f" For each actual correction update {REVIEW_FILE} with Evidence"
        " (filename, page or table number and exact quotation, or the"
        " physical law or unit calculation), Before and After."
        " List doubts without evidence only. Do not act on SHOULD FIX."
        " Preserve existing doubts in review.md. Recheck affected requirements."
        " Specified formats take priority"
        " over any direct-answer table.")
  if "gate" in mechs:
    lines.append(
        f"Then run `{gate_command(mechs, deliverables, as_json=False)}` and"
        " finish again with your complete final summary."
        " It replaces the earlier one, so repeat all of it with the corrected"
        " values, not only what changed."
    )
  else:
    lines.append("Then finish again with your complete final summary."
        " It replaces the earlier one, so repeat all of it with the corrected"
        " values, not only what changed.")
  lines += ["", "Findings:", _quote_block(findings.strip())]
  if minutes_left is not None:
    lines += ["", f"You have about {minutes_left} minutes left."]
  return "\n".join(lines)


def fallback_message(report: dict[str, Any] | None, deliverables: list[str]) -> str:
  """Builds a final message from what is on disk, for an agent that gave none."""
  lines = [
      "The agent stopped without a final message; this summary was written"
      " by the harness from the files on disk."
  ]
  items = (report or {}).get("deliverables") or []
  for item in items:
    lines.append(
        f"- {item.get('path')}: "
        + (
            f"present, {item.get('size')} bytes"
            if item.get("exists")
            else "not found"
        )
    )
  if not items and deliverables:
    lines.append("Deliverable paths named by the task: " + ", ".join(deliverables))
  for item in ((report or {}).get("blocking") or [])[:MAX_LISTED]:
    lines.append(f"- open issue: {item}")
  return "\n".join(lines)


def feedback(
    report: dict[str, Any],
    mechs: frozenset[str],
    deliverables: list[str],
    instruction: str,
    minutes_left: int | None,
) -> str:
  """Builds the prompt that sends the agent back after a failed gate."""
  lines = [
      "The harness opened your deliverables again from disk and the gate"
      " found problems. Fix every blocking item, run"
      f" `{gate_command(mechs, deliverables, as_json=False)}` yourself until"
      " it passes, then finish again with your complete final summary."
        " It replaces the earlier one, so repeat all of it with the corrected"
        " values, not only what changed.",
      "",
      "Blocking:",
  ]
  blocking = report.get("blocking") or []
  lines += [f"- {item}" for item in blocking[:MAX_LISTED]]
  if len(blocking) > MAX_LISTED:
    lines.append(f"- ... and {len(blocking) - MAX_LISTED} more")
  warnings = report.get("warnings") or []
  if warnings:
    lines += ["", "Warnings (fix the ones that are real):"]
    lines += [f"- {item}" for item in warnings[:MAX_LISTED]]
  statements = scoring_statements(instruction) if "scoring" in mechs else ""
  if statements:
    lines += [
        "",
        "For reference, what the task statement says about scoring:",
        _quote_block(statements),
    ]
  if minutes_left is not None:
    lines += ["", f"You have about {minutes_left} minutes left."]
  return "\n".join(lines)


class Flow:
  """Runs one task through preparation, the agent and the gate.

  Attributes:
    mechs: The mechanisms in effect; emptied if the scripts cannot be
      uploaded, in which case the task runs as the baseline.
    deliverables: Absolute paths the instruction asks to be written.
    reports: Every gate result, in order.
  """

  def __init__(
      self,
      session: Any,
      turn: Callable[..., Awaitable[None]],
      mechs: frozenset[str],
      kit_source: pathlib.Path | None = None,
  ):
    self.session = session
    self.turn = turn
    self.mechs = frozenset(mechs) - {"meter", "loopguard"}
    if "evfix" in self.mechs:
      self.mechs |= {"review"}
    self.kit_source = kit_source or HERE / "plekit"
    self.deliverables = deliverable_paths(
        session.instruction, getattr(session, "workdir", "") or "")
    self.reports: list[dict[str, Any]] = []
    # seconds left when the run started; the review trigger compares with it
    self.total: float | None = None
    # The conversation that answers the task. Each request resends the whole
    # conversation, so after a long first turn the fixes cost far more per
    # step than the work did (wind, 11/24: 141 steps of fixes used 25.4M
    # input tokens, 180k per step; review alone, 11/25: 65 steps used 23.9M,
    # 48% of the run). The fixes after the review start a fresh one that
    # reads the work back from disk.
    self.thread = MAIN_THREAD

  async def run(self) -> None:
    """Uploads the scripts, prepares, runs the agent and applies the gate."""
    if not self.mechs or self.mechs == frozenset({"basics"}):
      await self.turn(kickoff(self.session.instruction, self.mechs))
      return
    summary = ""
    self.total = self.session.time_left()
    if self.mechs and not await self.upload():
      self.mechs = frozenset()
    if "prep" in self.mechs:
      summary = await self.prepare()
    left = self.session.time_left()
    await self.session.log(
        f"flow: mechanisms {','.join(sorted(self.mechs)) or 'none'};"
        f" deliverables {len(self.deliverables)}; prep summary"
        f" {len(summary)} chars; {'?' if left is None else int(left)} s left"
    )
    budget = first_turn_budget(left, self.mechs)
    prompt = kickoff(
        self.session.instruction,
        self.mechs,
        summary,
        self.deliverables,
        None if left is None else int(left // 60),
    )
    checkpoint = early_checkpoint(left, budget, self.mechs, self.deliverables)
    if checkpoint is None:
      await self.turn(prompt, budget_sec=budget)
    else:
      await self.first_turn_with_checkpoint(prompt, left, budget, checkpoint)
    if "gate" in self.mechs:
      await self.gate_rounds(MAX_GATE_ROUNDS)
    if "review" in self.mechs and await self.review() and "gate" in self.mechs:
      await self.gate_rounds(1)
    if "early" in self.mechs and not (self.session.final_message or "").strip():
      self.session.final_message = fallback_message(
          self.reports[-1] if self.reports else None, self.deliverables
      )
      await self.session.log("flow: the agent gave no final message; wrote one")

  async def first_turn_with_checkpoint(
      self, prompt: str, left: float, budget: int | None, checkpoint: int
  ) -> None:
    """Runs the first turn in two parts with a deliverable check between them.

    Telling the agent to deliver early is not enough: on a hard task it keeps
    analysing until the time is gone and leaves nothing on disk (0 points). At
    the checkpoint the harness looks for the deliverables itself; if one is
    missing, the agent is told to write a complete first version now.
    """
    await self.turn(prompt, budget_sec=checkpoint)
    now = self.session.time_left()
    used = 0 if now is None else left - now
    rest = None if budget is None else int(budget - used)
    if rest is not None and rest < 120:
      return
    missing = await self.missing_deliverables()
    if missing:
      await self.session.log(
          f"flow: checkpoint after {int(used // 60)} min: {len(missing)}"
          " deliverable(s) not on disk yet; asking for a first version now"
      )
      await self.turn(
          early_push(missing, None if now is None else int(now // 60)),
          budget_sec=rest,
      )
    elif used >= checkpoint - 90:
      # the checkpoint cut the agent off mid-work; let it carry on
      await self.turn(CARRY_ON, budget_sec=rest)

  async def missing_deliverables(self) -> list[str]:
    """Returns the deliverable paths that are missing or empty on disk."""
    paths = " ".join(shlex.quote(p) for p in self.deliverables)
    try:
      result = await self.session.exec(
          f"for p in {paths}; do [ -s \"$p\" ] || echo \"MISSING $p\"; done",
          timeout_sec=60,
      )
    except Exception:  # pylint: disable=broad-exception-caught
      return []
    return [line[8:] for line in str(result.get("output") or "").splitlines()
            if line.startswith("MISSING ")]

  async def review(self) -> bool:
    """Runs the independent review and hands its findings to the agent.

    It runs only when the first pass ended early enough (`review_due`).

    Returns:
      True if the agent was sent back with findings.
    """
    left = self.session.time_left()
    if not review_due(left, self.total):
      await self.session.log(
          f"review: skipped, {int(left)} s are left of"
          f" {'?' if self.total is None else int(self.total)} (it needs more"
          f" than {REVIEW_MIN_LEFT_SHARE:.0%} of the run's time and"
          f" {MIN_REVIEW_SEC} s)"
      )
      return False
    budget = (
        MAX_REVIEW_SEC
        if left is None
        else int(min(MAX_REVIEW_SEC, left * REVIEW_SHARE))
    )
    # the reviewer's answer must not replace the agent's final message
    kept = self.session.final_message
    try:
      await self.session.exec(f"rm -f {REVIEW_FILE}")
      await self.turn(
          review_prompt(
              self.session.instruction,
              self.mechs,
              self.deliverables,
              budget // 60,
          ),
          thread="review",
          budget_sec=budget,
      )
      result = await self.session.exec(
          f"head -c {MAX_REVIEW_CHARS} {REVIEW_FILE} 2>/dev/null"
      )
      findings = str(result.get("output") or "").strip()
    except Exception as exc:  # pylint: disable=broad-exception-caught
      await self.session.log(f"review: failed ({exc})")
      findings = ""
    finally:
      self.session.final_message = kept
    if not findings:
      await self.session.log("review: no findings file was written")
      return False
    if "evfix" in self.mechs:
      must = re.search(r"(?ims)^##\s+MUST FIX[^\n]*\n(.*?)(?=^##\s|\Z)", findings)
      verified = [
          line for line in (must[1].splitlines() if must else [])
          if re.fullmatch(
              r"\s*[-*]\s*Evidence:\s*\S.*\|\s*Before:\s*\S.*\|\s*After:\s*\S.*",
              line, re.I)
      ]
      if not verified:
        await self.session.log("review: no complete Evidence / Before / After entries")
        return False
      findings = "## MUST FIX\n" + "\n".join(verified)
    if not review_has_findings(findings):
      await self.session.log("review: nothing to fix (none under both headings)")
      return False
    await self.session.log(f"review: {len(findings)} characters of findings")
    left = self.session.time_left()
    if left is not None and left < MIN_TURN_SEC:
      await self.session.log(
          f"review: findings not sent back, only {int(left)} s are left"
      )
      return False
    prompt = review_feedback(
        findings,
        self.mechs,
        self.deliverables,
        None if left is None else int(left // 60),
    )
    self.thread = FIX_THREAD
    prompt = fresh_fix_prompt(prompt, self.session.instruction, self.mechs,
                              self.deliverables)
    await self.session.log("review: fixes run in a fresh conversation")
    await self.turn(prompt, thread=self.thread)
    return True

  async def gate_rounds(self, fix_rounds: int) -> None:
    """Runs the gate, sending the agent back at most `fix_rounds` times."""
    for round_number in range(fix_rounds + 1):
      report = await self.gate()
      if report is None or report.get("ok"):
        return
      left = self.session.time_left()
      if round_number == fix_rounds:
        await self.session.log(
            f"gate: still blocking after {fix_rounds} fix round(s)"
        )
        return
      if left is not None and left < MIN_TURN_SEC:
        await self.session.log(
            f"gate: blocking, but only {int(left)} s are left; not sending"
            " the agent back"
        )
        return
      await self.turn(
          feedback(
              report,
              self.mechs,
              self.deliverables,
              self.session.instruction,
              None if left is None else int(left // 60),
          ),
          thread=self.thread,
      )

  async def upload(self) -> bool:
    """Copies the plekit scripts into the task container.

    Returns:
      False if anything failed; the task then runs without the mechanisms.
    """
    try:
      result = await self.session.exec(f"mkdir -p {KIT_DIR} {OUT_DIR}")
      if result.get("exit_code") != 0:
        raise RuntimeError(str(result.get("output"))[:200])
      for name in KIT_FILES:
        await self.session.write_file(
            f"{KIT_DIR}/{name}", (self.kit_source / name).read_bytes()
        )
      if "ledger" in self.mechs:
        # reqs.py check goes through the task statement like a document
        await self.session.write_file(
            INSTRUCTION_COPY, self.session.instruction.encode("utf-8"))
    except Exception as exc:  # pylint: disable=broad-exception-caught
      await self.session.log(
          f"flow: could not upload the helper scripts ({exc}); running"
          " without the mechanisms"
      )
      return False
    return True

  async def prepare(self) -> str:
    """Runs the probe, the inventory and the text extraction.

    Returns:
      A summary for the first prompt; empty if nothing useful was produced.
    """
    workdir = self.session.workdir
    if workdir in ("", "/"):
      await self.session.log(
          "prep: the task folder is the filesystem root; not scanning it"
      )
      return ""
    root = shlex.quote(workdir)
    # each script's report goes to a file first, so that a traceback or a
    # closed pipe never ends up in the prompt
    steps = tuple(
        (
            name,
            f"python3 {KIT_DIR}/{script} {args}--out {OUT_DIR}"
            f" > {OUT_DIR}/{report} 2> {OUT_DIR}/{script}.err;"
            f" head -c {size} {OUT_DIR}/{report}",
        )
        for name, script, args, report, size in (
            ("probe", "probe.py", "", "probe.md", 1500),
            ("inventory", "inventory.py", root + " ", "inventory.md", 3500),
            ("text cache", "extract.py", root + " ", "text_cache.md", 1500),
        )
    )
    pieces = []
    for name, command in steps:
      try:
        result = await self.session.exec(command, PREP_TIMEOUT_SEC)
      except Exception as exc:  # pylint: disable=broad-exception-caught
        await self.session.log(f"prep: {name} failed ({exc})")
        continue
      output = str(result.get("output") or "").strip()
      if result.get("timed_out") or result.get("exit_code") != 0 or not output:
        await self.session.log(
            f"prep: {name} gave nothing usable (exit"
            f" {result.get('exit_code')}, timed out:"
            f" {bool(result.get('timed_out'))})"
        )
        continue
      pieces.append(output)
    summary = "\n\n".join(pieces)
    if len(summary) > MAX_SUMMARY_CHARS:
      summary = summary[:MAX_SUMMARY_CHARS].rstrip() + "\n[...]"
    return summary

  async def gate(self) -> dict[str, Any] | None:
    """Runs the gate in the task container.

    Returns:
      The gate result, or None if the gate itself could not be run or read
      (a harness failure never sends the agent back).
    """
    if not self.deliverables and "ledger" not in self.mechs:
      # without a ledger the agent has nowhere to declare a deliverable
      await self.session.log(
          "gate: no deliverable path could be read from the instruction;"
          " skipped"
      )
      return None
    try:
      result = await self.session.exec(
          gate_command(self.mechs, self.deliverables), PREP_TIMEOUT_SEC
      )
      report = json.loads(str(result.get("output") or ""))
      if not isinstance(report, dict) or "ok" not in report:
        raise ValueError("not a gate result")
    except Exception as exc:  # pylint: disable=broad-exception-caught
      await self.session.log(f"gate: could not be run ({exc})")
      return None
    self.reports.append(report)
    await self.session.log(
        f"gate: {'pass' if report['ok'] else 'FAIL'},"
        f" {len(report.get('blocking') or [])} blocking,"
        f" {len(report.get('warnings') or [])} warning(s)"
    )
    return report
