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

"""Stdio MCP server exposing task container tools via `taskbridge.Relay`.

`agy` runs in the serve container and uses these MCP tools (`shell`,
`read_file`, `write_file`, `edit_file`) to interact with the task container over
`TASK_RELAY_URL`.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import shlex
from concurrent import futures
import itertools
import json
import os
import posixpath
import struct
import sys
import threading
from typing import Any
import urllib.error
import urllib.request
import zlib

# taskbridge.py sits beside this file, a folder python -I leaves off sys.path.
sys.path.append(os.path.dirname(os.path.abspath(__file__)))
import taskbridge  # pylint: disable=g-import-not-at-top,g-bad-import-order

RELAY = os.environ["TASK_RELAY_URL"]
WORKDIR = os.environ.get("TASK_WORKDIR", "/")
# characters of one tool result; serve.py lowers it through TASK_MAX_TEXT
MAX_TEXT = int(os.environ.get("TASK_MAX_TEXT") or 40_000)
MAX_IMAGE = 5 << 20
MAX_EXPANDED = 64 << 20
_image_lock = threading.Lock()
SHELL_OUT_DIR = "/tmp/plekit-out/shell"
SHELL_PREVIEW = 8000
_run_id = f"{os.getpid()}_{secrets.token_hex(8)}"
_outputs = itertools.count(1)
IMAGE_MAGIC = {
    b"\x89PNG": "image/png",
    b"\xff\xd8\xff": "image/jpeg",
    b"GIF8": "image/gif",
    b"RIFF": "image/webp",
}
# the relay is local: skip any HTTP proxy
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
# write_file and edit_file take turns, so concurrent edits cannot undo each
# other
_files = threading.Lock()


def _load_indirect_servers() -> dict[str, str]:
  """Loads indirect MCP server name -> relay URL mapping from environment."""
  raw = os.environ.get("TASK_INDIRECT_SERVERS", "").strip()
  if not raw:
    return {}
  try:
    data = json.loads(raw)
  except ValueError:
    return {}
  if not isinstance(data, dict):
    return {}
  return {
      str(k): str(v)
      for k, v in data.items()
      if isinstance(k, str) and k and isinstance(v, str) and v
  }


INDIRECT_SERVERS: dict[str, str] = _load_indirect_servers()


def _schema(props: dict[str, Any], required: list[str]) -> dict[str, Any]:
  """Builds a JSON Schema object definition for an MCP tool.

  Args:
    props: Mapping of property names to JSON Schema definitions.
    required: List of required property names.

  Returns:
    A JSON Schema dictionary of type `object`.
  """
  return {"type": "object", "properties": props, "required": required}


TOOLS = [
    {
        "name": "shell",
        "description": (
            "Run a bash command in the task's Linux container (no internet)"
            " and return its exit code and output. Every call starts in"
            f" {WORKDIR}; a cd does not carry over. Use it to inspect files,"
            " run python3 and other installed tools, and check your"
            " deliverables."
        ),
        "inputSchema": _schema(
            {
                "command": {"type": "string"},
                "timeout_sec": {
                    "type": "integer",
                    "description": "default 600, at most 600 or the remaining task time minus 2s",
                },
            },
            ["command"],
        ),
    },
    {
        "name": "read_file",
        "description": (
            "Read a file from the task container: text comes back with line"
            " numbers, png/jpeg/gif/webp images come back as images. Use offset"
            " and limit to page through long files."
        ),
        "inputSchema": _schema(
            {
                "path": {"type": "string"},
                "offset": {
                    "type": "integer",
                    "description": "first line to return, from 1",
                },
                "limit": {
                    "type": "integer",
                    "description": "number of lines (default 2000)",
                },
            },
            ["path"],
        ),
    },
    {
        "name": "write_file",
        "description": (
            "Write a text file in the task container, replacing it if it exists"
            " and creating its parent directories."
        ),
        "inputSchema": _schema(
            {"path": {"type": "string"}, "content": {"type": "string"}},
            ["path", "content"],
        ),
    },
    {
        "name": "edit_file",
        "description": (
            "Replace text in a file in the task container. old_text must appear"
            " exactly once, unless replace_all is true."
        ),
        "inputSchema": _schema(
            {
                "path": {"type": "string"},
                "old_text": {"type": "string"},
                "new_text": {"type": "string"},
                "replace_all": {"type": "boolean"},
            },
            ["path", "old_text", "new_text"],
        ),
    },
]

APP_TOOLS = [
    {
        "name": "app_tools",
        "description": (
            "List tools offered by an indirect MCP app server (name and"
            " one-line description). Use `filter` for a case-insensitive"
            " substring match, or pass `name` to get one tool's full input"
            " schema."
        ),
        "inputSchema": _schema(
            {
                "server": {"type": "string"},
                "filter": {
                    "type": "string",
                    "description": "case-insensitive substring filter",
                },
                "name": {
                    "type": "string",
                    "description": "exact tool name to return full inputSchema",
                },
            },
            ["server"],
        ),
    },
    {
        "name": "app_call",
        "description": (
            "Call a tool on an indirect MCP app server through the local relay."
        ),
        "inputSchema": _schema(
            {
                "server": {"type": "string"},
                "tool": {"type": "string"},
                "arguments": {
                    "type": "object",
                    "description": "JSON arguments object for the tool",
                },
            },
            ["server", "tool"],
        ),
    },
]


def available_tools() -> list[dict[str, Any]]:
  """Returns the MCP tools exposed by this bridge server."""
  return TOOLS + APP_TOOLS if INDIRECT_SERVERS else TOOLS


def relay(route: str, **fields: Any) -> dict[str, Any]:
  """Posts a JSON request to the local taskbridge relay.

  Args:
    route: Relay endpoint route (`exec`, `read_file`, or `write_file`).
    **fields: JSON payload fields to include in the request body.

  Returns:
    The parsed JSON response dictionary from the relay.
  """
  req = urllib.request.Request(
      f"{RELAY}/{route}",
      data=json.dumps(fields).encode(),
      method="POST",
      headers={"Content-Type": "application/json"},
  )
  with OPENER.open(req, timeout=2 if route == "feedback" else 900) as resp:
    return json.loads(resp.read())


def resolve(path: str) -> str:
  """Resolves `path` against `WORKDIR` and normalizes it.

  Args:
    path: Absolute or workdir-relative container path.

  Returns:
    The normalized absolute POSIX path in the container.
  """
  return posixpath.normpath(
      path if path.startswith("/") else posixpath.join(WORKDIR, path)
  )


def clip(content: str) -> str:
  """Truncates `content` in the middle if it exceeds `MAX_TEXT` characters.

  Args:
    content: Text string to clip.

  Returns:
    The original string if within `MAX_TEXT`, or a middle-truncated string.
  """
  if len(content) <= MAX_TEXT:
    return content
  return (
      content[: MAX_TEXT // 2]
      + f"\n[... {len(content) - MAX_TEXT} characters cut ...]\n"
      + content[-MAX_TEXT // 2 :]
  )


def read_bytes(path: str) -> bytes:
  """Reads the full contents of `path` from the task container via the relay.

  Args:
    path: Absolute path inside the task container.

  Returns:
    Raw file bytes.

  Raises:
    ValueError: If the file cannot be read or exceeds the 10 MB read limit.
  """
  r = relay("read_file", path=path)
  if not r.get("ok"):
    raise ValueError(r.get("error") or f"could not read {path}")
  if r.get("truncated"):
    raise ValueError(
        f"{path} is {r.get('size')} bytes, over the 10 MB a read returns; work"
        " on it with shell"
    )
  return base64.b64decode(r["content_b64"])


def write_bytes(path: str, data: bytes) -> int:
  """Writes `data` to `path` in the task container via the relay.

  Args:
    path: Absolute path inside the task container.
    data: Raw bytes to write.

  Returns:
    The number of bytes written.

  Raises:
    ValueError: If the relay reports a write failure.
  """
  r = relay(
      "write_file",
      path=path,
      content_b64=base64.b64encode(data).decode(),
      append=False,
  )
  if not r.get("ok"):
    raise ValueError(r.get("error") or f"could not write {path}")
  return r.get("size", len(data))


def text(message: str) -> list[dict[str, Any]]:
  """Wraps `message` in an MCP text content block list.

  Args:
    message: Text content to return from a tool call.

  Returns:
    A single-element list containing the MCP text content block.
  """
  return [{"type": "text", "text": message}]


def shell(command: str, timeout_sec: int = 600) -> list[dict[str, Any]]:
  """Runs a bash command in the task container and formats the output for MCP.

  Args:
    command: Bash command string to execute.
    timeout_sec: Maximum execution time in seconds (up to `MAX_TIMEOUT_SEC`).

  Returns:
    An MCP content list with the command's exit code and clipped output.

  Raises:
    ValueError: If the relay rejects the `exec` request.
  """
  tag = f"{_run_id}_{next(_outputs)}"
  path = f"{SHELL_OUT_DIR}/out_{tag}.txt"
  # Redirect before exec can discard the middle. Keep shell syntax (including
  # heredocs and exit) in a subshell. Use a byte window for UTF-8 previews.
  marker = f"PLE_{tag}:"
  preview = (
      f'n=$(wc -c < {path}) || exit 1\n'
      f'printf "{marker}%s\\n" "$n"\n'
      f'head -c {4 * SHELL_PREVIEW} {path}\n'
  )
  script = (
      f"mkdir -p {SHELL_OUT_DIR} || exit 1\n"
      f"(eval {shlex.quote(command)}) > {path} 2>&1\nrc=$?\n"
      + preview
      + f'if [ "$n" -le {SHELL_PREVIEW} ]; then rm -f {path}; fi\n'
      'exit "$rc"'
  )
  r = relay("exec", command=script, timeout_sec=taskbridge.positive_int(
      timeout_sec, taskbridge.MAX_TIMEOUT_SEC, taskbridge.MAX_TIMEOUT_SEC))
  if not r.get("ok", True):
    raise ValueError(r.get("error"))
  timed = bool(r.get("timed_out"))
  status = f"exit_code={r.get('exit_code')}" + (" (timed out)" if timed else "")
  output = r.get("output") or ""
  if timed and not output.startswith(marker):
    try:
      partial = relay("exec", command=preview, timeout_sec=10)
      if (partial.get("output") or "").startswith(marker):
        output = partial["output"]
    except Exception:
      pass  # retain the original timeout even when the task has expired
  header, _, body = output.partition("\n")
  size = header.removeprefix(marker)
  if header.startswith(marker) and size.isdigit() and len(size) < 20:
    if int(size) > SHELL_PREVIEW or timed:
      label = "partial capture" if timed else "saved"
      next_line = 1 + body[:SHELL_PREVIEW].count("\n")
      status += (
          f" ({label}: {size} bytes at {path}; use read_file(path='{path}',"
          f" offset={next_line}, limit=100) or grep -n PATTERN {path})"
      )
    return text(status + "\n" + body[:SHELL_PREVIEW])
  if r.get("truncated") or len(output) > SHELL_PREVIEW:
    status += " (middle lost; rerun with output redirected to a file)"
  if timed:
    status += f" (check for partial output at {path})"
  return text(status + "\n" + output[:SHELL_PREVIEW])


def image_problem(data: bytes, mime: str) -> str | None:
  """Checks that an image is well formed before it goes to the model.

  Hand-written encoders (an agent writing PNG chunks itself) easily produce
  files a viewer might tolerate but the model service rejects, and the
  rejection ends the whole conversation.

  Returns:
    A short description of the first problem found, or None if it looks valid.
  """
  if mime == "image/png":
    pos, idat, seen = 8, [], []
    while pos + 12 <= len(data):
      size = struct.unpack(">I", data[pos : pos + 4])[0]
      kind = data[pos + 4 : pos + 8]
      body = data[pos + 8 : pos + 8 + size]
      crc = data[pos + 8 + size : pos + 12 + size]
      if len(body) < size or len(crc) < 4:
        return f"chunk {kind!r} runs past the end of the file"
      if zlib.crc32(kind + body) & 0xFFFFFFFF != struct.unpack(">I", crc)[0]:
        return f"chunk {kind!r} has a bad CRC"
      seen.append(kind)
      if kind == b"IDAT":
        idat.append(body)
      pos += 12 + size
      if kind == b"IEND":
        break
    if not seen or seen[0] != b"IHDR":
      return "no IHDR chunk first"
    if seen[-1] != b"IEND":
      return "no IEND chunk"
    if len(data) < 33 or data[8:12] != struct.pack(">I", 13):
      return "invalid IHDR"
    width, height, depth, color = struct.unpack(">IIBB", data[16:26])
    if not width or not height:
      return "zero width or height"
    try:
      channels = {0: 1, 2: 3, 3: 4, 4: 2, 6: 4}.get(color)
      if channels is None or depth not in (1, 2, 4, 8, 16):
        return "invalid color type or bit depth"
      too_large = "over 64 MiB expanded; crop or downscale in the task container first"
      if height * (1 + width * channels * (2 if depth == 16 else 1)) > MAX_EXPANDED:
        return too_large
      decoder = zlib.decompressobj()
      left = MAX_EXPANDED
      for chunk in idat:
        while chunk:
          left -= len(decoder.decompress(chunk, min(left + 1, 1 << 20)))
          if left < 0:
            return too_large
          chunk = decoder.unconsumed_tail
      if not decoder.eof:
        return "image data does not decompress completely"
    except zlib.error as exc:
      return f"image data does not decompress ({exc})"
    return None
  if mime == "image/jpeg":
    if not data.rstrip(b"\x00").endswith(b"\xff\xd9"):
      return "no end-of-image marker"
    return None
  if mime == "image/gif":
    if not data.rstrip(b"\x00").endswith(b";"):
      return "no GIF trailer"
    return None
  if mime == "image/webp":
    if struct.unpack("<I", data[4:8])[0] + 8 > len(data):
      return "RIFF size is larger than the file"
  return None


def read_file(
    path: str, offset: int = 1, limit: int = 2000
) -> list[dict[str, Any]]:
  """Reads a text or image file from the task container.

  Args:
    path: Path to the file inside the task container.
    offset: 1-based starting line number for text files.
    limit: Maximum number of lines to return for text files.

  Returns:
    An MCP content list containing numbered text lines or base64 image data.
  """
  path = resolve(path)
  data = read_bytes(path)
  mime = next(
      (m for magic, m in IMAGE_MAGIC.items() if data.startswith(magic)), None
  )
  if mime and (mime != "image/webp" or data[8:12] == b"WEBP"):
    if len(data) > MAX_IMAGE:
      return text(
          f"{path} is a {len(data)}-byte image, too large to view; downscale it"
          " first"
      )
    with _image_lock:
      problem = image_problem(data, mime)
      if problem and "64 MiB" in problem:
        return text(f"{path}: {problem}.")
      if problem:
        # a malformed image makes the model service reject the whole
        # conversation, so it is never sent
        return text(
            f"{path} is not a valid {mime} image ({problem}); it was not shown."
            " Re-save it with PIL or matplotlib (or another standard tool) and"
            " read it again, or check its content in code."
        )
      return [
          {
              "type": "image",
              "data": base64.b64encode(data).decode(),
              "mimeType": mime,
          },
          {"type": "text", "text": f"{path} ({mime}, {len(data)} bytes)"},
      ]
  if b"\x00" in data[:8192]:
    return text(
        f"{path} is a binary file of {len(data)} bytes; inspect or convert it"
        " with shell commands"
    )
  lines = data.decode("utf-8", "replace").splitlines()
  start = taskbridge.positive_int(offset, 1)
  if not lines:
    return text(f"{path} is empty")
  if start > len(lines):
    return text(
        f"{path} has {len(lines)} line{'' if len(lines) == 1 else 's'}; offset"
        f" {start} is past the end"
    )
  shown = lines[start - 1 : start - 1 + taskbridge.positive_int(limit, 2000)]
  formatted = [f"{n:6d}\t{line}" for n, line in enumerate(shown, start)]
  body = "\n".join(formatted)
  if len(body) <= MAX_TEXT:
    more = (
        f"\n[lines {start}-{start + len(shown) - 1} of {len(lines)}]"
        if len(shown) < len(lines)
        else ""
    )
    return text(body + more)
  kept: list[str] = []
  used = 0
  for fline in formatted:
    add = len(fline) + (1 if kept else 0)
    if used + add > MAX_TEXT:
      break
    kept.append(fline)
    used += add
  if kept:
    end = start + len(kept) - 1
    note = (
        f"\n[truncated: showing lines {start}-{end} of {len(lines)};"
        f" call read_file with offset={end + 1} to continue]"
    )
    return text("\n".join(kept) + note)
  cont = (
      f"; call read_file with offset={start + 1} to continue"
      if start < len(lines)
      else ""
  )
  note = (
      f"\n[truncated: line {start} exceeds {MAX_TEXT} chars"
      f" (showing first {MAX_TEXT} chars of line {start} of {len(lines)})"
      f"{cont}]"
  )
  return text(formatted[0][:MAX_TEXT] + note)


def write_file(path: str, content: str) -> list[dict[str, Any]]:
  """Writes a UTF-8 text file to `path` in the task container.

  Args:
    path: Destination file path inside the task container.
    content: Text content to write.

  Returns:
    An MCP content list confirming the number of bytes written.
  """
  path = resolve(path)
  with _files:
    return text(f"wrote {write_bytes(path, content.encode())} bytes to {path}")


def edit_file(
    path: str, old_text: str, new_text: str, replace_all: bool = False
) -> list[dict[str, Any]]:
  """Replaces `old_text` with `new_text` in a file inside the task container.

  Args:
    path: Target file path inside the task container.
    old_text: Existing substring to search for.
    new_text: Replacement string.
    replace_all: Whether to replace all occurrences instead of requiring one.

  Returns:
    An MCP content list reporting the number of replacements made.

  Raises:
    ValueError: If `old_text` is not found, or appears multiple times when
      `replace_all` is `False`.
  """
  path = resolve(path)
  with _files:
    current = read_bytes(path).decode("utf-8")
    count = current.count(old_text) if old_text else 0
    if count == 0:
      raise ValueError(f"old_text was not found in {path}")
    if count > 1 and not replace_all:
      raise ValueError(
          f"old_text appears {count} times in {path}; give more context or set"
          " replace_all"
      )
    write_bytes(
        path,
        current.replace(old_text, new_text, -1 if replace_all else 1).encode(),
    )
  return text(f"replaced {count if replace_all else 1} occurrence(s) in {path}")


HANDLERS = {
    "shell": shell,
    "read_file": read_file,
    "write_file": write_file,
    "edit_file": edit_file,
}


class _RelayMCPClient:
  """Synchronous Streamable-HTTP MCP client talking to an indirect server via Relay."""

  def __init__(self, url: str):
    self.url = url
    self.headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    self._ids = itertools.count(1)
    self._lock = threading.Lock()
    self._initialized = False
    self._tools: list[dict[str, Any]] | None = None

  def _post(
      self,
      method: str,
      params: dict[str, Any] | None = None,
      notify: bool = False,
  ) -> dict[str, Any] | None:
    message: dict[str, Any] = {
        "jsonrpc": "2.0",
        "method": method,
        **({"params": params} if params is not None else {}),
    }
    if not notify:
      message["id"] = next(self._ids)
    req = urllib.request.Request(
        self.url,
        data=json.dumps(message).encode("utf-8"),
        method="POST",
        headers=dict(self.headers),
    )
    try:
      with OPENER.open(req, timeout=taskbridge.MAX_TIMEOUT_SEC + 60) as resp:
        for key, value in resp.headers.items():
          if key.lower() == "mcp-session-id":
            self.headers["Mcp-Session-Id"] = value
        if notify:
          return None
        body = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
      err_body = exc.read().decode("utf-8", "replace")[:300]
      raise ValueError(f"{method}: HTTP {exc.code}: {err_body!r}") from None
    for answer in taskbridge.MCPClient.messages(body):
      if answer.get("id") == message["id"]:
        if "error" in answer:
          raise ValueError(f"{method}: {answer['error']}")
        return (
            answer["result"] if isinstance(answer.get("result"), dict) else {}
        )
    raise ValueError(f"{method}: no answer in {body[:300]!r}")

  def _ensure_initialized(self) -> None:
    with self._lock:
      self._ensure_initialized_locked()

  def list_tools(self, max_pages: int = 100) -> list[dict[str, Any]]:
    with self._lock:
      if self._tools is not None:
        return self._tools
      self._ensure_initialized_locked()
      tools: list[dict[str, Any]] = []
      cursor = None
      for _ in range(max_pages):
        page = (
            self._post("tools/list", {"cursor": cursor} if cursor else {}) or {}
        )
        found = page.get("tools") if isinstance(page.get("tools"), list) else []
        tools += [
            {
                **t,
                "description": str(t.get("description") or ""),
                "inputSchema": (
                    t["inputSchema"]
                    if isinstance(t.get("inputSchema"), dict)
                    else {}
                ),
            }
            for t in found
            if isinstance(t, dict)
            and isinstance(t.get("name"), str)
            and t["name"]
        ]
        cursor = page.get("nextCursor")
        if not cursor:
          break
      self._tools = tools
      return tools

  def _ensure_initialized_locked(self) -> None:
    if self._initialized:
      return
    result = self._post(
        "initialize",
        {
            "protocolVersion": taskbridge.MCPClient.VERSION,
            "capabilities": {},
            "clientInfo": {"name": "task-mcp", "version": "1.0"},
        },
    )
    version = (result or {}).get("protocolVersion")
    self.headers["MCP-Protocol-Version"] = (
        version
        if isinstance(version, str) and version
        else taskbridge.MCPClient.VERSION
    )
    self._post("notifications/initialized", notify=True)
    self._initialized = True

  def call_tool(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    self._ensure_initialized()
    return (
        self._post("tools/call", {"name": tool, "arguments": arguments}) or {}
    )


_mcp_clients: dict[tuple[str, str], _RelayMCPClient] = {}
_mcp_clients_lock = threading.Lock()


def _get_mcp_client(server: str) -> _RelayMCPClient:
  url = INDIRECT_SERVERS.get(server)
  if not url:
    available = ", ".join(sorted(INDIRECT_SERVERS)) or "none"
    raise ValueError(
        f"unknown indirect MCP server {server!r} (available: {available})"
    )
  key = (server, url)
  with _mcp_clients_lock:
    client = _mcp_clients.get(key)
    if client is None:
      client = _RelayMCPClient(url)
      _mcp_clients[key] = client
    return client


def app_tools(
    server: str, filter: str = "", name: str = ""
) -> list[dict[str, Any]]:
  """Lists tools on an indirect MCP server, or returns one tool's schema."""
  tools = _get_mcp_client(server).list_tools()
  if name:
    match = next((t for t in tools if t["name"] == name), None)
    if match is None:
      raise ValueError(f"tool {name!r} not found on server {server!r}")
    return text(
        clip(
            json.dumps(
                {
                    "name": match["name"],
                    "description": match["description"],
                    "inputSchema": match["inputSchema"],
                },
                indent=2,
            )
        )
    )
  needle = (filter or "").strip().lower()
  matches = [
      t
      for t in tools
      if not needle
      or needle in t["name"].lower()
      or needle in t["description"].lower()
  ]
  header = f"Server `{server}`: {len(matches)} of {len(tools)} tool(s)"
  if needle:
    header += f" matching {filter!r}"
  lines = [header]
  for t in matches:
    desc = t["description"].splitlines()[0] if t["description"] else ""
    one_line = " ".join(desc.split())
    lines.append(f"- {t['name']}: {one_line}" if one_line else f"- {t['name']}")
  return text(clip("\n".join(lines)))


def app_call(
    server: str, tool: str, arguments: dict[str, Any] | None = None
) -> dict[str, Any]:
  """Calls a tool on an indirect MCP server via the local relay."""
  if arguments is None:
    arguments = {}
  if not isinstance(arguments, dict):
    raise ValueError("arguments must be a JSON object")
  res = _get_mcp_client(server).call_tool(tool, arguments)
  clipped, _ = taskbridge.truncate_mcp_result(res or {}, MAX_TEXT)
  content = clipped.get("content")
  if not isinstance(content, list):
    content = text(clip(json.dumps(clipped)))
  return {"content": content, "isError": bool(clipped.get("isError", False))}


APP_HANDLERS = {
    "app_tools": app_tools,
    "app_call": app_call,
}
_out = threading.Lock()


def send(message: dict[str, Any]) -> None:
  """Writes a JSON-RPC message line to stdout under a lock.

  Args:
    message: JSON-RPC response dictionary.
  """
  with _out:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def call(rid: Any, params: dict[str, Any]) -> None:
  """Executes a `tools/call` request and sends the JSON-RPC response.

  Args:
    rid: JSON-RPC request ID.
    params: Request `params` dictionary containing `name` and `arguments`.
  """
  name, args = params.get("name"), params.get("arguments") or {}
  try:
    handler = HANDLERS.get(name)
    if handler is None and INDIRECT_SERVERS:
      handler = APP_HANDLERS.get(name)
    if handler is None:
      raise ValueError(f"unknown tool {name}")
    res = handler(**args)
    if isinstance(res, dict) and "content" in res:
      result = {
          "content": res["content"],
          "isError": bool(res.get("isError", False)),
      }
    else:
      result = {"content": res, "isError": False}
    failed = result["isError"]
    if name == "shell":
      header = result["content"][0]["text"].split("\n", 1)[0]
      failed = header.split()[0] != "exit_code=0" or "(timed out)" in header
  except Exception as exc:  # pylint: disable=broad-exception-caught
    message = (
        str(exc)
        if isinstance(exc, ValueError)
        else f"{type(exc).__name__}: {exc}"
    )
    failed = True
    result = {"content": text(f"error: {message}"), "isError": True}
  if os.environ.get("TASK_FEEDBACK") == "1":
    try:
      key = ""
      if name == "shell":
        key = hashlib.sha256(args["command"].strip().encode()).hexdigest()
      elif name == "write_file":
        key = posixpath.normpath(resolve(args["path"]))
      note = relay("feedback", name=name, key=key, failed=failed).get("note")
      if note:
        result["content"].extend(text(note))
    except Exception:
      pass  # optional hints never turn a completed tool into a failure
  send({"jsonrpc": "2.0", "id": rid, "result": result})


def error(rid: Any, code: int, message: str) -> None:
  """Sends a JSON-RPC error response to stdout.

  Args:
    rid: JSON-RPC request ID (or `None` if unknown).
    code: JSON-RPC numeric error code.
    message: Human-readable error message.
  """
  send(
      {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}
  )


def handle(pool: futures.ThreadPoolExecutor, req: Any) -> None:
  """Dispatches a single JSON-RPC message read from stdin.

  Executes `tools/call` in `pool` so long-running commands do not block
  subsequent requests. Ignores notifications and returns an Invalid Request
  error for non-dict messages.

  Args:
    pool: Thread pool executor for running tool calls concurrently.
    req: Parsed JSON-RPC request message.
  """
  if not isinstance(req, dict):
    error(None, -32600, "invalid request: not a JSON object")
    return
  rid, method = req.get("id"), req.get("method")
  if rid is None:
    return
  params = req.get("params") if isinstance(req.get("params"), dict) else {}
  if method == "initialize":
    version = params.get("protocolVersion", "2025-06-18")
    send({
        "jsonrpc": "2.0",
        "id": rid,
        "result": {
            "protocolVersion": version,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "task", "version": "1"},
        },
    })
  elif method == "tools/list":
    send({"jsonrpc": "2.0", "id": rid, "result": {"tools": available_tools()}})
  elif method == "tools/call":
    pool.submit(call, rid, params)
  elif method == "ping":
    send({"jsonrpc": "2.0", "id": rid, "result": {}})
  else:
    error(rid, -32601, f"unknown method {method}")


def main() -> None:
  """Reads JSON-RPC lines from stdin and dispatches them until EOF."""
  pool = futures.ThreadPoolExecutor(4)
  for line in sys.stdin:
    if not line.strip():
      continue
    try:
      msg = json.loads(line)
    except ValueError:
      error(None, -32700, "parse error: not JSON")
      continue
    for req in msg if isinstance(msg, list) and msg else [msg]:
      handle(pool, req)


if __name__ == "__main__":
  main()
