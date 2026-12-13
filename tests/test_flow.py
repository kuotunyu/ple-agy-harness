import asyncio
import json
import unittest

import flow

INSTRUCTION = """You are working in `/work/site`. The documents are under `/work/site/` (read
`brief.md` there first); write your deliverable to `/work/site/output/package.zip`.

# Pump station upgrade

Size the pumps and the discharge main. See `/work/site/library/standard.pdf`.

## How it is graded

The package must be present and parseable. The cost credit is paid only when no
hard limit is missed:

    score = 0.4 * p + 0.6 * [h = 1] * O

A wrong row counts against the register; a genuine extra row is neutral.

## Working notes

Python 3 is installed. There is no network access.
"""
MEMO = ("Draft a memo for the reviewing engineer. Say whether the permit can "
        "issue. Save it as /work/Permit_Memo.docx. Then open one work package "
        "in the tracker.")
ALL = frozenset(flow.MECHS)
CORE = frozenset(("prep", "scoring", "ledger", "gate"))
ZIP = "/work/site/output/package.zip"
FINDINGS = "## MUST FIX\n- Clause 4.3 is not in the register.\n## SHOULD FIX\nnone"


def gate_report(ok, blocking=(), warnings=()):
  return json.dumps({"ok": ok, "blocking": list(blocking),
                     "warnings": list(warnings), "deliverables": [],
                     "ledger": None, "notes": True})


class FakeSession:
  """Stands in for taskbridge.Session: records calls, answers from a script."""

  def __init__(self, instruction=INSTRUCTION, workdir="/work/site", left=7200,
               gates=(), fail_upload=False, review="", answer="Done.",
               missing=(), turn_cost=0):
    self.instruction = instruction
    self.turn_cost = turn_cost  # seconds of the clock each turn uses up
    self.workdir = workdir
    self.left = left
    self.gates = list(gates)
    self.fail_upload = fail_upload
    self.review = review
    self.answer = answer
    self.missing = list(missing)
    self.final_message = ""
    self.commands, self.files, self.logs = [], {}, []

  def time_left(self):
    return self.left

  async def log(self, text):
    self.logs.append(text)

  async def write_file(self, path, data, append=False):
    if self.fail_upload:
      raise RuntimeError("disk full")
    self.files[path] = data
    return len(data)

  async def exec(self, command, timeout_sec=120):
    self.commands.append(command)
    output = ""
    if "gate.py" in command:
      output = self.gates.pop(0) if self.gates else gate_report(True)
    elif command.startswith("head") and "review.md" in command:
      output = self.review
    elif "probe.py" in command:
      output = "## Environment\npython 3.12"
    elif "inventory.py" in command:
      output = "## Inventory\n12 files"
    elif "MISSING" in command:
      output = "".join("MISSING %s\n" % p for p in self.missing)
    elif "extract.py" in command:
      output = "## Text cache: /tmp/plekit-out/text"
    return {"exit_code": 0, "output": output, "truncated": False,
            "timed_out": False}


def run_flow(session, mechs=CORE):
  prompts = []

  async def turn(prompt, thread="main", budget_sec=None):
    prompts.append(prompt)
    session.threads = getattr(session, "threads", []) + [(thread, budget_sec)]
    if session.left is not None:
      session.left -= session.turn_cost
    # like serve.py: the last answer becomes the final message
    session.final_message = (
        "reviewer's answer" if thread == "review" else session.answer)

  runner = flow.Flow(session, turn, mechs)
  asyncio.run(runner.run())
  return runner, prompts


class SettingsTest(unittest.TestCase):

  def test_enabled(self):
    # no PLE_MECHS: the submission default (12/13: basics)
    self.assertEqual(flow.enabled({}), frozenset({"basics"}))
    self.assertEqual(flow.enabled({"PLE_MECHS": ""}), frozenset())
    self.assertEqual(flow.enabled({"PLE_MECHS": " none "}), frozenset())
    self.assertEqual(flow.enabled({"PLE_MECHS": "all"}), ALL)
    self.assertEqual(flow.enabled({"PLE_MECHS": "Prep, gate,"}),
                     frozenset(("prep", "gate")))
    with self.assertRaises(ValueError):
      flow.enabled({"PLE_MECHS": "prep,gatee"})


class ReadingTheInstructionTest(unittest.TestCase):

  def test_deliverable_paths(self):
    self.assertEqual(flow.deliverable_paths(INSTRUCTION), [ZIP])
    self.assertEqual(flow.deliverable_paths(MEMO), ["/work/Permit_Memo.docx"])
    self.assertEqual(flow.deliverable_paths("Review /data/in.csv and reply."),
                     [])

  def test_deliverable_paths_in_harder_wording(self):
    paths = flow.deliverable_paths
    self.assertEqual(
        paths("Write a note based on /data/loads.csv and save it as"
              " /out/note.md."), ["/out/note.md"])
    self.assertEqual(paths("## Deliverables\n\n- /out/a.xlsx\n- /out/b.pdf\n"),
                     ["/out/a.xlsx", "/out/b.pdf"])
    self.assertEqual(paths("## Inputs\n\n- /data/x.pdf\n"), [])
    self.assertEqual(paths("Save the schedule (e.g. /out/s.csv) when done."),
                     ["/out/s.csv"])
    self.assertEqual(paths("Write the ratio 1/2.5 and L/360 into /out/x.md."),
                     ["/out/x.md"])
    # optional side files are not required
    self.assertEqual(
        paths("6. Log (optional side file)\nWrite /out/log.json too."), [])

  def test_relative_deliverables_need_the_task_folder(self):
    text = "Save the memo as Correspondence/Client/Memo.docx."
    self.assertEqual(flow.deliverable_paths(text), [])
    self.assertEqual(flow.deliverable_paths(text, "/app/files/p6"),
                     ["/app/files/p6/Correspondence/Client/Memo.docx"])
    # an absolute path wins; a relative mention of it is not a second file
    both = ("Write /filesystem/task/output/submission.zip. Put everything in"
            " output/submission.zip.")
    self.assertEqual(flow.deliverable_paths(both, "/filesystem"),
                     ["/filesystem/task/output/submission.zip"])

  def test_bare_filenames_next_to_write_verb(self):
    paths = flow.deliverable_paths
    self.assertEqual(
        paths("Save it as report.xlsx.", "/work/site"),
        ["/work/site/report.xlsx"],
    )
    self.assertEqual(
        paths("Write `summary.docx` and export calc-sheet.csv.", "/work/site"),
        ["/work/site/summary.docx", "/work/site/calc-sheet.csv"],
    )
    self.assertEqual(
        paths("Write a note based on data.csv and save it as report.xlsx.", "/work/site"),
        ["/work/site/report.xlsx"],
    )
    self.assertEqual(paths("Save it as report.xlsx."), [])
    self.assertEqual(paths("Save it as report.xlsx.", "/"), [])
    self.assertEqual(
        paths("Write /out/final.pdf and save it as final.pdf.", "/work/site"),
        ["/out/final.pdf"],
    )

  def test_bare_filename_false_positives_are_ignored(self):
    paths = flow.deliverable_paths
    for text in (
        "Save v1.2 of the design.",
        "Write version v2.0a.",
        "Write section 3.4.1 and clause 4.2.",
        "Write e.g. the summary, i.e. key loads, etc.",
        "Save Dr. Smith's U.S. a.m. note.",
        "Save to https://example.com or user@company.org.",
        "Create a model.fit script.",
        "Read report.xlsx and check summary.docx.",
        "Optionally save scratch.csv.",
    ):
      self.assertEqual(paths(text, "/work/site"), [], msg=text)

  def test_scoring_statements(self):
    text = flow.scoring_statements(INSTRUCTION)
    self.assertIn("score = 0.4 * p", text)
    self.assertIn("paid only when no\nhard limit is missed", text)
    self.assertIn("genuine extra row is neutral", text)
    self.assertNotIn("Pump station upgrade", text)
    self.assertNotIn("no network access", text)
    self.assertEqual(flow.scoring_statements(MEMO), "")
    self.assertTrue(
        flow.scoring_statements(INSTRUCTION, limit=40).endswith("[...]"))


class PromptTest(unittest.TestCase):

  def test_without_mechanisms_the_instruction_is_untouched(self):
    self.assertEqual(flow.kickoff(INSTRUCTION, frozenset()), INSTRUCTION)

  def test_kickoff_keeps_the_instruction_first_and_adds_enabled_parts(self):
    prompt = flow.kickoff(INSTRUCTION, ALL, "## Inventory\n12 files", [ZIP])
    self.assertTrue(prompt.startswith(INSTRUCTION.rstrip()))
    for wanted in ("# Working protocol", "## Already prepared for you",
                   "12 files", "scoring_notes.md", "reqs.py load",
                   "reqs.py check", "--verified",
                   "## Never end with nothing delivered",
                   "## Comply first, optimise second",
                   "## General engineering working rules",
                   "## Keep the conversation small",
                   "## Check every analysis model before you trust it",
                   "## Use the prescribed method, proven on its example",
                   "gate.py --ledger --notes --results --method --deliverable "
                   + ZIP):
      self.assertIn(wanted, prompt)
    only = flow.kickoff(INSTRUCTION, frozenset(("gate",)), "", [ZIP])
    self.assertIn("gate.py --results --deliverable " + ZIP, only)
    for unwanted in ("scoring_notes.md", "reqs.py", "Already prepared",
                     "--ledger", "--notes", "Never end", "Comply first",
                     "working rules", "conversation small", "analysis model",
                     "--method", "prescribed method"):
      self.assertNotIn(unwanted, only)
    method = flow.kickoff(INSTRUCTION, frozenset(("method",)))
    self.assertIn("## Use the prescribed method, proven on its example", method)
    self.assertIn("method.py find", method)
    self.assertIn("method.py check", method)
    self.assertIn("never sum magnitudes", method)
    self.assertIn('"equilibrium"', method)
    self.assertIn('"load_directions"', method)
    self.assertNotIn("Equilibrium", method)
    self.assertIn("--method", flow.gate_command(frozenset(("method", "gate")), [ZIP]))
    check = flow.kickoff(INSTRUCTION, frozenset(("modelcheck",)))
    self.assertIn("## Check every analysis model before you trust it", check)
    self.assertIn("Equilibrium", check)
    self.assertNotIn("working rules", check)

  def test_trace_block_is_added_only_with_the_mechanism(self):
    self.assertIn("trace", flow.MECHS)
    self.assertNotIn("trace", flow.enabled({}))  # not a default
    trace = flow.protocol(frozenset(("trace",)))
    block = trace.split("## Trace every parameter into the register")[1]
    for wanted in ("requirements, constraints or assumptions register",
                   "skip this section", "/tmp/plekit-out/params.json",
                   '"name"', '"value"', '"units"', '"source"', '"clause"',
                   "none is hard-coded", "one requirement with one value",
                   "python3 /tmp/plekit/params.py check --params"
                   " /tmp/plekit-out/params.json --register <register path>",
                   "Fix every item it lists as missing"):
      self.assertIn(wanted, block)
    self.assertLess(len(block.split()), 250)
    self.assertIn("params.py", flow.KIT_FILES)
    for mechs in (frozenset(), frozenset(("ledger", "gate", "review")),
                  ALL - {"trace"}):
      text = flow.protocol(mechs)
      self.assertNotIn("params.py", text)
      self.assertNotIn("params.json", text)
      self.assertNotIn("Trace every parameter", text)
    self.assertIn("Trace every parameter", flow.kickoff(INSTRUCTION, ALL))

  def test_universal_rules_appear_in_every_mode(self):
    expected = (
        'if __name__ == "__main__":',
        "edit_file",
        "python3 -c",
        "direct-answer table",
        "verbatim output format",
    )
    for mechs in (
        frozenset(("gate",)),
        frozenset(("prep",)),
        frozenset(("review",)),
        ALL,
    ):
      text = flow.protocol(mechs)
      for phrase in expected:
        self.assertIn(phrase, text)
    self.assertEqual(flow.kickoff(INSTRUCTION, frozenset()), INSTRUCTION)

  def test_review_prompt_tells_the_reviewer_how_to_check(self):
    prompt = flow.review_prompt(INSTRUCTION, frozenset(("review",)), [], 30)
    for wanted in (
        "Do not import or run the engineer's scripts",
        "Write a short script of your own",
        "list every scenario, stage and state the task defines",
        "which equipment, conditions and rule branches apply",
        "open the cited clause: the value must be the same",
        "a range must lie within the range the clause gives",
        "The same identifier",
        "identical attributes in every file it appears in"):
      self.assertIn(wanted, prompt)
    # the rules come before the output format and the task statement
    self.assertLess(prompt.index("How to check:"), prompt.index("## MUST FIX"))
    self.assertLess(prompt.index("## MUST FIX"),
                    prompt.index("# Pump station upgrade"))

  def test_early_states_when_the_first_version_is_due(self):
    early = frozenset(("early",))
    self.assertIn("within about 40 minutes",
                  flow.kickoff(INSTRUCTION, early, minutes=120))
    self.assertIn("within about 10 minutes",
                  flow.kickoff(INSTRUCTION, early, minutes=12))
    self.assertIn("well before half of your time",
                  flow.kickoff(INSTRUCTION, early))

  def test_review_prompt_and_feedback(self):
    prompt = flow.review_prompt(INSTRUCTION, ALL, [ZIP], 20)
    self.assertIn("independent checking engineer", prompt)
    self.assertIn("Do NOT change", prompt)
    self.assertIn("/tmp/plekit-out/review.md", prompt)
    self.assertIn("reqs.py check", prompt)
    self.assertIn("about 20 minutes", prompt)
    self.assertTrue(prompt.endswith(INSTRUCTION.rstrip()))
    self.assertNotIn("reqs.py", flow.review_prompt(
        INSTRUCTION, frozenset(("review",)), [], None))
    back = flow.review_feedback(FINDINGS, ALL, [ZIP], 30)
    self.assertIn("> - Clause 4.3 is not in the register.", back)
    self.assertIn("gate.py --ledger --notes", back)
    self.assertIn("about 30 minutes left", back)
    self.assertNotIn("gate.py", flow.review_feedback(
        FINDINGS, frozenset(("review",)), [], None))

  def test_fallback_message(self):
    report = {"deliverables": [
        {"path": ZIP, "exists": True, "size": 2048},
        {"path": "/work/log.md", "exists": False, "size": 0}],
              "blocking": ["deliverable /work/log.md: missing"]}
    text = flow.fallback_message(report, [ZIP])
    self.assertIn("written by the harness", text)
    self.assertIn("- " + ZIP + ": present, 2048 bytes", text)
    self.assertIn("- /work/log.md: not found", text)
    self.assertIn("- open issue: deliverable /work/log.md: missing", text)
    self.assertIn(ZIP, flow.fallback_message(None, [ZIP]))

  def test_protocol_names_no_task(self):
    text = flow.protocol(ALL, "", [])
    for word in ("pump", "diaphragm", "submission.zip", "constraint_register"):
      self.assertNotIn(word, text.lower())

  def test_feedback_lists_findings_and_restates_scoring(self):
    report = json.loads(gate_report(
        False, ["deliverable /x/a.zip: missing (no file at this path)"],
        ["note.md: placeholder_text (TBD)"]))
    prompt = flow.feedback(report, ALL, [ZIP], INSTRUCTION, 42)
    self.assertIn("- deliverable /x/a.zip: missing", prompt)
    self.assertIn("- note.md: placeholder_text", prompt)
    self.assertIn("> A wrong row counts against the register", prompt)
    self.assertIn("about 42 minutes left", prompt)
    plain = flow.feedback(report, frozenset(("gate",)), [ZIP], INSTRUCTION,
                          None)
    self.assertNotIn("says about scoring", plain)
    self.assertNotIn("minutes left", plain)


class FlowTest(unittest.TestCase):

  def test_all_mechanisms_with_a_passing_gate(self):
    session = FakeSession()
    runner, prompts = run_flow(session)
    self.assertEqual(sorted(session.files),
                     sorted(["/tmp/plekit/" + n for n in flow.KIT_FILES]
                            + [flow.INSTRUCTION_COPY]))
    self.assertEqual(session.files[flow.INSTRUCTION_COPY],
                     INSTRUCTION.encode("utf-8"))
    self.assertIn(b"def check(", session.files["/tmp/plekit/reqs.py"])
    self.assertEqual(session.commands[0], "mkdir -p /tmp/plekit /tmp/plekit-out")
    self.assertIn("inventory.py /work/site --out /tmp/plekit-out",
                  session.commands[2])
    self.assertEqual(len(prompts), 1)
    self.assertIn("## Inventory\n12 files", prompts[0])
    self.assertIn("python 3.12", prompts[0])
    self.assertEqual(
        session.commands[-1],
        "python3 /tmp/plekit/gate.py --ledger --notes --results --deliverable " + ZIP
        + " --json")
    self.assertEqual(len(runner.reports), 1)
    self.assertIn("gate: pass", session.logs[-1])

  def test_failed_gate_sends_the_agent_back_then_stops_when_it_passes(self):
    session = FakeSession(gates=[
        gate_report(False, ["deliverable " + ZIP + ": missing (no file)"]),
        gate_report(True)])
    runner, prompts = run_flow(session)
    self.assertEqual(len(prompts), 2)
    self.assertIn("- deliverable " + ZIP + ": missing", prompts[1])
    self.assertIn("about 120 minutes left", prompts[1])
    self.assertEqual([r["ok"] for r in runner.reports], [False, True])

  def test_gate_rounds_are_limited(self):
    session = FakeSession(gates=[gate_report(False, ["x"])] * 9)
    runner, prompts = run_flow(session)
    self.assertEqual(len(prompts), 1 + flow.MAX_GATE_ROUNDS)
    self.assertEqual(len(runner.reports), 1 + flow.MAX_GATE_ROUNDS)
    self.assertIn("still blocking", session.logs[-1])

  def test_no_fix_round_without_time(self):
    session = FakeSession(left=flow.MIN_TURN_SEC - 1,
                          gates=[gate_report(False, ["x"])])
    _, prompts = run_flow(session)
    self.assertEqual(len(prompts), 1)
    self.assertIn("not sending the agent back", session.logs[-1])

  def test_unlimited_time_still_gets_fix_rounds(self):
    session = FakeSession(left=None, gates=[gate_report(False, ["x"])])
    _, prompts = run_flow(session)
    self.assertEqual(len(prompts), 2)
    self.assertNotIn("minutes left", prompts[1])

  def test_unreadable_gate_output_never_sends_the_agent_back(self):
    session = FakeSession(gates=["Traceback (most recent call last): ..."])
    runner, prompts = run_flow(session)
    self.assertEqual(len(prompts), 1)
    self.assertEqual(runner.reports, [])
    self.assertIn("gate: could not be run", session.logs[-1])

  def test_upload_failure_falls_back_to_the_baseline(self):
    session = FakeSession(fail_upload=True)
    runner, prompts = run_flow(session)
    self.assertEqual(prompts, [INSTRUCTION])
    self.assertEqual(runner.mechs, frozenset())
    self.assertEqual(session.commands, ["mkdir -p /tmp/plekit /tmp/plekit-out"])
    self.assertIn("could not upload", session.logs[0])

  def test_gate_only_without_a_known_deliverable_is_skipped(self):
    session = FakeSession(instruction="Reply to the email in the inbox.",
                          gates=[gate_report(False, ["x"])])
    runner, prompts = run_flow(session, frozenset(("gate",)))
    self.assertEqual(len(prompts), 1)
    self.assertEqual(runner.reports, [])
    self.assertFalse(any("gate.py" in c for c in session.commands))

  def test_prep_is_skipped_on_the_filesystem_root(self):
    session = FakeSession(workdir="/")
    _, prompts = run_flow(session, frozenset(("prep",)))
    self.assertFalse(any("inventory.py" in c for c in session.commands))
    self.assertNotIn("Already prepared", prompts[0])
    self.assertTrue(prompts[0].startswith(INSTRUCTION.rstrip()))

  def test_review_runs_in_its_own_thread_and_findings_go_back(self):
    session = FakeSession(review=FINDINGS)
    runner, prompts = run_flow(session, CORE | {"review"})
    self.assertEqual(session.threads,
                     [("main", flow.first_turn_budget(7200, CORE | {"review"})),
                      ("review", 1440), (flow.FIX_THREAD, None)])
    self.assertIn("independent checking engineer", prompts[1])
    self.assertIn("> - Clause 4.3 is not in the register.", prompts[2])
    self.assertIn("rm -f /tmp/plekit-out/review.md", session.commands)
    # gate after the first turn, and once more after the fixes
    self.assertEqual(len(runner.reports), 2)
    self.assertEqual(session.final_message, "Done.")

  def test_the_fixes_after_the_review_start_a_fresh_conversation(self):
    for mechs in (CORE | {"review"}, CORE | {"review", "thrift"}, frozenset(("review",))):
      self.check_fresh_fix(mechs)

  def check_fresh_fix(self, mechs):
    session = FakeSession(review=FINDINGS)
    runner, prompts = run_flow(session, mechs)
    self.assertEqual([t for t, _ in session.threads],
                     ["main", "review", flow.FIX_THREAD])
    fix = prompts[2]
    self.assertIn("continuing a task another session", fix)
    self.assertIn("> - Clause 4.3 is not in the register.", fix)
    self.assertIn("# Pump station upgrade", fix)  # the task again
    self.assertIn(ZIP, fix)
    self.assertEqual(runner.thread, flow.FIX_THREAD)

  def test_review_budget_is_capped(self):
    session = FakeSession(left=36000, review=FINDINGS)
    run_flow(session, frozenset(("review",)))
    self.assertEqual(session.threads[1], ("review", flow.MAX_REVIEW_SEC))
    session = FakeSession(left=None, review=FINDINGS)
    run_flow(session, frozenset(("review",)))
    self.assertEqual(session.threads[1], ("review", flow.MAX_REVIEW_SEC))

  def test_review_is_skipped_without_time(self):
    session = FakeSession(left=flow.MIN_REVIEW_SEC - 1, review=FINDINGS)
    _, prompts = run_flow(session, frozenset(("review",)))
    self.assertEqual(len(prompts), 1)
    self.assertIn("review: skipped", session.logs[-1])

  def test_review_due_needs_more_than_half_of_the_time(self):
    self.assertEqual(flow.REVIEW_MIN_LEFT_SHARE, 0.5)
    self.assertTrue(flow.review_due(10801, 21600))
    self.assertFalse(flow.review_due(10800, 21600))  # exactly half is not more
    self.assertFalse(flow.review_due(3000, 21600))
    self.assertTrue(flow.review_due(21600, 21600))
    # more than half, but too little for a review and its fixes
    self.assertFalse(flow.review_due(flow.MIN_REVIEW_SEC - 1,
                                     flow.MIN_REVIEW_SEC))
    # no deadline: the review runs; unknown start: the minimum decides
    self.assertTrue(flow.review_due(None, None))
    self.assertTrue(flow.review_due(None, 21600))
    self.assertTrue(flow.review_due(flow.MIN_REVIEW_SEC, None))
    self.assertFalse(flow.review_due(flow.MIN_REVIEW_SEC - 1, None))

  def test_review_runs_when_the_first_pass_ends_early(self):
    # the first pass uses 40% of a six-hour budget: 60% is left
    session = FakeSession(left=21600, review=FINDINGS, turn_cost=8640)
    runner, _ = run_flow(session, frozenset(("review",)))
    self.assertEqual(runner.total, 21600)
    self.assertEqual(session.threads,
                     [("main", None), ("review", flow.MAX_REVIEW_SEC),
                      (flow.FIX_THREAD, None)])

  def test_review_is_skipped_when_the_first_pass_used_half_the_time(self):
    for cost in (10800, 15000):
      session = FakeSession(left=21600, review=FINDINGS, turn_cost=cost)
      _, prompts = run_flow(session, frozenset(("review",)))
      self.assertEqual([t for t, _ in session.threads], ["main"])
      self.assertEqual(len(prompts), 1)
      self.assertIn("review: skipped", session.logs[-1])
      self.assertIn("of 21600", session.logs[-1])
    # with the gate too: the time the gate's fix turn used counts as well
    session = FakeSession(left=21600, review=FINDINGS, turn_cost=6000,
                          gates=[gate_report(False, ["x"])])
    run_flow(session, CORE | {"review"})
    self.assertEqual([t for t, _ in session.threads], ["main", "main"])

  def test_review_without_findings_keeps_the_agents_final_message(self):
    session = FakeSession(review="")
    _, prompts = run_flow(session, frozenset(("review",)))
    self.assertEqual(len(prompts), 2)
    self.assertEqual(session.final_message, "Done.")
    self.assertIn("no findings file", session.logs[-1])

  def test_review_with_none_under_both_headings_sends_nothing_back(self):
    clean = "# Review\n\n## MUST FIX\nnone\n\n## SHOULD FIX\n- None.\n"
    session = FakeSession(review=clean)
    runner, prompts = run_flow(session, CORE | {"review"})
    self.assertEqual(len(prompts), 2)  # main turn and review only
    self.assertEqual(len(runner.reports), 1)  # no second gate
    self.assertIn("nothing to fix", session.logs[-1])

  def test_first_turn_leaves_time_for_the_checks(self):
    both = frozenset(("gate", "review"))
    # only the gate's fix turn is kept back: the review runs only when the
    # first pass ends with more than half of the time left
    reserve = flow.MIN_TURN_SEC
    self.assertEqual(flow.first_turn_budget(21600, both), 21600 - reserve)
    self.assertEqual(flow.first_turn_budget(1500, both), 900)  # 60% floor
    self.assertIsNone(flow.first_turn_budget(21600, frozenset(("review",))))
    self.assertIsNone(flow.first_turn_budget(None, both))
    self.assertIsNone(flow.first_turn_budget(21600, frozenset(("prep",))))
    session = FakeSession(left=21600)
    run_flow(session, both)
    self.assertEqual(session.threads[0], ("main", 21600 - reserve))

  def test_checkpoint_asks_for_missing_deliverables(self):
    session = FakeSession(left=21600, missing=[ZIP])
    _, prompts = run_flow(session, frozenset(("early",)))
    point = flow.early_checkpoint(21600, None, frozenset(("early",)), [ZIP])
    self.assertEqual(point, flow.EARLY_MAX_SEC)
    self.assertEqual(session.threads[0], ("main", point))
    self.assertIn("not on disk yet", prompts[1])
    self.assertIn(ZIP, prompts[1])
    self.assertIn("checkpoint", session.logs[-1])

  def test_no_push_when_the_deliverables_exist(self):
    session = FakeSession(left=21600)
    _, prompts = run_flow(session, frozenset(("early",)))
    self.assertEqual(len(prompts), 1)

  def test_no_checkpoint_on_short_tasks_or_without_paths(self):
    early = frozenset(("early",))
    self.assertIsNone(flow.early_checkpoint(1500, None, early, [ZIP]))
    self.assertIsNone(flow.early_checkpoint(21600, None, early, []))
    self.assertIsNone(flow.early_checkpoint(21600, None, frozenset(), [ZIP]))

  def test_review_has_findings(self):
    self.assertTrue(flow.review_has_findings(FINDINGS))
    self.assertFalse(flow.review_has_findings("## MUST FIX\nnone\n## SHOULD FIX\n"))
    self.assertTrue(flow.review_has_findings(
        "## MUST FIX\nnone\n## SHOULD FIX\n- Units in Table 2 are kN, not N."))
    self.assertTrue(flow.review_has_findings("The beam fails bending."))

  def test_early_writes_a_final_message_when_the_agent_gave_none(self):
    session = FakeSession(answer="")
    run_flow(session, frozenset(("early", "gate")))
    self.assertIn("written by the harness", session.final_message)
    self.assertIn("wrote one", session.logs[-1])
    session = FakeSession(answer="All delivered.")
    run_flow(session, frozenset(("early", "gate")))
    self.assertEqual(session.final_message, "All delivered.")

  def test_only_the_enabled_mechanisms_run(self):
    session = FakeSession()
    _, prompts = run_flow(session, frozenset(("scoring",)))
    self.assertFalse(any("gate.py" in c or "inventory.py" in c
                         for c in session.commands))
    self.assertIn("scoring_notes.md", prompts[0])
    self.assertNotIn("reqs.py", prompts[0])

  def test_basics_only_appends_only_five_rules_and_skips_flow(self):
    self.assertIn("basics", flow.MECHS)
    self.assertNotIn("basics", flow.enabled({"PLE_MECHS": ""}))
    self.assertEqual(flow.enabled({"PLE_MECHS": "basics"}), frozenset(("basics",)))

    expected_prompt = INSTRUCTION.rstrip() + "\n\n---\n\n" + flow.BASIC_RULES
    prompt = flow.kickoff(INSTRUCTION, frozenset(("basics",)))
    self.assertEqual(prompt, expected_prompt)
    for unwanted in ("/tmp/plekit", "/tmp/plekit-out", "Working protocol",
                     "Already prepared", "scoring_notes.md", "reqs.py",
                     "gate.py"):
      self.assertNotIn(unwanted, prompt)

    session = FakeSession()
    runner, prompts = run_flow(session, frozenset(("basics",)))
    self.assertEqual(prompts, [expected_prompt])
    self.assertEqual(session.commands, [])
    self.assertEqual(session.files, {})
    self.assertEqual(runner.reports, [])
    self.assertEqual(session.threads, [("main", None)])

  def test_basics_with_other_mechs_does_not_duplicate_rules(self):
    phrases = (
        'if __name__ == "__main__":',
        "edit_file",
        "python3 -c",
        "direct-answer table",
        "verbatim output format",
    )
    for mechs in (frozenset(("basics", "review")), ALL):
      prompt = flow.kickoff(INSTRUCTION, mechs)
      for phrase in phrases:
        self.assertEqual(prompt.count(phrase), 1, msg=f"{mechs}: {phrase}")


if __name__ == "__main__":
  unittest.main()
