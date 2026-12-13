# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Antigravity CLI (`agy`) harness that runs one headless session per task.

`agy` runs in the serve container with its built-in local tools disabled
(`tools: []`). Instead, the model interacts with the task container through MCP:
`task_mcp.py` exposes container tools (`shell`, `read_file`, `write_file`,
`edit_file`) over `taskbridge.Relay`, and the task's own MCP servers are
proxied through the same relay. All tools are loaded eagerly so the model sees
every schema up front.

Runs that lose their connection before answering, hit a rate limit, or produce
no output for `STALL_SEC` seconds are automatically resumed in the same
conversation (up to `MAX_RUNS` total runs).

With `PLE_MECHS` set, `flow.Flow` wraps the session: it prepares the task
folder, appends a working protocol to the instruction and opens the
deliverables again after `agy` stops (see flow.py). Unset, the run is the
unmodified baseline.
"""

from __future__ import annotations

import asyncio
import collections
import contextlib
import json
import os
import pathlib
import re
import shutil
import signal
import sys
import tempfile
import time
from typing import Any

import flow
import taskbridge

HERE = pathlib.Path(__file__).resolve().parent
AGY = os.environ.get("AGY_BIN") or "/opt/harness/bin/agy"
# Local development only: a real home directory whose `agy` sign-in (a Google
# account with its own quota) is reused in place of an API key. Unset in
# evaluation, where the evaluator supplies GEMINI_API_KEY.
ACCOUNT_HOME = os.environ.get("AGY_ACCOUNT_HOME")
ACCOUNT_TOKEN = pathlib.PurePath(
    ".gemini", "antigravity-cli", "antigravity-oauth-token"
)
EFFORT = os.environ.get("AGY_EFFORT", "medium")
# Developer runs only: a folder on the host that receives the bounded tail of each agy
# stream file, for token analysis after the run (unset in the submission).
KEEP_STREAMS = os.environ.get("PLE_KEEP_STREAMS")
STOP_BEFORE_SEC = 90
# Listing a task MCP server's tools: tries, total wait (overridable via
# PLE_MCP_LIST_WAIT_SEC), and per-step backoff cap.
MCP_LIST_ATTEMPTS = 7
MCP_LIST_WAIT_SEC = 5
MCP_LIST_TOTAL_WAIT_SEC = 90
MCP_LIST_MAX_STEP_SEC = 20
MCP_LIST_TIMEOUT_SEC = 30
DISCOVERY_SEC = 240
SITE_SEC = 90
TAIL_BYTES = 1 << 20
STREAM_LIMIT = 200 << 20
ANSWER_LIMIT = 1_000_000
# agy waits 5 min to connect and 3 min per MCP tool call unless an entry sets
# timeoutSeconds (one value for both). Our shell runs up to
# taskbridge.MAX_TIMEOUT_SEC (600 s), so allow that plus relay overhead.
MCP_CALL_TIMEOUT_SEC = 660
# agy is stopped and resumed after this long without output (longer than one
# command may run, 600 s)
STALL_SEC = 2400
WATCH_SEC = 30
# SIGKILL follows SIGTERM after this long
KILL_GRACE_SEC = 10
MAX_RUNS = 4
# a rate-limited run is resumed after this long times its number
BACKOFF_SEC = 60
# bytes; Linux refuses one argument over 128 KiB (MAX_ARG_STRLEN)
MAX_ARGV_PROMPT = 100_000
TASK_TOOLS = ("shell", "read_file", "write_file", "edit_file")
INDIRECT_APP_TOOLS = ("app_tools", "app_call")
DEFAULT_MAX_EAGER_TOOLS = 100
# Models built into agy 1.5.21 for a Gemini API key (`agy models`); agy applies
# its own compaction limit to each
CATALOG = (
    "gemini-4-argon",
    "gemini-4-carbon",
    "gemini-4-neon",
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-3.6-flash",
    "gemini-3.1-pro",
)
# Any other model runs as a custom model, which agy compacts only if
# settings.json gives it a token budget, once its token estimate passes the
# budget minus its output reserve (about 70k tokens, measured on agy 1.3.3
# and 1.4.10)
CUSTOM_SUFFIX = "-byom"
AGY_RESERVE = 70_000
# tokens; Gemini's context window (set AGY_CONTEXT_WINDOW for another)
CONTEXT_WINDOW = int(os.environ.get("AGY_CONTEXT_WINDOW") or 1_048_576)
RESUME = (
    "Your previous run was interrupted. Continue the task where you left off."
)
# How agy (a Go binary) reports a connection it lost or could not make, and the
# gateway's 500 for a stream its upstream ended early
TRANSPORT = re.compile(
    r"error sending request|unexpected EOF|: EOF\b|connection reset by peer|"
    r"connection refused|broken pipe|i/o timeout|TLS handshake timeout|"
    r"no such host|network issue connecting to the server|\(stream cut\)",
    re.IGNORECASE,
)
# A rate limit as agy reports it: its own `Error 429`, or a 5xx whose message is
# The request itself was rejected (a malformed image or file in the history,
# an over-long context): resuming the same conversation repeats the error, so
# the turn starts over in a fresh one that picks up from the files on disk.
BAD_INPUT = re.compile(
    r"Unable to process input|media data is empty|"
    r"corrupted, or malformed|exceeds the maximum number of tokens|"
    r"context length|prompt is too long",
    re.IGNORECASE,
)
FRESH_START = (
    "An earlier session on this task ended on an error from the model service"
    " ({error}), most likely caused by a file it read into the conversation."
    " Its work so far is on disk: look at the task folder, any output folder"
    " and /tmp/plekit-out before redoing anything, and keep what is already"
    " correct. Never load a file you made yourself (crops, renders, plots)"
    " back into the conversation with read_file unless it opens cleanly with a"
    " standard library (PIL, matplotlib); check numbers in code instead.\n\n"
    "The task, unchanged:\n\n{instruction}"
)
# a rate limit or an exhausted quota
RATE_LIMIT = re.compile(
    r"Error 429\b|Error 5\d\d\b[\s\S]*?(?:RateLimitError|RESOURCE_EXHAUSTED|"
    r"Resource exhausted|resource_exhausted|Too Many Requests|Quota exceeded|"
    r"throttled|\b429\b)",
    re.IGNORECASE,
)
# agy's settings.json: the Gemini API route, no prompts, no telemetry
SETTINGS = {
    "modelProvider": "gemini",
    "toolPermission": "always-proceed",
    "artifactReviewPolicy": "always-proceed",
    "allowNonWorkspaceAccess": True,
    "enableTelemetry": False,
    "showFeedbackSurvey": False,
    "showTips": False,
    "notifications": False,
}

AGENT = """---
name: task-agent
description: Works an engineering task in a remote Linux container through the task tools.
tools: []
---

# System Prompt
You are an engineering agent. The task's files are in a remote Linux container with no internet access; your local
workspace is empty and is not where the work happens. Act on the container only through the tools of the `{bridge}`
server: `mcp_{bridge}_shell` runs bash there (each call starts in {workdir}), `mcp_{bridge}_read_file`,
`mcp_{bridge}_write_file` and `mcp_{bridge}_edit_file` read and change its files. Paths are container paths. {apps}

How to work:
- Read the whole instruction first, then inspect the files it points to before deciding anything.
- Work in small, verified steps. Run calculations with python3 in the container rather than by hand.
- Write each deliverable exactly where and in the format the instruction asks (path, file name, file type), early, and
  improve it as you go. Check that it opens and holds what was asked.
- You have about {minutes} minutes. Leave time to finish the deliverables.
- End with a short summary of what you delivered and where, the key results, and any assumptions you made.
"""


def prompt_input(prompt: str) -> tuple[list[str], bytes | None]:
  """Builds `agy` command-line prompt arguments and optional stdin payload.

  Prompts exceeding `MAX_ARGV_PROMPT` bytes are passed via standard input as a
  single `stream-json` user message using `--input-format stream-json`.

  Args:
    prompt: The user prompt string to send to `agy`.

  Returns:
    A tuple of `(cli_args, stdin_bytes)`.
  """
  if len(prompt.encode()) <= MAX_ARGV_PROMPT:
    return ["-p", prompt], None
  message = {"event": "user", "message": {"role": "user", "content": prompt}}
  return ["--input-format", "stream-json", "-p="], (
      json.dumps(message) + "\n"
  ).encode()


def custom_model() -> tuple[str, dict[str, Any]] | None:
  """Returns the custom model slug and settings entry for non-catalog models.

  Configures a token budget of
  `max(CONTEXT_WINDOW - AGY_RESERVE, CONTEXT_WINDOW // 2 + AGY_RESERVE)` so
  `agy` triggers conversation compaction before overflowing the context window.

  Returns:
    A tuple of `(name, entry)`, or `None` for a catalog model or when
    `AGY_MODEL` is set explicitly.
  """
  name = os.environ["MODEL_NAME"]
  if os.environ.get("AGY_MODEL") or name.removesuffix("-preview") in CATALOG:
    return None
  budget = max(CONTEXT_WINDOW - AGY_RESERVE, CONTEXT_WINDOW // 2 + AGY_RESERVE)
  return name + CUSTOM_SUFFIX, {
      "modelName": f"gemini-api://models/{name}",
      "maxTokens": budget,
  }


def model_slug() -> str:
  """Returns the `agy` model identifier string.

  Uses `AGY_MODEL` if set; for a model outside agy's catalog, its name from
  `custom_model`; otherwise strips `-preview` from `MODEL_NAME` and appends
  `EFFORT` (e.g. `gemini-3.8-flash-high`).

  Returns:
    The model slug string for `agy --model`.
  """
  custom = custom_model()
  if custom:
    return custom[0]
  return (
      os.environ.get("AGY_MODEL")
      or f"{os.environ['MODEL_NAME'].removesuffix('-preview')}-{EFFORT}"
  )


def mcp_list_waits(
    total_wait: float | None = None, base_wait: float | None = None
) -> list[float]:
  """Returns the backoff sleep intervals between `mcp_tools` attempts.

  Args:
    total_wait: Total seconds to wait across retries. When `None`, reads
      `PLE_MCP_LIST_WAIT_SEC` from the environment, defaulting to
      `MCP_LIST_TOTAL_WAIT_SEC`.
    base_wait: Initial backoff interval in seconds (defaults to
      `MCP_LIST_WAIT_SEC`).

  Returns:
    A list of sleep durations (in seconds) between consecutive attempts.
  """
  if total_wait is None:
    raw = os.environ.get("PLE_MCP_LIST_WAIT_SEC", "").strip()
    total = float(MCP_LIST_TOTAL_WAIT_SEC)
    if raw:
      with contextlib.suppress(ValueError):
        total = float(raw)
  else:
    total = float(total_wait)
  if total <= 0:
    return []
  step = float(MCP_LIST_WAIT_SEC if base_wait is None else base_wait)
  if step <= 0:
    return [0.0] * max(0, MCP_LIST_ATTEMPTS - 1)
  waits: list[float] = []
  remaining = total
  while remaining > 0:
    delay = min(step, float(MCP_LIST_MAX_STEP_SEC), remaining)
    waits.append(delay)
    remaining -= delay
    step *= 2
  return waits


async def mcp_tools(
    session: taskbridge.Session, url: str, *, total_wait: float | None = None
) -> list[str]:
  """Lists the tool names offered by one of the task's MCP servers.

  Args:
    session: Active task session used to reach the MCP server.
    url: URL of the MCP server inside the task container.
    total_wait: Optional override for total retry wait in seconds.

  Returns:
    A list of tool names exposed by the server.
  """
  # A task's app may still be starting when the session opens: a server left
  # out here is invisible to the agent for the whole task, so retry with
  # backoff up to the configured total wait.
  waits = mcp_list_waits(total_wait=total_wait)
  for attempt in range(len(waits) + 1):
    try:
      client = taskbridge.MCPClient(
          session, url, client="agy-gemini", timeout_sec=MCP_LIST_TIMEOUT_SEC
      )
      await client.initialize()
      return [tool["name"] for tool in await client.list_tools()]
    except taskbridge.Cancelled:
      raise
    except Exception:  # pylint: disable=broad-exception-caught
      if attempt == len(waits):
        raise
      await asyncio.sleep(waits[attempt])
  return []


def redact(message: str) -> str:
  """Filter before stderr or model errors reach any log."""
  message = re.sub(r"http://127\.0\.0\.1:\d+/[a-f0-9]{32}", "[relay]", message)
  for name in ("GEMINI_API_KEY", "MODEL_API_KEY", "OPENAI_API_KEY",
               "ANTHROPIC_API_KEY", "TASK_RELAY_URL"):
    value = os.environ.get(name)
    if value:
      message = message.replace(value, "[redacted]")
  message = re.sub(
      r"(?i)\b(?:bearer|basic)\s+\S+|AIza[\w-]+|\bsk-[\w-]+|"
      r"https?://[^/\s:@]+:[^/\s@]+@", "[redacted]", message)
  return re.sub(
      r"""(?ix)(authorization|(?:x-goog-)?api[_-]?key|key|token|password|secret)
          ["']?\s*[:=]\s*["']?[^\s"',&}]+""", r"\1=[redacted]", message)


class Stream:
  """One CLI run. Never accumulate previous steps or raw stream files."""

  def __init__(self, session, thread):
    self.session = session
    self.last = time.monotonic()
    self.index = None
    self.answer = ""
    self.tail = collections.deque()
    self.size = 0
    self.result = False
    self.run = dict(thread=thread, conversation=None, response=None, status=None,
                    error=None, usage={}, tools=collections.Counter(), texts=[],
                    answered=False, ended_on_error=True)

  async def feed(self, line: bytes):
    self.last = time.monotonic()
    if KEEP_STREAMS and len(line) < TAIL_BYTES:
      while self.tail and (self.size + len(line) + 1 > TAIL_BYTES
                           or len(self.tail) >= 4096):
        self.size -= len(self.tail.popleft())
      self.tail.append(line + b"\n")
      self.size += len(line) + 1
    try:
      event = json.loads(line)
    except (ValueError, RecursionError):
      return
    if not isinstance(event, dict):
      return
    out = self.run
    step = event.get("step_update")
    step = step if isinstance(step, dict) else {}
    kind, state = step.get("step_type"), step.get("state")
    if event.get("event") == "init":
      cid = event.get("conversation_id")
      if isinstance(cid, str) and len(cid) <= 4096:
        out["conversation"] = cid
    elif kind == "agent_response":
      index = step.get("step_index", 0)
      if self.index != index:
        self.index, self.answer = index, ""
      self.answer = (self.answer + str(step.get("text_delta") or ""))[-ANSWER_LIMIT:]
      out["ended_on_error"] = False
      if self.answer.strip():
        out["texts"] = [self.answer]
      if state == "DONE":
        out["answered"] = bool(self.answer.strip())
    elif kind:
      if kind in ("tool", "error_message"):
        out["ended_on_error"] = kind == "error_message"
      if kind == "tool" and state == "DONE":
        out["tools"][str(step.get("tool_name") or "?")[:256]] += 1
      if kind != "error_message" and state in ("ACTIVE", "DONE"):
        out["answered"] = False
    elif (event.get("event") == "result"
          and isinstance(event.get("result"), dict) and event["result"]):
      result = event["result"]
      self.result = True
      response = result.get("response")
      usage = result.get("usage") or {}
      out.update(
          response=response[-ANSWER_LIMIT:] if isinstance(response, str) else None,
          status=result.get("status"),
          error=redact(str(result.get("error") or ""))[:4096],
          usage={k: usage[k] for k in ("input_tokens", "output_tokens", "cache_read_tokens")
                 if isinstance(usage, dict) and isinstance(usage.get(k), int)})
    if is_main(out["thread"]) and (kind == "agent_response" or self.result):
      self.session.final_message = final_message([out]) or self.session.final_message

  def finish(self, done, stopped=False):
    out = self.run
    stderr = redact(done.stderr)[-2000:]
    out.update(code=done.code, stderr=stderr)
    if not self.result:
      out["status"] = "STOPPED" if stopped or done.stopped else "ABNORMAL"
      out["error"] = f"exit={done.code} without result. {stderr}"
    elif done.code and not (stopped or done.stopped) and out["status"] != "ERROR":
      out.update(status="ABNORMAL", error=f"exit={done.code}. {stderr}")
    return out


def run_line(index: int, run: dict[str, Any]) -> str:
  """One log line with what a single agy run cost and did."""
  usage = run["usage"]

  def count(key: str) -> int:
    value = usage.get(key)
    return value if isinstance(value, int) else 0

  tools = run["tools"]
  top = ", ".join(f"{name} {n}" for name, n in tools.most_common(4))
  return (
      f"agy run {index} ({run.get('thread') or 'main'}): status"
      f" {run['status']}, input {count('input_tokens')}, cache"
      f" {count('cache_read_tokens')}, output {count('output_tokens')},"
      f" {sum(tools.values())} tool call(s)" + (f" ({top})" if top else "")
  )


def keep_stream(stream: pathlib.Path | bytes, index: int, thread: str) -> None:
  """Optional developer diagnostics, bounded across runs in this folder."""
  if not KEEP_STREAMS:
    return
  try:
    folder = pathlib.Path(KEEP_STREAMS)
    folder.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9_-]", "-", thread or "main")[:40]
    if isinstance(stream, pathlib.Path):
      with stream.open("rb") as src:
        src.seek(max(0, stream.stat().st_size - TAIL_BYTES))
        stream = src.read(TAIL_BYTES)
    used = sum(f.stat().st_size for f in folder.glob("stream*.jsonl"))
    if used + len(stream) <= STREAM_LIMIT:
      (folder / f"stream{index:02d}-{safe}.jsonl").write_bytes(stream)
  except OSError:
    pass


NO_ANSWER = (
    "Stopped before a final answer; the work so far is in the task container."
)


def is_main(thread: str | None) -> bool:
  """True for a conversation that answers the task (main, main-fix, ...)."""
  return str(thread or "main").startswith("main")


def final_message(runs: list[dict[str, Any]]) -> str:
  """Extracts the final answer from completed `agy` runs.

  Prefers the last run's final response, falling back to the last streamed text
  if `agy` was stopped early. Strips any leading JSON line echoed from the
  finish tool's arguments.

  Args:
    runs: List of parsed stream dictionaries from `Stream`.

  Returns:
    The cleaned final answer string, or `""` if no text was produced.
  """
  # only the main conversation answers the task; a review thread's text must
  # never become the final message
  runs = [r for r in runs if is_main(r.get("thread", "main"))]
  if not runs:
    return ""
  texts: list[str] = []
  for run in runs:
    texts.extend(run["texts"])
  answer = (runs[-1]["response"] or "").strip() or (texts[-1] if texts else "")
  first, _, rest = answer.partition("\n")
  if first.startswith("{") and '"toolAction"' in first:
    answer = rest.strip()
  return answer


def permanent_error(run):
  """Only diagnosed configuration failures get the configuration label."""
  error = str(run.get("error") or "") + "\n" + str(run.get("stderr") or "")
  return bool(re.search(
      r"(?:invalid|bad|unknown|unsupported|unrecognized|unrecognised)"
      r" (?:model|parameter|field|flag|option|api key|argument\b(?!:))|"
      r"model .{0,100}(?:not found|not supported|does not exist|is invalid)|"
      r"(?:parameter|field|argument) .{0,80}(?:invalid|not supported)|"
      r"api key not valid|invalid json payload|unknown name\b", error, re.I))


def resume_wait(run: dict[str, Any], stalled: bool, n: int) -> float | None:
  """Returns the delay in seconds before resuming a run, or `None` to stop.

  Stalled runs and runs that lost their connection before producing an answer
  resume immediately (`0`). Runs that ended on a rate-limit error resume after
  `BACKOFF_SEC * (n + 1)` seconds. Because `agy` records the first error of a
  conversation in `result.error` even if an internal retry later succeeded,
  rate-limit recovery checks `ended_on_error` to confirm the run actually
  stopped on that error.

  Args:
    run: The run's parsed stream, from `Stream`.
    stalled: Whether the run's `Watch` stopped it.
    n: The run's zero-based index.

  Returns:
    The seconds to wait before resuming, or `None` to end the task.
  """
  if run["status"] in ("ERROR", "ABNORMAL"):
    error = str(run.get("error") or "")
    if permanent_error(run) or (
        re.search(r"\b400\b|INVALID_ARGUMENT", error, re.I)
        and not BAD_INPUT.search(error)):
      return None
  if stalled:
    return 0
  error = str(run["error"] or "") if run["status"] == "ERROR" else ""
  if TRANSPORT.search(error) and not run["answered"]:
    return 0
  if RATE_LIMIT.search(error) and run["ended_on_error"]:
    return BACKOFF_SEC * (n + 1)
  if BAD_INPUT.search(error) and run["ended_on_error"]:
    return 0
  return None


class Watch:
  """Watchdog that stops `agy` once it produces no output for `STALL_SEC`.

  Only `agy` stdout/stderr output counts toward activity, since local file I/O
  may continue while a model call hangs.

  Attributes:
    stalled: Set when the watchdog stops the run, before `agy` is signalled.
  """

  def __init__(self, stream: Stream, pidfile: pathlib.Path):
    self.stream, self.pidfile = stream, pidfile
    self.stalled = False

  async def run(self) -> None:
    """Checks every `WATCH_SEC` and stops agy's process group when stalled."""
    while True:
      await asyncio.sleep(WATCH_SEC)
      with contextlib.suppress(OSError, ValueError):
        if time.monotonic() - self.stream.last > STALL_SEC:
          self.stalled = True
          await stop(int(self.pidfile.read_text()))
          return


async def stop(pgid: int) -> None:
  """Sends a process group SIGTERM, then SIGKILL after `KILL_GRACE_SEC`.

  Args:
    pgid: The process group ID.
  """
  with contextlib.suppress(OSError):
    os.killpg(pgid, signal.SIGTERM)
    await asyncio.sleep(KILL_GRACE_SEC)
    os.killpg(pgid, signal.SIGKILL)


async def expire(pidfile: pathlib.Path, seconds: float) -> None:
  """Stops agy's process group once a turn's time budget is used up.

  Args:
    pidfile: File holding the process group ID of the running agy.
    seconds: How long to wait before stopping it.
  """
  await asyncio.sleep(max(seconds, 0))
  with contextlib.suppress(OSError, ValueError):
    await stop(int(pidfile.read_text()))


def max_eager_tools(override: int | None = None) -> int:
  """Returns the maximum total eager tools before demoting MCP servers."""
  if override is not None:
    return override
  raw = os.environ.get("PLE_MAX_EAGER_TOOLS", "").strip()
  if raw:
    with contextlib.suppress(ValueError):
      return int(raw)
  return DEFAULT_MAX_EAGER_TOOLS


def select_eager_servers(
    discovered: list[tuple[dict[str, Any], list[str]]],
    cap: int,
    *,
    base_tools: int = len(TASK_TOOLS),
    indirect_bridge_tools: int = len(INDIRECT_APP_TOOLS),
) -> tuple[
    list[tuple[dict[str, Any], list[str]]],
    list[tuple[dict[str, Any], list[str]]],
]:
  """Splits discovered MCP servers into direct (eager) and indirect lists."""
  total = base_tools + sum(len(names) for _, names in discovered)
  if cap <= 0 or total <= cap:
    return list(discovered), []
  order = sorted(
      range(len(discovered)),
      key=lambda i: (-len(discovered[i][1]), i),
  )
  eager_total = total + indirect_bridge_tools
  demoted: set[int] = set()
  for idx in order:
    if eager_total <= cap:
      break
    demoted.add(idx)
    eager_total -= len(discovered[idx][1])
  direct = [item for i, item in enumerate(discovered) if i not in demoted]
  indirect = [item for i, item in enumerate(discovered) if i in demoted]
  return direct, indirect


class Feedback:
  """Task-wide state shared by direct apps and each restarted MCP process."""

  def __init__(self, session, mechs):
    self.session, self.mechs = session, mechs
    self.count = self.failures = 0
    self.command = None
    self.writes = collections.Counter()
    self.pending = False
    self.refresh = 0
    self.meter = ""

  def __call__(self, name="app", key="", failed=False):
    self.count += 1
    notes = []
    if "loopguard" in self.mechs:
      if self.pending:
        notes.append("Stop repeating this. Change approach or deliver the current work first.")
        self.pending = False
      if name == "shell":
        self.failures = (self.failures + 1 if key == self.command else 1) if failed else 0
        self.command = key
        self.pending = self.failures == 3
      elif name == "write_file" and not failed:
        self.writes[key] += 1
        self.pending = self.writes[key] == 3
    if "meter" in self.mechs:
      now = time.monotonic()
      if not self.meter or now >= self.refresh:
        left = self.session.time_left()
        total = getattr(self.session, "initial_budget", None)
        remaining = "unlimited" if left is None else f"{max(0, int(left // 60))} min left"
        self.meter = f"[{remaining}, tools used: {self.count}]"
        if left is not None and total and left <= 0.15 * total:
          self.meter += " Ensure complete deliverables first, then refine."
        self.refresh = now + 60
      notes.append(self.meter)
    return "\n".join(notes)


async def discover(session):
  """Limit discovery to two concurrent sites and one shared wall clock."""
  left = session.time_left()
  budget = DISCOVERY_SEC if left is None else min(DISCOVERY_SEC, max(0, left * .2))
  clock = asyncio.get_running_loop().time
  deadline = clock() + budget
  slots = asyncio.Semaphore(2)

  async def probe(server):
    async with slots:
      try:
        seconds = min(SITE_SEC, deadline - clock())
        if seconds <= 0:
          raise asyncio.TimeoutError
        return await asyncio.wait_for(mcp_tools(session, server["url"]), seconds)
      except taskbridge.Cancelled:
        raise
      except Exception as exc:
        await session.log(
            f"MCP server {server['name']}: could not list its tools"
            f" ({type(exc).__name__}: {exc}), deferred to app_tools")
        return None

  jobs = [asyncio.create_task(probe(s)) for s in session.mcp_servers]
  try:
    return await asyncio.gather(*jobs)
  finally:
    for job in jobs:
      job.cancel()
    await asyncio.gather(*jobs, return_exceptions=True)


async def configure(
    session: taskbridge.Session, relay: taskbridge.Relay, home: pathlib.Path
) -> None:
  """Writes `agy` settings, MCP server configs, and the custom agent definition.

  Args:
    session: Active task session.
    relay: Local HTTP relay for the task container.
    home: Temporary `HOME` directory for `agy`.
  """
  # task_mcp.py's server, under a name none of the task's servers has
  bridge, n = "task", 1
  while bridge in {server["name"] for server in session.mcp_servers}:
    n += 1
    bridge = f"task{n}"
  discovered: list[tuple[dict[str, Any], list[str]]] = []
  unavailable = []
  for server, names in zip(session.mcp_servers, await discover(session)):
    if names is None:
      unavailable.append(server["name"])
    else:
      discovered.append((server, names))
  direct, indirect = select_eager_servers(
      discovered, max_eager_tools(),
      base_tools=len(TASK_TOOLS) + (len(INDIRECT_APP_TOOLS) if unavailable else 0),
      indirect_bridge_tools=0 if unavailable else len(INDIRECT_APP_TOOLS))
  indirect.extend((s, []) for s in session.mcp_servers if s["name"] in unavailable)
  flags = flow.enabled() & {"meter", "loopguard"}
  if flags:
    relay.feedback = Feedback(session, flags)
    relay.direct_servers = {s["name"] for s, _ in direct}
  indirect_names = {s["name"] for s, _ in indirect}
  for server, names in discovered:
    mode = "indirect" if server["name"] in indirect_names else "direct"
    await session.log(
        f"MCP server {server['name']}: {len(names)} tools ({mode})"
    )
  bridge_tools = TASK_TOOLS + (INDIRECT_APP_TOOLS if indirect else ())
  bridge_env: dict[str, str] = {
      "TASK_RELAY_URL": relay.url,
      "TASK_WORKDIR": session.workdir,
      **({"TASK_FEEDBACK": "1"} if flags else {}),
      # shorter tool results when the thrift mechanism is on
      **(
          {"TASK_MAX_TEXT": str(flow.THRIFT_MAX_TEXT)}
          if "thrift" in flow.enabled()
          else {}
      ),
      **(
          {
              "TASK_INDIRECT_SERVERS": json.dumps(
                  {s["name"]: relay.mcp_url(s["name"]) for s, _ in indirect}
              )
          }
          if indirect
          else {}
      ),
  }
  servers = {
      bridge: {
          "command": sys.executable,
          "args": [str(HERE / "task_mcp.py")],
          "env": bridge_env,
          "tools": {name: {"eager": True} for name in bridge_tools},
          "timeoutSeconds": MCP_CALL_TIMEOUT_SEC,
      }
  }
  apps = []
  for server, names in direct:
    servers[server["name"]] = {
        "serverUrl": relay.mcp_url(server["name"]),
        "tools": {name: {"eager": True} for name in names},
        "timeoutSeconds": MCP_CALL_TIMEOUT_SEC,
    }
    apps.append(
        f"`{server['name']}` ({len(names)} tools, named"
        f" mcp_{server['name']}_<tool>)"
    )
  indirect_apps = [
      f"`{s['name']}` (deferred, retry with app_tools)" if s["name"] in unavailable
      else f"`{s['name']}` ({len(names)} tools)" for s, names in indirect
  ]
  config = home / ".gemini" / "config"
  (config / "agents").mkdir(parents=True)
  (config / "mcp_config.json").write_text(
      json.dumps({"mcpServers": servers}, indent=2)
  )
  settings = dict(SETTINGS)
  if ACCOUNT_HOME:
    # the signed-in account route instead of the Gemini API key route
    settings.pop("modelProvider")
  custom = custom_model()
  if custom:
    name, entry = custom
    settings["customModelsConfig"] = {"customModels": {name: entry}}
  (home / ".gemini" / "antigravity-cli").mkdir(parents=True)
  if ACCOUNT_HOME:
    # a copy, so the real configuration is never written to
    shutil.copy2(pathlib.Path(ACCOUNT_HOME) / ACCOUNT_TOKEN, home / ACCOUNT_TOKEN)
  (home / ".gemini" / "antigravity-cli" / "settings.json").write_text(
      json.dumps(settings)
  )
  note_parts = []
  if apps:
    note_parts.append(
        f"The task also offers apps through these MCP servers: {', '.join(apps)}."
    )
  if indirect_apps:
    note_parts.append(
        "Additional MCP app server(s) are accessed indirectly to stay within"
        f" the tool limit: {', '.join(indirect_apps)}. Use"
        f" `mcp_{bridge}_app_tools` (with `server`, optional `filter`, or"
        " `name` for full inputSchema) to inspect their tools, and"
        f" `mcp_{bridge}_app_call` (with `server`, `tool`, `arguments`) to"
        " call them."
    )
  if unavailable:
    note_parts.append(
        "Unavailable MCP app(s) (could not connect at startup):"
        f" {', '.join(f'`{name}`' for name in unavailable)}."
    )
  note = "\n".join(note_parts)
  left = session.time_left()
  minutes = "unlimited" if left is None else int(left // 60)
  (config / "agents" / "task-agent.md").write_text(
      AGENT.format(
          workdir=session.workdir, minutes=minutes, apps=note, bridge=bridge
      )
  )
  (home / "workspace").mkdir()


async def solve(session: taskbridge.Session) -> str:
  """Runs `agy` on the task and returns the final message.

  A run that stalled, lost its connection before answering, or was rate limited
  is resumed in the same conversation (`resume_wait`).

  Args:
    session: Active task session.

  Returns:
    The final response string from `agy`, or `NO_ANSWER` if none was produced.

  Raises:
    RuntimeError: On unexpected exit without a result or permanent CLI errors.
  """
  count = 0
  tools = collections.Counter()
  mechs = flow.enabled() - {"meter", "loopguard"}
  with tempfile.TemporaryDirectory(
      prefix="agy-",
      dir=os.environ.get("HOME") or "/tmp",
      ignore_cleanup_errors=True,
  ) as scratch:
    home = pathlib.Path(scratch)
    async with taskbridge.Relay(session) as relay:
      await configure(session, relay, home)
      conversations: dict[str, str | None] = {}

      async def turn(
          prompt: str, thread: str = "main", budget_sec: float | None = None
      ) -> None:
        """Sends one prompt to agy and waits until it stops.

        A run that stalled, lost its connection before answering, or was
        rate limited is resumed (`resume_wait`), up to `MAX_RUNS` runs.

        Args:
          prompt: The user prompt for this turn.
          thread: Turns with the same name share one agy conversation;
            another name starts a fresh one.
          budget_sec: agy is stopped once the turn has run this long.
        """
        nonlocal count
        conversation = conversations.get(thread)
        first_prompt = prompt
        ends = None if budget_sec is None else time.monotonic() + budget_sec
        for n in range(MAX_RUNS):
          if ends is not None and ends - time.monotonic() < 60:
            break
          # numbered across turns, so a later turn never overwrites a stream
          index = count
          count += 1
          stream = Stream(session, thread)
          pidfile = home / f"agy{index}.pid"
          env = relay.env({
              **os.environ,
              "HOME": str(home),
              "AGY_PID": str(pidfile),
              "AGY_CLI_DISABLE_AUTO_UPDATE": "true",
          })
          prompt_args, stdin = prompt_input(prompt)
          # the shell writes its pid and then becomes agy, so Watch can signal
          # agy's process group
          argv = [
              "/bin/sh",
              "-c",
              'echo $$ > "$AGY_PID"; exec "$0" "$@"',
              AGY,
              *prompt_args,
              "--agent",
              "task-agent",
              "--model",
              model_slug(),
              "--output-format",
              "stream-json",
              "--dangerously-skip-permissions",
              *(["--conversation", conversation] if conversation else []),
          ]
          watch = Watch(stream, pidfile)
          watcher = asyncio.create_task(watch.run())
          timer = (
              asyncio.create_task(expire(pidfile, ends - time.monotonic()))
              if ends is not None
              else None
          )
          try:
            done = await taskbridge.run_process(
                argv,
                session,
                env=env,
                cwd=str(home / "workspace"),
                stdin=stdin,
                on_line=stream.feed,
                sanitize=redact,
                stop_before_sec=STOP_BEFORE_SEC,
                log_prefix="agy: ",
            )
          finally:
            watcher.cancel()
            if timer:
              timer.cancel()
          expired = ends is not None and time.monotonic() >= ends
          run = stream.finish(done, expired or watch.stalled)
          tools.update(run["tools"])
          await session.log(run_line(index, run) + f" exit={done.code}"
                            + (f" stderr={run['stderr']}" if run["stderr"] else ""))
          if stream.tail:
            await asyncio.to_thread(keep_stream, b"".join(stream.tail), index, thread)
          usage = run["usage"]
          if usage:
            cached = usage.get("cache_read_tokens", 0)
            await session.usage(os.environ["MODEL_NAME"],
                                usage.get("input_tokens", 0) + cached,
                                usage.get("output_tokens", 0), cached)
          if run["status"] == "ERROR":
            run["error"] = run["error"] or run["stderr"] or f"exit={done.code}"
            await session.log(f"agy error: {run['error'][:1000]}")
          if run["status"] in ("ERROR", "ABNORMAL") and permanent_error(run):
            raise RuntimeError(f"agy configuration error: {run['error']}")
          conversation = run["conversation"] or conversation
          conversations[thread] = conversation
          wait = resume_wait(run, watch.stalled, n)
          left = session.time_left()
          # resume only with at least two minutes to work before run_process
          # would stop agy
          fresh = bool(
              run["status"] == "ERROR" and BAD_INPUT.search(str(run["error"] or ""))
          )
          if fresh:
            wait = 0
          if (
              wait is None
              or (not conversation and not fresh)
              or n + 1 == MAX_RUNS
              or (ends is not None and ends - time.monotonic() < wait + 60)
              or (left is not None and left < wait + STOP_BEFORE_SEC + 120)
          ):
            if run["status"] == "ABNORMAL" or (
                run["status"] == "ERROR" and not session.final_message):
              raise RuntimeError(f"agy {run['status']}: {run['error']}")
            break
          why = (
              f"was silent for {STALL_SEC // 60} minutes"
              if watch.stalled
              else f"ended on {str(run['error'])[:200]!r}"
          )
          if fresh:
            await session.log(
                f"agy {why}; the conversation itself is rejected, so this turn"
                " starts over in a fresh one from the files on disk"
            )
            conversation = None
            conversations.pop(thread, None)
            prompt = FRESH_START.format(
                error=str(run["error"] or "")[:160],
                instruction=first_prompt,
            )
            continue
          await session.log(f"agy {why}; resuming its conversation in {wait} s")
          await asyncio.sleep(wait)
          prompt = RESUME

      if mechs == frozenset({"basics"}):
        await session.log("flow: mechanisms basics")
        await turn(flow.kickoff(session.instruction, mechs))
      elif mechs:
        await session.log(f"flow: mechanisms {', '.join(sorted(mechs))}")
        await flow.Flow(session, turn, mechs).run()
      else:
        await turn(session.instruction)
  await session.log(f"agy: {count} run(s), tools {dict(tools)}")
  return session.final_message or NO_ANSWER


if __name__ == "__main__":
  taskbridge.run(solve)
