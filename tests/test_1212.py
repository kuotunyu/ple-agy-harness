"""Offline regression checks. Only synthetic commands, files and fake CLI events."""
import asyncio
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest import mock
import zlib

import flow
import serve
import taskbridge as tb
from tests.test_flow import FakeSession, run_flow
from tests.test_task_mcp import _png, task_mcp as m


class ShellTests(unittest.TestCase):
  def test_real_redirect_before_cut_and_distinct_paths(self):
    bash = (str(Path(os.environ.get("ProgramFiles", "C:/Program Files")) /
                "Git/bin/bash.exe") if os.name == "nt" else shutil.which("bash"))
    if not bash or not Path(bash).exists():
      self.skipTest("requires a local Bash")
    with tempfile.TemporaryDirectory() as tmp:
      def execute(route, command, timeout_sec):
        self.assertEqual(route, "exec")
        proc = subprocess.run([bash, "--noprofile", "--norc", "-c", command],
                              cwd=tmp, capture_output=True, timeout=10)
        self.assertLess(len(proc.stdout), 100000)
        return dict(ok=True, output=proc.stdout.decode(), exit_code=proc.returncode)

      with mock.patch.object(m, "relay", execute), mock.patch.object(m, "SHELL_OUT_DIR", "logs"):
        for _ in range(2):
          reply = m.shell("printf '%0120000d' 7; echo 'stderr' >&2; exit 9")[0]["text"]
          self.assertIn("exit_code=9", reply)
          self.assertIn("120007 bytes", reply)
          self.assertIn("offset=", reply)
          self.assertIn("grep -n", reply)
          self.assertEqual(len(reply.split("\n", 1)[1]), 8000)
        files = list(Path(tmp, "logs").glob("out_*.txt"))
        self.assertEqual(len(files), 2)
        for path in files:
          self.assertIn(str(os.getpid()), path.name)
          self.assertTrue(path.read_bytes().endswith(b"7stderr\n"))
        reply = m.shell("cat <<'EOF'\na 'quote'\nEOF")[0]["text"]
        self.assertEqual(reply, "exit_code=0\na 'quote'\n")
        self.assertEqual(len(list(Path(tmp, "logs").iterdir())), 2)

  def test_timeout_partial_output(self):
    def relay(route, command, timeout_sec):
      if timeout_sec != 10:
        return dict(exit_code=124, timed_out=True)
      return dict(output=re.search(r"PLE_\w+:", command)[0] + "4\npart")
    with mock.patch.object(m, "relay", relay):
      reply = m.shell("sleep 9")[0]["text"]
    self.assertIn("124 (timed out)", reply)
    self.assertIn("partial capture: 4 bytes", reply)
    self.assertTrue(reply.endswith("part"))

  def test_legacy_truncated_response(self):
    with mock.patch.object(m, "relay", return_value=dict(
        truncated=True, exit_code=1, output="head ... tail")):
      reply = m.shell("cmd")[0]["text"]
    self.assertIn("middle lost", reply)
    self.assertIn("rerun", reply)
    self.assertNotIn("full output", reply)


class StreamTests(unittest.IsolatedAsyncioTestCase):
  async def test_events_preserve_only_latest_answer(self):
    session = FakeSession()
    stream = serve.Stream(session, "main")
    with mock.patch.object(serve, "KEEP_STREAMS", "yes"), mock.patch.object(serve, "TAIL_BYTES", 160):
      await stream.feed(b'{"event":"init","conversation_id":"cid"}')
      await stream.feed(b"invalid")
      for i in range(80):
        await stream.feed(json.dumps(dict(step_update=dict(
            step_type="agent_response", step_index=i, state="DONE",
            text_delta=str(i)))).encode())
      self.assertEqual(stream.run["texts"], ["79"])
      self.assertLessEqual(sum(map(len, stream.tail)), 160)
      self.assertEqual(session.final_message, "79")
      await stream.feed(b'{"step_update":{"step_type":"tool","tool_name":"read","state":"DONE"}}')
      await stream.feed(b'{"event":"result","result":{"status":"OK","response":"done","usage":{"input_tokens":5}}}')
      result = stream.finish(tb.Finished(0, ""))
      self.assertEqual(result["tools"]["read"], 1)
      self.assertEqual(result["conversation"], "cid")
      self.assertEqual(result["usage"]["input_tokens"], 5)
      await serve.Stream(session, "review").feed(b'{"event":"result","result":{"response":"review"}}')
      self.assertEqual(session.final_message, "done")

  def test_redact_headers_url_and_model_error(self):
    message = ("Authorization: Basic dGVzdA== api_key=token1 "
               "https://a:sensitive@proxy.invalid/?key=token2 "
               "http://127.0.0.1:1234/" + "a" * 32)
    self.assertNotRegex(serve.redact(message), "dGVzdA|token1|sensitive|token2|a{32}")
    for message in ("HTTP 400: bad parameter", "INVALID_ARGUMENT: unknown field foo"):
      self.assertTrue(serve.permanent_error({"error": message}))

  def test_diagnostics_folder_quota(self):
    with tempfile.TemporaryDirectory() as tmp, mock.patch.object(serve, "KEEP_STREAMS", tmp), \
         mock.patch.object(serve, "STREAM_LIMIT", 5):
      serve.keep_stream(b"abc\n", 0, "main")
      serve.keep_stream(b"xyz\n", 1, "review")
      self.assertEqual(sum(f.stat().st_size for f in Path(tmp).iterdir()), 4)

  async def fake_solve(self, session, fake):
    session.mcp_servers = []
    session.usage = mock.AsyncMock()
    with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {
        "HOME": tmp, "MODEL_NAME": "gemini-3.8-flash", "PLE_MECHS": "",
        "GEMINI_API_KEY": "hidden-value"}), mock.patch.object(
            tb, "run_process", side_effect=fake) as run, mock.patch.object(
                serve, "ACCOUNT_HOME", None), mock.patch.object(serve, "KEEP_STREAMS", None):
      self.addCleanup(run.assert_awaited_once)
      return await serve.solve(session)

  async def test_stdout_no_home_jsonl(self):
    async def cli(argv, session, **kwargs):
      self.assertNotIn("AGY_STREAM", kwargs["env"])
      await kwargs["on_line"](b'{"event":"result","result":{"response":"ok","status":"OK","usage":{"input_tokens":3,"cache_read_tokens":2}}}')
      self.assertFalse(list(Path(kwargs["env"]["HOME"]).glob("stream*.jsonl")))
      return tb.Finished(0, "")
    session = FakeSession()
    self.assertEqual(await self.fake_solve(session, cli), "ok")
    session.usage.assert_awaited_once_with("gemini-3.8-flash", 5, 0, 2)

  async def test_missing_result_and_stderr_safety(self):
    async def cli(*args, **kwargs):
      return tb.Finished(7, "hidden-value Authorization: Bearer abcdef token=private")
    session = FakeSession()
    with self.assertRaisesRegex(RuntimeError, "ABNORMAL.*exit=7") as exc:
      await self.fake_solve(session, cli)
    self.assertNotRegex(str(session.logs) + str(exc.exception), "hidden-value|abcdef|private")
    self.assertIn("exit=7", str(session.logs))
    self.assertEqual(serve.Stream(session, "main").finish(tb.Finished(-1, "", True))["status"], "STOPPED")

  async def test_permanent_400_no_restart(self):
    async def cli(*args, **kwargs):
      await kwargs["on_line"](b'{"event":"result","result":{"status":"ERROR","error":"code 400: unknown model bad"}}')
      return tb.Finished(1, "")
    with self.assertRaisesRegex(RuntimeError, "configuration error.*unknown model"):
      await self.fake_solve(FakeSession(), cli)
    self.assertFalse(serve.permanent_error({"error": "code 400: context length exceeded"}))
    unknown = {"status": "ERROR", "error": "HTTP 400: unexplained rejection"}
    self.assertFalse(serve.permanent_error(unknown))
    self.assertIsNone(serve.resume_wait(unknown, False, 0))


class ImageTests(unittest.TestCase):
  def test_large_header_rejected_before_inflate(self):
    data = bytearray(_png())
    data[16:24] = struct.pack(">II", 20000, 20000)
    data[29:33] = struct.pack(">I", zlib.crc32(data[12:29]))
    with mock.patch.object(m, "read_bytes", return_value=bytes(data)), \
         mock.patch.object(m.zlib, "decompressobj") as inflate:
      reply = m.read_file("big.png")[0]["text"]
      self.assertIn("crop or downscale", reply)
      inflate.assert_not_called()

  def test_actual_inflate_limit_even_if_header_lies(self):
    data = bytearray(_png(100, 100))
    data[16:24] = struct.pack(">II", 1, 1)
    data[29:33] = struct.pack(">I", zlib.crc32(data[12:29]))
    with mock.patch.object(m, "MAX_EXPANDED", 128):
      self.assertIn("crop", m.image_problem(bytes(data), "image/png"))

  def test_inflate_is_serialized(self):
    def check(*args):
      self.assertTrue(m._image_lock.locked())
    with mock.patch.object(m, "read_bytes", return_value=_png()), \
         mock.patch.object(m, "image_problem", side_effect=check):
      self.assertEqual(m.read_file("x.png")[0]["type"], "image")
    self.assertFalse(m._image_lock.locked())


class BridgeTests(unittest.IsolatedAsyncioTestCase):
  async def test_slow_discovery_deferred_and_healthy_direct(self):
    session = FakeSession()
    session.mcp_servers = [dict(name=x, url=x) for x in ("slow", "good")]
    async def lookup(session, url):
      if url == "slow":
        await asyncio.sleep(10)
      return ["search"]
    with mock.patch.object(serve, "mcp_tools", lookup), mock.patch.object(serve, "SITE_SEC", .05), \
         mock.patch.dict(os.environ, {"MODEL_NAME": "gemini-3.8-flash", "PLE_MECHS": "meter"}), \
         tempfile.TemporaryDirectory() as tmp:
      relay = tb.Relay(session)
      relay.url = "http://localhost/token"
      await asyncio.wait_for(serve.configure(session, relay, Path(tmp)), 2)
      cfg = json.loads(Path(tmp, ".gemini/config/mcp_config.json").read_text())["mcpServers"]
      self.assertIn("good", cfg)
      self.assertNotIn("slow", cfg)
      self.assertIn("slow", json.loads(cfg["task"]["env"]["TASK_INDIRECT_SERVERS"]))
      self.assertIn("app_tools", cfg["task"]["tools"])
      self.assertEqual(cfg["task"]["env"]["TASK_FEEDBACK"], "1")
      self.assertEqual(relay.direct_servers, {"good"})

  async def test_shared_discovery_deadline(self):
    session = FakeSession()
    session.mcp_servers = [dict(name=str(i), url=str(i)) for i in range(8)]
    active = peak = 0
    async def slow(*args):
      nonlocal active, peak
      active += 1
      peak = max(active, peak)
      try:
        await asyncio.sleep(5)
      finally:
        active -= 1
    with mock.patch.object(serve, "mcp_tools", side_effect=slow) as probe, \
         mock.patch.object(serve, "DISCOVERY_SEC", .05):
      self.assertEqual(await asyncio.wait_for(serve.discover(session), 1), [None] * 8)
      self.assertEqual(peak, 2)
    self.assertLess(probe.call_count, 8)
    self.assertEqual(active, 0)

  async def test_mixed_direct_and_stdio_share_one_meter_and_guard(self):
    session = FakeSession()
    session.mcp_servers = [{"name": "app", "url": "http://example.invalid/mcp"}]
    session.http = mock.AsyncMock(return_value={
        "status": 200, "headers": {"content-type": "application/json"},
        "truncated": False, "body": b'{"id":1,"result":{"content":[]}}'})
    async with tb.Relay(session) as relay:
      relay.feedback = serve.Feedback(session, {"meter", "loopguard"})
      relay.direct_servers = {"app"}
      with mock.patch.object(m, "RELAY", relay.url), \
           mock.patch.dict(os.environ, {"TASK_FEEDBACK": "1"}), \
           mock.patch.dict(m.HANDLERS, {"shell": lambda **kw: m.text("exit_code=5\nfailed")}), \
           mock.patch.object(m, "send") as sent:
        for i in range(3):
          await asyncio.to_thread(m.call, i, {"name": "shell", "arguments": {"command": "false"}})
          self.assertIn("min left", sent.call_args[0][0]["result"]["content"][-1]["text"])
      _, _, body = await relay._mcp("POST", "app/", "", {}, b'{"method":"tools/call","id":1}')
      self.assertIn(b"Change approach", body)
      self.assertEqual(relay.feedback.count, 4)
      relay.direct_servers.clear()
      _, _, body = await relay._mcp("POST", "app/", "", {}, b'{"method":"tools/call","id":1}')
      self.assertNotIn(b"min left", body)
      self.assertEqual(relay.feedback.count, 4)

  async def test_eight_slots_cancel_and_one_way(self):
    ws = mock.AsyncMock()
    session = tb.Session(ws, {"instruction": "test"})
    jobs = [asyncio.create_task(session.request("exec", command="test")) for _ in range(9)]
    await asyncio.sleep(0)
    self.assertEqual(ws.send.await_count, 8)
    jobs[0].cancel()
    await asyncio.gather(jobs[0], return_exceptions=True)
    await session.log("hello")
    await session.usage("model")
    await session.send({"type": "done"})
    self.assertEqual(ws.send.await_count, 11)
    session._waiting["1"].set_result({})
    for _ in range(4):
      await asyncio.sleep(0)
    self.assertEqual(ws.send.await_count, 12)
    for future in list(session._waiting.values()):
      future.set_result({})
    await asyncio.gather(*jobs[1:])
    self.assertFalse(session._waiting)


class FeedbackTests(unittest.TestCase):
  def test_meter_cache_and_warning(self):
    session = FakeSession(left=300)
    session.initial_budget = 1000
    feedback = serve.Feedback(session, {"meter"})
    with mock.patch.object(serve.time, "monotonic", side_effect=[100, 159, 160]):
      first = feedback()
      self.assertIn("5 min left, tools used: 1", first)
      session.left = 150
      self.assertEqual(feedback(), first)
      self.assertIn("2 min left, tools used: 3] Ensure complete", feedback())

  def test_direct_json_and_sse(self):
    feedback = serve.Feedback(FakeSession(), {"meter"})
    result = b'{"id":2,"result":{"content":[{"type":"text","text":"result"}]}}'
    for data, mime in ((result, "application/json"), (b"data: " + result + b"\n\n", "text/event-stream")):
      body = tb.truncate_mcp_http_body(data, mime, 100, feedback)
      self.assertIn(b"min left", body)
      self.assertIn(b"result", body)
    self.assertEqual(feedback.count, 2)

  def test_three_failures_and_success_reset(self):
    feedback = serve.Feedback(FakeSession(), {"loopguard"})
    for fail in (True, True, False, True, True, True):
      self.assertEqual(feedback("shell", "cmd", fail), "")
    self.assertIn("Change approach", feedback("read_file"))
    self.assertEqual(feedback(), "")

  def test_write_paths_and_edits(self):
    feedback = serve.Feedback(FakeSession(), {"loopguard"})
    for name, path in (("write_file", "/a"), ("edit_file", "/a"),
                       ("write_file", "/b"), ("write_file", "/a"), ("write_file", "/a")):
      self.assertFalse(feedback(name, path, False))
    self.assertIn("deliver", feedback())
    self.assertFalse(feedback())

  def test_stdio_tool_hint_preserves_result_and_normalizes_paths(self):
    feedback = serve.Feedback(FakeSession(), {"loopguard"})
    def post(route, **fields):
      self.assertEqual(route, "feedback")
      return {"note": feedback(**fields)}
    with mock.patch.dict(os.environ, {"TASK_FEEDBACK": "1"}), \
         mock.patch.object(m, "relay", post), mock.patch.object(m, "send") as send, \
         mock.patch.dict(m.HANDLERS, {"write_file": lambda **kw: m.text("ok")}):
      for i, path in enumerate(("/a", "/x/../a", "/a", "/other")):
        m.call(i, {"name": "write_file", "arguments": {"path": path}})
        result = send.call_args[0][0]["result"]
        self.assertFalse(result["isError"])
        self.assertEqual(result["content"][0]["text"], "ok")
        self.assertEqual(len(result["content"]), 2 if i == 3 else 1)

  def test_mechanisms_off_and_no_prompt_side_effects(self):
    self.assertFalse(flow.enabled({}) & {"meter", "evfix", "loopguard"})
    self.assertEqual(flow.kickoff("task", {"meter", "loopguard"}), "task")
    self.assertEqual(serve.Feedback(FakeSession(), set())(), "")
    with mock.patch.dict(os.environ, {"TASK_FEEDBACK": "0"}), \
         mock.patch.object(m, "relay") as post, mock.patch.object(m, "send"), \
         mock.patch.dict(m.HANDLERS, {"shell": lambda: m.text("exit_code=0\nok")}):
      m.call(1, {"name": "shell"})
      post.assert_not_called()


class EvidenceTests(unittest.TestCase):
  def test_evfix_fresh_local_only_and_format_priority(self):
    review = ("## MUST FIX\n- Evidence: spec.pdf p2 says '2 m' | Before: 1 m | After: 2 m\n"
              "- guess without evidence\n## SHOULD FIX\n- maybe restyle")
    session = FakeSession(review=review)
    _, prompts = run_flow(session, {"evfix"})
    self.assertEqual([x[0] for x in session.threads], ["main", "review", "main-fix"])
    self.assertIn("specified format always takes priority", prompts[0])
    self.assertIn("page or table number and exact quotation", prompts[1])
    self.assertIn("physics or units", prompts[1])
    self.assertIn("never rewrite", prompts[2])
    self.assertIn("review.md", prompts[2])
    self.assertIn("spec.pdf", prompts[2])
    self.assertNotIn("regenerate every", prompts[2])
    self.assertNotIn("maybe restyle", prompts[2])
    self.assertNotIn("guess without", prompts[2])

  def test_doubts_only_do_not_launch_fix(self):
    for finding in ("none", "- no citation", "- Evidence: p5 | Before: 2"):
      session = FakeSession(review=f"## MUST FIX\n{finding}\n## SHOULD FIX\n- uncertain")
      _, prompts = run_flow(session, {"evfix", "review"})
      self.assertEqual(len(prompts), 2)
