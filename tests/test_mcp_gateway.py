"""In-process fake Streamable-HTTP MCP gateway tests."""

import asyncio
import contextlib
import json
import os
import pathlib
import tempfile
import unittest
from unittest import mock

try:  # serve.py and taskbridge need websockets
  import serve
  import taskbridge
except ImportError:
  serve = None
  taskbridge = None


def _make_tools(prefix, count, with_rich_schema=False):
  """Builds generic MCP tool definitions for testing."""
  tools = []
  for i in range(count):
    if with_rich_schema:
      schema = {
          "type": "object",
          "properties": {
              "project_id": {
                  "type": "string",
                  "description": "Identifier of the target workspace item.",
              },
              "query": {
                  "type": "string",
                  "description": "Filter or search expression.",
              },
              "limit": {
                  "type": "integer",
                  "description": "Maximum number of records to return.",
              },
              "include_archived": {
                  "type": "boolean",
                  "description": "Whether to include archived entries.",
              },
          },
          "required": ["project_id"],
      }
      desc = (
          f"Perform operation {i} on the {prefix} service, returning"
          " structured records or status details."
      )
    else:
      schema = {"type": "object", "properties": {"x": {"type": "string"}}}
      desc = f"{prefix} tool {i}"
    tools.append({
        "name": f"{prefix}_tool_{i:02d}",
        "description": desc,
        "inputSchema": schema,
    })
  return tools


class FakeMCPServer:
  """Minimal in-process Streamable-HTTP JSON-RPC MCP server."""

  def __init__(
      self,
      tools,
      *,
      sse=False,
      page_size=0,
      fail_times=0,
      never_answer=False,
      hang=False,
      tool_result_text="ok",
  ):
    self.tools = list(tools)
    self.sse = sse
    self.page_size = page_size
    self.fail_times = fail_times
    self.never_answer = never_answer
    self.hang = hang
    self.tool_result_text = tool_result_text
    self.requests = 0
    self.session_id = "fake-session-1"
    self._server = None
    self.url = ""

  async def __aenter__(self):
    self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
    port = self._server.sockets[0].getsockname()[1]
    self.url = f"http://127.0.0.1:{port}/mcp"
    return self

  async def __aexit__(self, *exc):
    self._server.close()
    with contextlib.suppress(Exception):
      await asyncio.wait_for(self._server.wait_closed(), 2)

  async def _handle(self, reader, writer):
    try:
      head = await reader.readuntil(b"\r\n\r\n")
      lines = head[:-4].decode("latin-1").split("\r\n")
      method, _, _ = lines[0].split(" ", 2)
      headers = {}
      for ln in lines[1:]:
        k, _, v = ln.partition(":")
        headers[k.strip().lower()] = v.strip()
      length = int(headers.get("content-length") or 0)
      body = await reader.readexactly(length) if length else b""

      self.requests += 1
      if method.upper() == "GET":
        await self._send(writer, 405, {"Allow": "POST"}, b"")
        return
      if self.hang:
        await asyncio.sleep(5)
        return
      if self.never_answer or self.requests <= self.fail_times:
        await self._send(
            writer, 503, {"Content-Type": "text/plain"}, b"starting up"
        )
        return

      msg = json.loads(body.decode("utf-8"))
      if "id" not in msg:
        await self._send(
            writer, 202, {"Mcp-Session-Id": self.session_id}, b""
        )
        return

      rpc_method = msg.get("method")
      params = msg.get("params") or {}
      if rpc_method == "initialize":
        result = {
            "protocolVersion": "2025-06-18",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "fake-mcp", "version": "1.0"},
        }
      elif rpc_method == "tools/list":
        if self.page_size > 0:
          offset = int(params.get("cursor") or 0)
          chunk = self.tools[offset : offset + self.page_size]
          nxt = offset + self.page_size
          result = {"tools": chunk}
          if nxt < len(self.tools):
            result["nextCursor"] = str(nxt)
        else:
          result = {"tools": self.tools}
      elif rpc_method == "tools/call":
        result = {
            "content": [{"type": "text", "text": self.tool_result_text}],
            "isError": False,
        }
      else:
        payload = json.dumps({
            "jsonrpc": "2.0",
            "id": msg["id"],
            "error": {"code": -32601, "message": f"unknown {rpc_method}"},
        }).encode("utf-8")
        await self._send(
            writer,
            200,
            {"Content-Type": "application/json", "Mcp-Session-Id": self.session_id},
            payload,
        )
        return

      rpc_resp = {"jsonrpc": "2.0", "id": msg["id"], "result": result}
      if self.sse:
        payload = (
            f"event: message\ndata: {json.dumps(rpc_resp)}\n\n"
        ).encode("utf-8")
        ct = "text/event-stream"
      else:
        payload = json.dumps(rpc_resp).encode("utf-8")
        ct = "application/json"
      await self._send(
          writer,
          200,
          {"Content-Type": ct, "Mcp-Session-Id": self.session_id},
          payload,
      )
    except Exception:  # pylint: disable=broad-exception-caught
      pass
    finally:
      writer.close()

  async def _send(self, writer, status, headers, payload):
    reasons = {200: "OK", 202: "Accepted", 405: "Method Not Allowed", 503: "Service Unavailable"}
    out = {**headers, "Content-Length": str(len(payload)), "Connection": "close"}
    head = (
        f"HTTP/1.1 {status} {reasons.get(status, 'OK')}\r\n"
        + "".join(f"{k}: {v}\r\n" for k, v in out.items())
        + "\r\n"
    ).encode("latin-1")
    writer.write(head + payload)
    await writer.drain()


class FakeHttpSession:
  """Minimal Session stand-in that dispatches `http()` to local servers."""

  def __init__(self, mcp_servers, workdir="/work", left=3600):
    self.mcp_servers = mcp_servers
    self.workdir = workdir
    self._left = left
    self.logs = []

  def time_left(self):
    return self._left

  async def log(self, text):
    self.logs.append(text)

  async def http(self, url, method="POST", headers=None, body=b"", timeout_sec=120):
    if not taskbridge.mcp_allows(url, self.mcp_servers):
      raise taskbridge.TaskError(f"http: {url} not allowed")
    import urllib.parse
    parsed = urllib.parse.urlsplit(url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 80
    target = parsed.path + (f"?{parsed.query}" if parsed.query else "")
    req_headers = {
        "Host": f"{host}:{port}",
        "Content-Length": str(len(body)),
        "Connection": "close",
        **(headers or {}),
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
        if cl is not None:
          resp_body = await reader.readexactly(int(cl))
        else:
          resp_body = await reader.read()
        return {
            "status": status,
            "headers": resp_headers,
            "body": resp_body,
            "truncated": False,
        }
      finally:
        writer.close()

    try:
      return await asyncio.wait_for(_exchange(), timeout=timeout_sec)
    except asyncio.TimeoutError as exc:
      raise taskbridge.TaskError(f"http timeout after {timeout_sec}s") from exc


async def _local_http_post(url, body, headers=None):
  """Sends a real HTTP/1.1 POST to `taskbridge.Relay` over localhost."""
  import urllib.parse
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
    raw = (
        f"POST {parsed.path} HTTP/1.1\r\n"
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
    resp_body = await reader.readexactly(int(cl)) if cl is not None else await reader.read()
    return status, resp_headers, resp_body
  finally:
    writer.close()


@unittest.skipIf(serve is None, "serve.py dependencies are not installed")
class FakeMcpGatewayTest(unittest.TestCase):

  def test_normal_tools_list_json_and_sse_paginated(self):
    async def run():
      tools_a = _make_tools("alpha", 5)
      tools_b = _make_tools("beta", 4)
      async with FakeMCPServer(tools_a, sse=False, page_size=2) as srv_a, \
          FakeMCPServer(tools_b, sse=True, page_size=2) as srv_b:
        servers = [
            {"name": "alpha", "url": srv_a.url},
            {"name": "beta", "url": srv_b.url},
        ]
        session = FakeHttpSession(servers)
        with tempfile.TemporaryDirectory() as tmp:
          home = pathlib.Path(tmp)
          async with taskbridge.Relay(session) as relay:
            with mock.patch.dict(
                os.environ,
                {"MODEL_NAME": "gemini-4-neon", "PLE_MAX_EAGER_TOOLS": "200"},
                clear=False,
            ):
              await serve.configure(session, relay, home)
          cfg = json.loads(
              (home / ".gemini" / "config" / "mcp_config.json").read_text()
          )
          agent_md = (
              home / ".gemini" / "config" / "agents" / "task-agent.md"
          ).read_text()
        return cfg, agent_md

    cfg, agent_md = asyncio.run(run())
    self.assertEqual(
        list(cfg["mcpServers"]["alpha"]["tools"]),
        [f"alpha_tool_{i:02d}" for i in range(5)],
    )
    self.assertEqual(
        list(cfg["mcpServers"]["beta"]["tools"]),
        [f"beta_tool_{i:02d}" for i in range(4)],
    )
    self.assertIn("`alpha` (5 tools", agent_md)
    self.assertIn("`beta` (4 tools", agent_md)
    self.assertNotIn("Unavailable", agent_md)

  def test_fails_n_times_then_succeeds(self):
    async def run():
      tools = _make_tools("flaky", 3)
      async with FakeMCPServer(tools, fail_times=3) as srv:
        session = FakeHttpSession([{"name": "flaky", "url": srv.url}])
        saved_wait = serve.MCP_LIST_WAIT_SEC
        serve.MCP_LIST_WAIT_SEC = 0
        try:
          names = await serve.mcp_tools(session, srv.url, total_wait=1)
        finally:
          serve.MCP_LIST_WAIT_SEC = saved_wait
        return names, srv.requests

    names, requests = asyncio.run(run())
    self.assertEqual(names, ["flaky_tool_00", "flaky_tool_01", "flaky_tool_02"])
    self.assertGreaterEqual(requests, 5)

  def test_never_answers_is_reported_not_silently_dropped(self):
    async def run():
      ok_tools = _make_tools("good", 2)
      async with FakeMCPServer([], never_answer=True) as dead_srv, \
          FakeMCPServer(ok_tools) as good_srv:
        servers = [
            {"name": "dead", "url": dead_srv.url},
            {"name": "good", "url": good_srv.url},
        ]
        session = FakeHttpSession(servers)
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
        return cfg, agent_md, session.logs

    cfg, agent_md, logs = asyncio.run(run())
    self.assertIn("good", cfg["mcpServers"])
    self.assertNotIn("dead", cfg["mcpServers"])
    self.assertTrue(
        any("MCP server dead: could not list its tools" in lg for lg in logs)
    )
    self.assertIn("Unavailable MCP app(s) (could not connect at startup): `dead`.", agent_md)

  def test_hanging_server_times_out_and_is_reported(self):
    async def run():
      async with FakeMCPServer([], hang=True) as hang_srv:
        session = FakeHttpSession([{"name": "hung", "url": hang_srv.url}])
        saved_timeout = serve.MCP_LIST_TIMEOUT_SEC
        serve.MCP_LIST_TIMEOUT_SEC = 0.05
        try:
          with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp)
            async with taskbridge.Relay(session) as relay:
              with mock.patch.dict(
                  os.environ,
                  {"MODEL_NAME": "gemini-4-neon", "PLE_MCP_LIST_WAIT_SEC": "0"},
                  clear=False,
              ):
                await serve.configure(session, relay, home)
            agent_md = (
                home / ".gemini" / "config" / "agents" / "task-agent.md"
            ).read_text()
        finally:
          serve.MCP_LIST_TIMEOUT_SEC = saved_timeout
        return agent_md, session.logs

    agent_md, logs = asyncio.run(run())
    self.assertTrue(
        any("MCP server hung: could not list its tools" in lg for lg in logs)
    )
    self.assertIn("`hung`", agent_md)

  def test_very_large_tool_result_is_truncated_over_relay_and_client(self):
    big_text = "HEAD_MARKER_" + ("Z" * 200_000) + "_TAIL_MARKER"

    async def run():
      tools = _make_tools("big", 1)
      for use_sse in (False, True):
        async with FakeMCPServer(
            tools, sse=use_sse, tool_result_text=big_text
        ) as srv:
          session = FakeHttpSession([{"name": "big", "url": srv.url}])
          async with taskbridge.Relay(
              session, max_mcp_text=12_000
          ) as relay:
            req = json.dumps({
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "big_tool_00", "arguments": {}},
            }).encode("utf-8")
            status, headers, body = await _local_http_post(
                relay.mcp_url("big"), req
            )
            self.assertEqual(status, 200)
            msgs = taskbridge.MCPClient.messages(body.decode("utf-8"))
            relay_text = msgs[0]["result"]["content"][0]["text"]
            self.assertLessEqual(len(relay_text), 12_000)
            self.assertTrue(relay_text.startswith("HEAD_MARKER_"))
            self.assertTrue(relay_text.endswith("_TAIL_MARKER"))
            self.assertIn("[truncated ", relay_text)

          client = taskbridge.MCPClient(session, srv.url, max_text=12_000)
          await client.initialize()
          listed = await client.list_tools()
          self.assertEqual(len(listed), 1)
          res = await client.call_tool("big_tool_00", {})
          client_text = res["content"][0]["text"]
          self.assertLessEqual(len(client_text), 12_000)
          self.assertIn("[truncated ", client_text)

    asyncio.run(run())

  def test_several_servers_with_many_tools_prints_schema_size(self):
    async def run():
      servers_ctx = [
          FakeMCPServer(_make_tools(f"app{i}", 25, with_rich_schema=True))
          for i in range(5)
      ]
      async with contextlib.AsyncExitStack() as stack:
        srvs = [await stack.enter_async_context(s) for s in servers_ctx]
        descriptors = [
            {"name": f"app{i}", "url": srv.url} for i, srv in enumerate(srvs)
        ]
        session = FakeHttpSession(descriptors)
        with tempfile.TemporaryDirectory() as tmp:
          home = pathlib.Path(tmp)
          async with taskbridge.Relay(session) as relay:
            with mock.patch.dict(
                os.environ,
                {"MODEL_NAME": "gemini-4-neon", "PLE_MAX_EAGER_TOOLS": "200"},
                clear=False,
            ):
              await serve.configure(session, relay, home)
          cfg = json.loads(
              (home / ".gemini" / "config" / "mcp_config.json").read_text()
          )
        combined = []
        for srv in srvs:
          client = taskbridge.MCPClient(session, srv.url)
          await client.initialize()
          combined.extend(await client.list_tools())
        return cfg, combined

    cfg, combined = asyncio.run(run())
    self.assertEqual(len(combined), 125)
    for i in range(5):
      self.assertIn(f"app{i}", cfg["mcpServers"])
      self.assertEqual(len(cfg["mcpServers"][f"app{i}"]["tools"]), 25)
    schema_chars = len(json.dumps(combined))
    approx_tokens = schema_chars / 4.0
    print(
        f"Combined MCP schema size (5 servers, {len(combined)} tools): "
        f"{schema_chars} chars (~{approx_tokens:.0f} tokens at chars/4)"
    )
    self.assertGreater(schema_chars, 0)


if __name__ == "__main__":
  unittest.main()
