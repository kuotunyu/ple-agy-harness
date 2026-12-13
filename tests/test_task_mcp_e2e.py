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

"""End-to-end tests for task-provided MCP servers through Session, Relay, MCPClient, and serve.configure."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import os
import pathlib
import socket
import tempfile
import time
from typing import Any
import unittest
from unittest import mock
import urllib.parse

try:
  import serve
  import taskbridge
  from tests.fake_mcp_server import FakeTaskMCPServer
except ImportError:
  serve = None
  taskbridge = None
  FakeTaskMCPServer = None


class FakeEvaluatorWS:
  """In-process WebSocket stand-in that dispatches `Session` requests."""

  def __init__(self, servers: list[dict[str, Any]] | None = None):
    self.servers = list(servers or [])
    self.logs: list[str] = []
    self._incoming: asyncio.Queue[str | None] = asyncio.Queue()
    self._tasks: set[asyncio.Task] = set()
    self._closed = False

  def __aiter__(self):
    return self

  async def __anext__(self) -> str:
    item = await self._incoming.get()
    if item is None:
      raise StopAsyncIteration
    return item

  async def send(self, frame: str) -> None:
    msg = json.loads(frame)
    kind = msg.get("type")
    if kind == "log":
      self.logs.append(msg.get("text", ""))
      return
    if kind == "http":
      t = asyncio.create_task(self._handle_http(msg))
      self._tasks.add(t)
      t.add_done_callback(self._tasks.discard)
      return
    if kind == "exec":
      await self._push({
          "type": "result",
          "id": msg["id"],
          "ok": True,
          "exit_code": 0,
          "output": f"ran:{msg.get('command', '')}",
          "truncated": False,
          "timed_out": False,
      })

  async def cancel(self) -> None:
    await self._push({"type": "cancel"})

  async def close(self) -> None:
    if not self._closed:
      self._closed = True
      for t in list(self._tasks):
        t.cancel()
      await self._incoming.put(None)

  async def _push(self, payload: dict) -> None:
    if not self._closed:
      await self._incoming.put(json.dumps(payload))

  async def _handle_http(self, msg: dict) -> None:
    rid = msg["id"]
    url = msg["url"]
    method = msg.get("method", "POST")
    headers = msg.get("headers") or {}
    body = base64.b64decode(msg.get("body_b64") or "")
    timeout_sec = msg.get("timeout_sec", 120)

    if not taskbridge.mcp_allows(url, self.servers):
      await self._push({
          "type": "result",
          "id": rid,
          "ok": False,
          "error": f"http: {url} not allowed",
      })
      return

    parsed = urllib.parse.urlsplit(url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 80
    target = parsed.path + (f"?{parsed.query}" if parsed.query else "")
    req_headers = {
        "Host": f"{host}:{port}",
        "Content-Length": str(len(body)),
        "Connection": "close",
        **headers,
    }
    raw = (
        f"{method} {target} HTTP/1.1\r\n"
        + "".join(f"{k}: {v}\r\n" for k, v in req_headers.items())
        + "\r\n"
    ).encode("latin-1") + body

    async def _exchange():
      reader, writer = await asyncio.open_connection(host, port)
      try:
        writer.write(raw)
        await writer.drain()
        head = await reader.readuntil(b"\r\n\r\n")
        lines = head[:-4].decode("latin-1").split("\r\n")
        status = int(lines[0].split(" ", 2)[1])
        resp_headers = {}
        for ln in lines[1:]:
          k, _, v = ln.partition(":")
          resp_headers[k.strip()] = v.strip()
        cl = next(
            (v for k, v in resp_headers.items() if k.lower() == "content-length"),
            None,
        )
        resp_body = (
            await reader.readexactly(int(cl))
            if cl is not None
            else await reader.read()
        )
        return status, resp_headers, resp_body
      finally:
        writer.close()

    try:
      status, resp_headers, resp_body = await asyncio.wait_for(
          _exchange(), timeout=timeout_sec
      )
      await self._push({
          "type": "result",
          "id": rid,
          "ok": True,
          "status": status,
          "headers": resp_headers,
          "body_b64": base64.b64encode(resp_body).decode(),
          "truncated": False,
      })
    except asyncio.TimeoutError:
      await self._push({
          "type": "result",
          "id": rid,
          "ok": False,
          "error": f"http timeout after {timeout_sec}s",
      })
    except Exception as exc:  # pylint: disable=broad-exception-caught
      await self._push({
          "type": "result",
          "id": rid,
          "ok": False,
          "error": f"{type(exc).__name__}: {exc}",
      })


@contextlib.asynccontextmanager
async def _open_session(mcp_servers: list[dict]):
  ws = FakeEvaluatorWS(mcp_servers)
  task = {
      "type": "task",
      "instruction": "Use the task MCP server if available.",
      "workdir": "/work",
      "mcp_servers": mcp_servers,
      "limits": {"agent_timeout_sec": 3600},
  }
  session = taskbridge.Session(ws, task)
  reader = asyncio.create_task(session._read())  # pylint: disable=protected-access
  try:
    yield session, ws
  finally:
    await ws.close()
    with contextlib.suppress(Exception):
      await asyncio.wait_for(reader, 2)


async def _relay_http(
    url: str,
    method: str = "POST",
    body: bytes = b"",
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
  parsed = urllib.parse.urlsplit(url)
  reader, writer = await asyncio.open_connection(parsed.hostname, parsed.port)
  try:
    req_headers = {
        "Host": f"{parsed.hostname}:{parsed.port}",
        "Content-Type": "application/json",
        "Content-Length": str(len(body)),
        "Connection": "close",
        **(headers or {}),
    }
    target = parsed.path + (f"?{parsed.query}" if parsed.query else "")
    raw = (
        f"{method} {target} HTTP/1.1\r\n"
        + "".join(f"{k}: {v}\r\n" for k, v in req_headers.items())
        + "\r\n"
    ).encode("latin-1") + body
    writer.write(raw)
    await writer.drain()
    head = await reader.readuntil(b"\r\n\r\n")
    lines = head[:-4].decode("latin-1").split("\r\n")
    status = int(lines[0].split(" ", 2)[1])
    resp_headers = {}
    for ln in lines[1:]:
      k, _, v = ln.partition(":")
      resp_headers[k.strip()] = v.strip()
    cl = next(
        (v for k, v in resp_headers.items() if k.lower() == "content-length"),
        None,
    )
    resp_body = (
        await reader.readexactly(int(cl))
        if cl is not None
        else await reader.read()
    )
    return status, resp_headers, resp_body
  finally:
    writer.close()


def _unused_local_url() -> str:
  with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
  return f"http://127.0.0.1:{port}/mcp"


@unittest.skipIf(serve is None, "serve.py dependencies are not installed")
class TaskMcpEndToEndTest(unittest.TestCase):

  def test_full_flow_list_and_call_json_and_sse(self):
    async def run():
      for use_sse in (False, True):
        async with FakeTaskMCPServer(sse=use_sse, page_size=2) as srv:
          servers = [{"name": "app", "url": srv.url}]
          async with _open_session(servers) as (session, ws):
            with tempfile.TemporaryDirectory() as tmp:
              home = pathlib.Path(tmp)
              async with taskbridge.Relay(session) as relay:
                with mock.patch.dict(
                    os.environ, {"MODEL_NAME": "gemini-4-neon"}, clear=False
                ):
                  await serve.configure(session, relay, home)
                cfg = json.loads(
                    (home / ".gemini" / "config" / "mcp_config.json").read_text()
                )
                agent_md = (
                    home / ".gemini" / "config" / "agents" / "task-agent.md"
                ).read_text()
                self.assertIn("task", cfg["mcpServers"])
                self.assertIn("app", cfg["mcpServers"])
                self.assertEqual(
                    list(cfg["mcpServers"]["app"]["tools"]),
                    ["echo_text", "large_text", "fail_tool"],
                )
                self.assertTrue(
                    all(
                        v == {"eager": True}
                        for v in cfg["mcpServers"]["app"]["tools"].values()
                    )
                )
                self.assertIn("`app` (3 tools, named mcp_app_<tool>)", agent_md)
                # agy's default per-call limit is 3 min; both entries must lift it
                # above the 600 s shell limit.
                for entry in ("task", "app"):
                  self.assertEqual(
                      cfg["mcpServers"][entry]["timeoutSeconds"],
                      serve.MCP_CALL_TIMEOUT_SEC,
                  )
                self.assertGreater(
                    serve.MCP_CALL_TIMEOUT_SEC, taskbridge.MAX_TIMEOUT_SEC
                )

                # Simulated agy client talking to the relay's serverUrl
                app_url = cfg["mcpServers"]["app"]["serverUrl"]
                st, hdrs, body = await _relay_http(
                    app_url,
                    body=json.dumps({
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {
                            "protocolVersion": "2025-06-18",
                            "capabilities": {},
                            "clientInfo": {"name": "agy", "version": "1.0"},
                        },
                    }).encode(),
                )
                self.assertEqual(st, 200)
                sid = next(
                    v for k, v in hdrs.items() if k.lower() == "mcp-session-id"
                )
                self.assertEqual(sid, srv.session_id)

                st_n, _, _ = await _relay_http(
                    app_url,
                    body=json.dumps({
                        "jsonrpc": "2.0",
                        "method": "notifications/initialized",
                    }).encode(),
                    headers={
                        "Mcp-Session-Id": sid,
                        "MCP-Protocol-Version": "2025-06-18",
                    },
                )
                self.assertEqual(st_n, 202)

                st_call, _, call_body = await _relay_http(
                    app_url,
                    body=json.dumps({
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {
                            "name": "echo_text",
                            "arguments": {"message": "hello"},
                        },
                    }).encode(),
                    headers={
                        "Mcp-Session-Id": sid,
                        "MCP-Protocol-Version": "2025-06-18",
                    },
                )
                self.assertEqual(st_call, 200)
                msgs = taskbridge.MCPClient.messages(call_body.decode("utf-8"))
                self.assertEqual(
                    msgs[0]["result"]["content"][0]["text"], "echo: hello"
                )
                # Verify MCP-Protocol-Version and Mcp-Session-Id reached the server
                last_hdrs = srv.received[-1]["headers"]
                self.assertEqual(last_hdrs.get("mcp-session-id"), sid)
                self.assertEqual(
                    last_hdrs.get("mcp-protocol-version"), "2025-06-18"
                )

                # Direct MCPClient call through Session.http
                client = taskbridge.MCPClient(session, srv.url)
                await client.initialize()
                tools = await client.list_tools()
                self.assertEqual(
                    [t["name"] for t in tools],
                    ["echo_text", "large_text", "fail_tool"],
                )
                res = await client.call_tool("echo_text", {"message": "world"})
                self.assertEqual(res["content"][0]["text"], "echo: world")
                self.assertTrue(
                    any("MCP server app: 3 tools" in lg for lg in ws.logs)
                )

    asyncio.run(run())

  def test_large_output_truncated_across_relay_and_client(self):
    async def run():
      for use_sse in (False, True):
        async with FakeTaskMCPServer(sse=use_sse) as srv:
          async with _open_session([{"name": "app", "url": srv.url}]) as (
              session,
              _,
          ):
            async with taskbridge.Relay(session) as relay:
              req = json.dumps({
                  "jsonrpc": "2.0",
                  "id": 1,
                  "method": "tools/call",
                  "params": {"name": "large_text", "arguments": {"size": 60_000}},
              }).encode()
              st, _, body = await _relay_http(relay.mcp_url("app"), body=req)
              self.assertEqual(st, 200)
              msgs = taskbridge.MCPClient.messages(body.decode("utf-8"))
              relay_text = msgs[0]["result"]["content"][0]["text"]
              self.assertLessEqual(
                  len(relay_text), taskbridge.DEFAULT_MCP_MAX_TEXT
              )
              self.assertTrue(relay_text.startswith("HEAD_"))
              self.assertTrue(relay_text.endswith("_TAIL"))
              self.assertIn("[truncated ", relay_text)

            client = taskbridge.MCPClient(session, srv.url)
            await client.initialize()
            res = await client.call_tool("large_text", {"size": 60_000})
            client_text = res["content"][0]["text"]
            self.assertLessEqual(
                len(client_text), taskbridge.DEFAULT_MCP_MAX_TEXT
            )
            self.assertIn("[truncated ", client_text)

    asyncio.run(run())

  def test_tool_error_modes_relay_and_client(self):
    async def run():
      async with FakeTaskMCPServer() as srv:
        async with _open_session([{"name": "app", "url": srv.url}]) as (
            session,
            _,
        ):
          async with taskbridge.Relay(session) as relay:
            # 1) tool-level isError=True
            st, _, body = await _relay_http(
                relay.mcp_url("app"),
                body=json.dumps({
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {
                        "name": "fail_tool",
                        "arguments": {"mode": "tool_error"},
                    },
                }).encode(),
            )
            self.assertEqual(st, 200)
            res = json.loads(body)["result"]
            self.assertTrue(res["isError"])
            self.assertIn("simulated error", res["content"][0]["text"])

            # 2) JSON-RPC error
            st_rpc, _, body_rpc = await _relay_http(
                relay.mcp_url("app"),
                body=json.dumps({
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "fail_tool",
                        "arguments": {"mode": "rpc_error"},
                    },
                }).encode(),
            )
            self.assertEqual(st_rpc, 200)
            self.assertEqual(json.loads(body_rpc)["error"]["code"], -32000)

            # 3) HTTP 500 error
            st_http, _, _ = await _relay_http(
                relay.mcp_url("app"),
                body=json.dumps({
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "fail_tool",
                        "arguments": {"mode": "http_error"},
                    },
                }).encode(),
            )
            self.assertEqual(st_http, 500)

          client = taskbridge.MCPClient(session, srv.url)
          await client.initialize()
          res_tool = await client.call_tool("fail_tool", {"mode": "tool_error"})
          self.assertTrue(res_tool["isError"])
          with self.assertRaises(taskbridge.MCPError):
            await client.call_tool("fail_tool", {"mode": "rpc_error"})
          with self.assertRaises(taskbridge.MCPError):
            await client.call_tool("fail_tool", {"mode": "http_error"})

    asyncio.run(run())

  def test_slow_server_timeouts_and_retry_recovery(self):
    async def run():
      # 1) Startup timeout via monkeypatched MCP_LIST_TIMEOUT_SEC
      async with FakeTaskMCPServer(delay_sec=2.0) as slow_srv:
        async with _open_session([{"name": "slow", "url": slow_srv.url}]) as (
            session,
            ws,
        ):
          with mock.patch.object(serve, "MCP_LIST_TIMEOUT_SEC", 1), \
              mock.patch.dict(
                  os.environ,
                  {"MODEL_NAME": "gemini-4-neon", "PLE_MCP_LIST_WAIT_SEC": "0"},
                  clear=False,
              ), \
              tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp)
            async with taskbridge.Relay(session) as relay:
              t0 = time.monotonic()
              await serve.configure(session, relay, home)
              elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 2.0)
            agent_md = (
                home / ".gemini" / "config" / "agents" / "task-agent.md"
            ).read_text()
            self.assertIn(
                "Unavailable MCP app(s) (could not connect at startup): `slow`.",
                agent_md,
            )
            self.assertTrue(
                any("MCP server slow: could not list its tools" in lg for lg in ws.logs)
            )

      # 2) MCPClient call_tool timeout (shortening default 300s)
      async with FakeTaskMCPServer(method_delays={"tools/call": 2.0}) as slow_call:
        async with _open_session([{"name": "slow", "url": slow_call.url}]) as (
            session,
            _,
        ):
          client = taskbridge.MCPClient(session, slow_call.url, timeout_sec=1)
          await client.initialize()
          t0 = time.monotonic()
          with self.assertRaises(taskbridge.TaskError):
            await client.call_tool("echo_text", {"message": "hi"})
          self.assertLess(time.monotonic() - t0, 2.0)

      # 3) Flaky startup recovers on retry
      async with FakeTaskMCPServer(fail_init_times=2) as flaky_srv:
        async with _open_session([{"name": "flaky", "url": flaky_srv.url}]) as (
            session,
            _,
        ):
          with mock.patch.object(serve, "MCP_LIST_WAIT_SEC", 0):
            names = await serve.mcp_tools(session, flaky_srv.url, total_wait=1)
          self.assertEqual(names, ["echo_text", "large_text", "fail_tool"])

    asyncio.run(run())

  def test_cancelled_session_aborts_mcp_tools_without_retrying(self):
    async def run():
      async with FakeTaskMCPServer(delay_sec=2.0) as srv:
        async with _open_session([{"name": "app", "url": srv.url}]) as (
            session,
            ws,
        ):
          with mock.patch.object(serve, "MCP_LIST_TIMEOUT_SEC", 5), \
              mock.patch.object(serve, "MCP_LIST_WAIT_SEC", 5):
            async def cancel_soon():
              await asyncio.sleep(0.05)
              await ws.cancel()

            canceller = asyncio.create_task(cancel_soon())
            t0 = time.monotonic()
            with self.assertRaises(taskbridge.Cancelled):
              await serve.mcp_tools(session, srv.url, total_wait=30)
            elapsed = time.monotonic() - t0
            await canceller
            self.assertLess(elapsed, 1.5)
            self.assertEqual(len(srv.received), 1)

    asyncio.run(run())

  def test_unreachable_server_does_not_break_other_tools(self):
    async def run():
      dead_url = _unused_local_url()
      async with FakeTaskMCPServer() as good_srv:
        servers = [
            {"name": "dead", "url": dead_url},
            {"name": "good", "url": good_srv.url},
        ]
        async with _open_session(servers) as (session, ws):
          with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp)
            async with taskbridge.Relay(session) as relay:
              with mock.patch.dict(
                  os.environ,
                  {"MODEL_NAME": "gemini-4-neon", "PLE_MCP_LIST_WAIT_SEC": "0"},
                  clear=False,
              ):
                await serve.configure(session, relay, home)
              cfg = json.loads(
                  (home / ".gemini" / "config" / "mcp_config.json").read_text()
              )
              agent_md = (
                  home / ".gemini" / "config" / "agents" / "task-agent.md"
              ).read_text()
              self.assertIn("task", cfg["mcpServers"])
              self.assertIn("good", cfg["mcpServers"])
              self.assertNotIn("dead", cfg["mcpServers"])
              self.assertIn(
                  "Unavailable MCP app(s) (could not connect at startup): `dead`.",
                  agent_md,
              )

              # Agent can still use task_mcp.py's /exec relay route
              st_exec, _, body_exec = await _relay_http(
                  f"{relay.url}/exec",
                  body=json.dumps({"command": "echo ok", "timeout_sec": 30}).encode(),
              )
              self.assertEqual(st_exec, 200)
              self.assertEqual(json.loads(body_exec)["output"], "ran:echo ok")

              # Calling the dead MCP server returns HTTP 400 without crashing the relay
              st_dead, _, body_dead = await _relay_http(
                  relay.mcp_url("dead"),
                  body=json.dumps({
                      "jsonrpc": "2.0",
                      "id": 1,
                      "method": "tools/list",
                  }).encode(),
              )
              self.assertEqual(st_dead, 400)
              self.assertIn("error", json.loads(body_dead))

              # Healthy MCP server continues working afterwards
              client = taskbridge.MCPClient(session, good_srv.url)
              await client.initialize()
              res = await client.call_tool("echo_text", {"message": "still ok"})
              self.assertEqual(res["content"][0]["text"], "echo: still ok")
              self.assertTrue(
                  any("MCP server dead: could not list its tools" in lg for lg in ws.logs)
              )

    asyncio.run(run())

  def test_server_named_task_shifts_bridge_to_task2(self):
    async def run():
      async with FakeTaskMCPServer() as srv:
        servers = [{"name": "task", "url": srv.url}]
        async with _open_session(servers) as (session, _):
          with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp)
            async with taskbridge.Relay(session) as relay:
              with mock.patch.dict(
                  os.environ, {"MODEL_NAME": "gemini-4-neon"}, clear=False
              ):
                await serve.configure(session, relay, home)
            cfg = json.loads(
                (home / ".gemini" / "config" / "mcp_config.json").read_text()
            )
            agent_md = (
                home / ".gemini" / "config" / "agents" / "task-agent.md"
            ).read_text()
            self.assertIn("task2", cfg["mcpServers"])
            self.assertIn("task", cfg["mcpServers"])
            self.assertIn("`mcp_task2_shell`", agent_md)
            self.assertIn("`task` (3 tools, named mcp_task_<tool>)", agent_md)

    asyncio.run(run())

  def test_under_threshold_keeps_mcp_config_and_bridge_unchanged(self):
    async def run():
      async with FakeTaskMCPServer(extra_tools=20) as srv:  # 23 tools; total 27 <= 100
        servers = [{"name": "app", "url": srv.url}]
        async with _open_session(servers) as (session, ws):
          with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp)
            async with taskbridge.Relay(session) as relay:
              with mock.patch.dict(
                  os.environ, {"MODEL_NAME": "gemini-4-neon"}, clear=False
              ):
                await serve.configure(session, relay, home)
            cfg = json.loads(
                (home / ".gemini" / "config" / "mcp_config.json").read_text()
            )
            agent_md = (
                home / ".gemini" / "config" / "agents" / "task-agent.md"
            ).read_text()
            self.assertIn("app", cfg["mcpServers"])
            self.assertEqual(
                list(cfg["mcpServers"]["task"]["tools"]),
                list(serve.TASK_TOOLS),
            )
            self.assertNotIn(
                "TASK_INDIRECT_SERVERS", cfg["mcpServers"]["task"]["env"]
            )
            self.assertNotIn("app_tools", agent_md)
            self.assertTrue(
                any("MCP server app: 23 tools (direct)" in lg for lg in ws.logs)
            )

    asyncio.run(run())

  def test_large_server_demoted_to_indirect_while_small_stays_direct(self):
    async def run():
      async with FakeTaskMCPServer() as small_srv, \
          FakeTaskMCPServer(extra_tools=147) as big_srv:
        servers = [
            {"name": "small", "url": small_srv.url},
            {"name": "big", "url": big_srv.url},
        ]
        async with _open_session(servers) as (session, ws):
          with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp)
            async with taskbridge.Relay(session) as relay:
              with mock.patch.dict(
                  os.environ, {"MODEL_NAME": "gemini-4-neon"}, clear=False
              ):
                await serve.configure(session, relay, home)
              cfg = json.loads(
                  (home / ".gemini" / "config" / "mcp_config.json").read_text()
              )
              agent_md = (
                  home / ".gemini" / "config" / "agents" / "task-agent.md"
              ).read_text()

              self.assertIn("small", cfg["mcpServers"])
              self.assertNotIn("big", cfg["mcpServers"])
              self.assertEqual(
                  list(cfg["mcpServers"]["task"]["tools"]),
                  list(serve.TASK_TOOLS + serve.INDIRECT_APP_TOOLS),
              )
              indirect_map = json.loads(
                  cfg["mcpServers"]["task"]["env"]["TASK_INDIRECT_SERVERS"]
              )
              self.assertEqual(indirect_map, {"big": relay.mcp_url("big")})
              self.assertIn("`small` (3 tools, named mcp_small_<tool>)", agent_md)
              self.assertIn("`big` (150 tools)", agent_md)
              self.assertIn("`mcp_task_app_tools`", agent_md)
              self.assertIn("`mcp_task_app_call`", agent_md)
              self.assertTrue(
                  any("MCP server small: 3 tools (direct)" in lg for lg in ws.logs)
              )
              self.assertTrue(
                  any("MCP server big: 150 tools (indirect)" in lg for lg in ws.logs)
              )

    asyncio.run(run())

  def test_indirect_app_tools_and_app_call_e2e(self):
    import task_mcp

    async def run():
      async with FakeTaskMCPServer(extra_tools=147, page_size=40) as big_srv:
        servers = [{"name": "big", "url": big_srv.url}]
        async with _open_session(servers) as (session, _):
          with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp)
            async with taskbridge.Relay(session) as relay:
              with mock.patch.dict(
                  os.environ, {"MODEL_NAME": "gemini-4-neon"}, clear=False
              ):
                await serve.configure(session, relay, home)
              cfg = json.loads(
                  (home / ".gemini" / "config" / "mcp_config.json").read_text()
              )
              indirect_map = json.loads(
                  cfg["mcpServers"]["task"]["env"]["TASK_INDIRECT_SERVERS"]
              )
              with mock.patch.object(task_mcp, "INDIRECT_SERVERS", indirect_map):
                self.assertEqual(
                    [t["name"] for t in task_mcp.available_tools()],
                    [t["name"] for t in task_mcp.TOOLS + task_mcp.APP_TOOLS],
                )

                # 1) app_tools list & filter & single-tool schema
                listed = await asyncio.to_thread(task_mcp.app_tools, "big")
                self.assertIn("Server `big`: 150 of 150 tool(s)", listed[0]["text"])
                self.assertIn("- tool_001:", listed[0]["text"])

                filtered = await asyncio.to_thread(
                    task_mcp.app_tools, "big", "ALPHA"
                )
                self.assertIn("matching 'ALPHA'", filtered[0]["text"])
                self.assertIn("- tool_002:", filtered[0]["text"])
                self.assertNotIn("- tool_001:", filtered[0]["text"])

                schema_out = await asyncio.to_thread(
                    task_mcp.app_tools, "big", "", "tool_002"
                )
                schema_obj = json.loads(schema_out[0]["text"])
                self.assertEqual(schema_obj["name"], "tool_002")
                self.assertEqual(
                    schema_obj["inputSchema"]["required"], ["value"]
                )

                # 2) app_call normal calls
                ok_echo = await asyncio.to_thread(
                    task_mcp.app_call, "big", "echo_text", {"message": "hello"}
                )
                self.assertFalse(ok_echo["isError"])
                self.assertEqual(ok_echo["content"][0]["text"], "echo: hello")

                ok_syn = await asyncio.to_thread(
                    task_mcp.app_call, "big", "tool_147", {"value": "abc"}
                )
                self.assertFalse(ok_syn["isError"])
                self.assertEqual(ok_syn["content"][0]["text"], "tool_147: abc")

                # 3) app_call error modes (tool_error, rpc_error, http_error)
                err_tool = await asyncio.to_thread(
                    task_mcp.app_call,
                    "big",
                    "fail_tool",
                    {"mode": "tool_error"},
                )
                self.assertTrue(err_tool["isError"])
                self.assertIn("simulated error", err_tool["content"][0]["text"])

                for mode in ("rpc_error", "http_error"):
                  sent: list[dict] = []
                  with mock.patch.object(task_mcp, "send", sent.append):
                    await asyncio.to_thread(
                        task_mcp.call,
                        99,
                        {
                            "name": "app_call",
                            "arguments": {
                                "server": "big",
                                "tool": "fail_tool",
                                "arguments": {"mode": mode},
                            },
                        },
                    )
                  self.assertTrue(sent[0]["result"]["isError"])

                # 4) app_call large output truncation
                with mock.patch.object(task_mcp, "MAX_TEXT", 500):
                  big_res = await asyncio.to_thread(
                      task_mcp.app_call, "big", "large_text", {"size": 2000}
                  )
                out_text = big_res["content"][0]["text"]
                self.assertLessEqual(len(out_text), 500)
                self.assertTrue(out_text.startswith("HEAD_"))
                self.assertTrue(out_text.endswith("_TAIL"))
                self.assertIn("[truncated ", out_text)

    asyncio.run(run())

  def test_indirect_unreachable_server_does_not_break_other_tools(self):
    import task_mcp

    async def run():
      dead_url = _unused_local_url()
      async with FakeTaskMCPServer() as good_srv:
        servers = [
            {"name": "good", "url": good_srv.url},
            {"name": "bigdead", "url": dead_url},
        ]
        async with _open_session(servers) as (session, _):
          async with taskbridge.Relay(session) as relay:
            indirect_map = {"bigdead": relay.mcp_url("bigdead")}
            with mock.patch.object(task_mcp, "INDIRECT_SERVERS", indirect_map):
              sent: list[dict] = []
              with mock.patch.object(task_mcp, "send", sent.append):
                await asyncio.to_thread(
                    task_mcp.call,
                    1,
                    {
                        "name": "app_call",
                        "arguments": {
                            "server": "bigdead",
                            "tool": "echo_text",
                            "arguments": {"message": "hi"},
                        },
                    },
                )
              self.assertTrue(sent[0]["result"]["isError"])

              # Task container /exec and healthy direct MCP server still work
              st_exec, _, body_exec = await _relay_http(
                  f"{relay.url}/exec",
                  body=json.dumps(
                      {"command": "echo ok", "timeout_sec": 30}
                  ).encode(),
              )
              self.assertEqual(st_exec, 200)
              self.assertEqual(json.loads(body_exec)["output"], "ran:echo ok")

              client = taskbridge.MCPClient(session, good_srv.url)
              await client.initialize()
              res = await client.call_tool("echo_text", {"message": "still ok"})
              self.assertEqual(res["content"][0]["text"], "echo: still ok")

    asyncio.run(run())


if __name__ == "__main__":
  unittest.main()
