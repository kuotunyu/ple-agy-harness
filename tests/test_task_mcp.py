import os
import re
import unittest

os.environ.setdefault("TASK_RELAY_URL", "http://127.0.0.1:9")  # never called
try:  # task_mcp.py needs the host venv; task containers lack it
  import task_mcp
except ImportError:
  task_mcp = None


@unittest.skipIf(task_mcp is None, "task_mcp.py dependencies are not installed")
class LongShellOutputTest(unittest.TestCase):

  def setUp(self):
    self.calls = []
    self.saved_relay = task_mcp.relay

    def relay(route, **fields):
      self.calls.append((route, fields.get("command") or fields.get("path")))
      if route == "exec":
        marker = re.search(r"PLE_\w+:", fields["command"])[0]
        return {"ok": True, "exit_code": 0,
                "output": f"{marker}{len(self.output)}\n{self.output[:32000]}"}
      return {"ok": True, "size": 1}
    task_mcp.relay = relay

  def tearDown(self):
    task_mcp.relay = self.saved_relay

  def test_cut_output_is_saved_and_pointed_to(self):
    self.output = "row\n" * (task_mcp.MAX_TEXT // 2)
    text = task_mcp.shell("cat big.csv")[0]["text"]
    path = re.search(r"/tmp/plekit-out/shell/out_\d+_[0-9a-f]+_\d+\.txt", text)[0]
    self.assertIn(f"> {path} 2>&1", self.calls[0][1])
    self.assertEqual(len(self.calls), 1)
    self.assertIn(f"{len(self.output)} bytes", text)
    self.assertEqual(text.split("\n", 1)[1], self.output[:8000])
    self.assertLess(len(text), task_mcp.MAX_TEXT + 400)

  def test_short_output_is_not_saved(self):
    self.output = "ok\n"
    text = task_mcp.shell("echo ok")[0]["text"]
    self.assertEqual(text, "exit_code=0\nok\n")
    self.assertEqual(len(self.calls), 1)


def _png(width=2, height=2, corrupt_crc=False, bad_data=False):
  import struct
  import zlib

  def chunk(kind, body):
    crc = zlib.crc32(kind + body) & 0xFFFFFFFF
    if corrupt_crc and kind == b"IDAT":
      crc ^= 1
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", crc)
  raw = b"".join(b"\x00" + b"\xff\x00\x00" * width for _ in range(height))
  data = b"not zlib at all" if bad_data else zlib.compress(raw)
  return (b"\x89PNG\r\n\x1a\n"
          + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
          + chunk(b"IDAT", data) + chunk(b"IEND", b""))


@unittest.skipIf(task_mcp is None, "task_mcp.py dependencies are not installed")
class ImageCheckTest(unittest.TestCase):

  def test_valid_png_passes(self):
    self.assertIsNone(task_mcp.image_problem(_png(), "image/png"))

  def test_broken_pngs_are_caught(self):
    self.assertIn("CRC", task_mcp.image_problem(_png(corrupt_crc=True),
                                                "image/png"))
    self.assertIn("decompress", task_mcp.image_problem(_png(bad_data=True),
                                                       "image/png"))
    self.assertIn("IEND", task_mcp.image_problem(_png()[:-12], "image/png"))

  def test_truncated_jpeg_is_caught(self):
    self.assertIsNotNone(task_mcp.image_problem(b"\xff\xd8\xff\xe0abc",
                                                "image/jpeg"))
    self.assertIsNone(task_mcp.image_problem(b"\xff\xd8\xff\xe0abc\xff\xd9",
                                             "image/jpeg"))

  def test_a_broken_image_is_described_not_sent(self):
    saved = task_mcp.read_bytes
    task_mcp.read_bytes = lambda path: _png(corrupt_crc=True)
    try:
      content = task_mcp.read_file("/tmp/crop.png")
    finally:
      task_mcp.read_bytes = saved
    self.assertEqual([c["type"] for c in content], ["text"])
    self.assertIn("not a valid image/png image", content[0]["text"])


@unittest.skipIf(task_mcp is None, "task_mcp.py dependencies are not installed")
class ReadFileTruncationTest(unittest.TestCase):

  def setUp(self):
    self.saved_read_bytes = task_mcp.read_bytes
    self.saved_max_text = task_mcp.MAX_TEXT
    self.raw = b""
    task_mcp.read_bytes = lambda path: self.raw

  def tearDown(self):
    task_mcp.read_bytes = self.saved_read_bytes
    task_mcp.MAX_TEXT = self.saved_max_text

  def test_short_file_is_returned_in_full(self):
    task_mcp.MAX_TEXT = 200
    self.raw = b"alpha\nbeta\ngamma\n"
    out = task_mcp.read_file("/tmp/short.txt")[0]["text"]
    self.assertEqual(out, "     1\talpha\n     2\tbeta\n     3\tgamma")
    self.assertNotIn("[truncated:", out)

  def test_exact_max_text_file_is_not_truncated(self):
    lines = ["line-01", "line-02", "line-03"]
    formatted = "\n".join(f"{n:6d}\t{s}" for n, s in enumerate(lines, 1))
    task_mcp.MAX_TEXT = len(formatted)
    self.raw = ("\n".join(lines) + "\n").encode()
    out = task_mcp.read_file("/tmp/exact.txt")[0]["text"]
    self.assertEqual(out, formatted)
    self.assertNotIn("[truncated:", out)

  def test_over_max_text_truncates_at_last_complete_line(self):
    lines = [f"row-{i:02d}-payload" for i in range(1, 11)]
    self.raw = ("\n".join(lines) + "\n").encode()
    # Allow 3 formatted lines, plus a few extra chars that do not fit line 4.
    first_three = "\n".join(f"{n:6d}\t{lines[n - 1]}" for n in range(1, 4))
    task_mcp.MAX_TEXT = len(first_three) + 5
    out = task_mcp.read_file("/tmp/long.txt")[0]["text"]
    body, _, notice = out.rpartition("\n")
    self.assertLessEqual(len(body), task_mcp.MAX_TEXT)
    self.assertEqual(body, first_three)
    self.assertEqual(
        notice,
        "[truncated: showing lines 1-3 of 10; call read_file with offset=4 to continue]",
    )

  def test_offset_continues_through_entire_file(self):
    import re
    lines = [f"item-{i:02d}" for i in range(1, 10)]
    self.raw = ("\n".join(lines) + "\n").encode()
    # Fit 3 lines per page.
    page_three = "\n".join(f"{n:6d}\t{lines[n - 1]}" for n in range(1, 4))
    task_mcp.MAX_TEXT = len(page_three)
    collected = []
    offset = 1
    while True:
      out = task_mcp.read_file("/tmp/paged.txt", offset=offset)[0]["text"]
      m = re.search(
          r"\n\[truncated: showing lines \d+-(\d+) of 9;"
          r" call read_file with offset=(\d+) to continue\]$",
          out,
      )
      if m:
        body = out[: m.start()]
        collected.extend(body.splitlines())
        self.assertEqual(int(m.group(2)), int(m.group(1)) + 1)
        offset = int(m.group(2))
      else:
        body = re.sub(r"\n\[lines \d+-\d+ of 9\]$", "", out)
        collected.extend(body.splitlines())
        break
    expected = [f"{n:6d}\t{s}" for n, s in enumerate(lines, 1)]
    self.assertEqual(collected, expected)

  def test_single_line_exceeding_max_text(self):
    task_mcp.MAX_TEXT = 30
    self.raw = b"A" * 100 + b"\n"
    out = task_mcp.read_file("/tmp/one_long.txt")[0]["text"]
    first_line, _, notice = out.partition("\n")
    self.assertEqual(first_line, f"{1:6d}\t" + ("A" * (30 - 7)))
    self.assertIn("[truncated: line 1 exceeds 30 chars", notice)
    self.assertIn("line 1 of 1", notice)
    self.assertNotIn("offset=", notice)

    # With a second line, the notice points to offset=2 and offset=2 reads it.
    self.raw = b"B" * 100 + b"\nsecond\n"
    out2 = task_mcp.read_file("/tmp/two_lines.txt")[0]["text"]
    self.assertIn("call read_file with offset=2 to continue]", out2)
    tail = task_mcp.read_file("/tmp/two_lines.txt", offset=2)[0]["text"]
    self.assertEqual(tail, "     2\tsecond\n[lines 2-2 of 2]")


if __name__ == "__main__":
  unittest.main()
