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

"""Minimal Streamable-HTTP MCP server for tests, using only the stdlib."""

from __future__ import annotations

import asyncio
import contextlib
import json
from typing import Any


TOOLS: list[dict[str, Any]] = [
    {
        "name": "echo_text",
        "description": "Echoes the supplied message as a text content block.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "message": {"type": "string", "description": "Text to echo."},
            },
            "required": ["message"],
        },
    },
    {
        "name": "large_text",
        "description": "Returns a text payload larger than DEFAULT_MCP_MAX_TEXT.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "size": {
                    "type": "integer",
                    "description": "Number of filler characters (default 50000).",
                },
            },
        },
    },
    {
        "name": "fail_tool",
        "description": "Simulates a tool-level, JSON-RPC, or HTTP 500 error.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "description": "One of tool_error, rpc_error, or http_error.",
                },
            },
        },
    },
]

_REASONS = {
    200: "OK",
    202: "Accepted",
    400: "Bad Request",
    405: "Method Not Allowed",
    500: "Internal Server Error",
    503: "Service Unavailable",
}


class FakeTaskMCPServer:
  """In-process Streamable-HTTP JSON-RPC 2.0 MCP server for E2E tests."""

  def __init__(
      self,
      *,
      sse: bool = False,
      page_size: int = 0,
      delay_sec: float = 0.0,
      method_delays: dict[str, float] | None = None,
      fail_init_times: int = 0,
      session_id: str = "fake-task-session-1",
      extra_tools: int = 0,
  ):
    self.sse = sse
    self.page_size = page_size
    self.delay_sec = delay_sec
    self.method_delays = dict(method_delays or {})
    self.fail_init_times = fail_init_times
    self.session_id = session_id
    self.tools: list[dict[str, Any]] = list(TOOLS) + [
        {
            "name": f"tool_{i:03d}",
            "description": (
                f"Synthetic tool {i:03d} for"
                f" {'alpha' if i % 2 == 0 else 'beta'} operations."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "value": {
                        "type": "string",
                        "description": f"Input value for tool_{i:03d}.",
                    },
                },
                "required": ["value"],
            },
        }
        for i in range(1, extra_tools + 1)
    ]
    self._extra_names = {t["name"] for t in self.tools[len(TOOLS) :]}
    self.received: list[dict[str, Any]] = []
    self._server: asyncio.AbstractServer | None = None
    self.url = ""

  async def __aenter__(self) -> FakeTaskMCPServer:
    self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
    port = self._server.sockets[0].getsockname()[1]
    self.url = f"http://127.0.0.1:{port}/mcp"
    return self

  async def __aexit__(self, *exc: Any) -> None:
    if self._server is not None:
      self._server.close()
      with contextlib.suppress(Exception):
        await asyncio.wait_for(self._server.wait_closed(), 2)

  async def _handle(
      self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
  ) -> None:
    try:
      head = await reader.readuntil(b"\r\n\r\n")
      lines = head[:-4].decode("latin-1").split("\r\n")
      method, target, _ = lines[0].split(" ", 2)
      headers: dict[str, str] = {}
      for ln in lines[1:]:
        k, _, v = ln.partition(":")
        headers[k.strip().lower()] = v.strip()
      length = int(headers.get("content-length") or 0)
      body = await reader.readexactly(length) if length else b""

      if method.upper() == "GET":
        self.received.append({
            "method": "GET",
            "path": target,
            "headers": headers,
            "body": None,
        })
        await self._send(writer, 405, {"Allow": "POST"}, b"")
        return

      try:
        msg = json.loads(body.decode("utf-8")) if body else {}
      except ValueError:
        self.received.append({
            "method": method.upper(),
            "path": target,
            "headers": headers,
            "body": body.decode("utf-8", "replace"),
        })
        await self._send(
            writer,
            400,
            {"Content-Type": "application/json"},
            b'{"error": "invalid json"}',
        )
        return

      self.received.append({
          "method": method.upper(),
          "path": target,
          "headers": headers,
          "body": msg,
      })

      if len(self.received) <= self.fail_init_times:
        await self._send(
            writer, 503, {"Content-Type": "text/plain"}, b"starting up"
        )
        return

      rpc_method = msg.get("method") if isinstance(msg, dict) else None
      delay = self.method_delays.get(str(rpc_method or ""), self.delay_sec)
      if delay > 0:
        await asyncio.sleep(delay)

      if not isinstance(msg, dict) or "id" not in msg:
        await self._send(
            writer, 202, {"Mcp-Session-Id": self.session_id}, b""
        )
        return

      rid = msg["id"]
      params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

      if rpc_method == "initialize":
        result = {
            "protocolVersion": "2025-06-18",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "fake-task-mcp", "version": "1.0"},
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
          result = {"tools": list(self.tools)}
      elif rpc_method == "tools/call":
        tool_name = params.get("name")
        args = params.get("arguments") or {}
        if tool_name == "echo_text":
          result = {
              "content": [
                  {"type": "text", "text": f"echo: {args.get('message', '')}"}
              ],
              "isError": False,
          }
        elif tool_name == "large_text":
          size = int(args.get("size", 50_000))
          result = {
              "content": [
                  {"type": "text", "text": "HEAD_" + ("x" * size) + "_TAIL"}
              ],
              "isError": False,
          }
        elif tool_name == "fail_tool":
          mode = args.get("mode", "tool_error")
          if mode == "http_error":
            await self._send(
                writer,
                500,
                {"Content-Type": "application/json"},
                json.dumps({"error": "simulated http 500"}).encode("utf-8"),
            )
            return
          if mode == "rpc_error":
            await self._send_rpc(
                writer,
                {
                    "jsonrpc": "2.0",
                    "id": rid,
                    "error": {"code": -32000, "message": "simulated rpc error"},
                },
            )
            return
          result = {
              "content": [
                  {"type": "text", "text": "tool failed: simulated error"}
              ],
              "isError": True,
          }
        elif tool_name in self._extra_names:
          result = {
              "content": [
                  {"type": "text", "text": f"{tool_name}: {args.get('value', '')}"}
              ],
              "isError": False,
          }
        else:
          await self._send_rpc(
              writer,
              {
                  "jsonrpc": "2.0",
                  "id": rid,
                  "error": {"code": -32602, "message": f"unknown tool: {tool_name}"},
              },
          )
          return
      else:
        await self._send_rpc(
            writer,
            {
                "jsonrpc": "2.0",
                "id": rid,
                "error": {"code": -32601, "message": f"unknown method: {rpc_method}"},
            },
        )
        return

      await self._send_rpc(writer, {"jsonrpc": "2.0", "id": rid, "result": result})
    except Exception:  # pylint: disable=broad-exception-caught
      pass
    finally:
      writer.close()

  async def _send_rpc(
      self, writer: asyncio.StreamWriter, rpc_resp: dict[str, Any]
  ) -> None:
    if self.sse:
      payload = f"event: message\ndata: {json.dumps(rpc_resp)}\n\n".encode("utf-8")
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

  async def _send(
      self,
      writer: asyncio.StreamWriter,
      status: int,
      headers: dict[str, str],
      payload: bytes,
  ) -> None:
    out = {**headers, "Content-Length": str(len(payload)), "Connection": "close"}
    head = (
        f"HTTP/1.1 {status} {_REASONS.get(status, 'OK')}\r\n"
        + "".join(f"{k}: {v}\r\n" for k, v in out.items())
        + "\r\n"
    ).encode("latin-1")
    writer.write(head + payload)
    await writer.drain()
