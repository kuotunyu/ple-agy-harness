import json
import os
import subprocess
import sys
import tempfile
import unittest

from plekit import probe

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(os.path.dirname(HERE), "plekit", "probe.py")


class ProbeTest(unittest.TestCase):

  def test_has_required_keys(self):
    result = probe.probe()
    for key in ("python", "platform", "cpu_count", "memory_mb", "disk",
                "commands", "modules"):
      self.assertIn(key, result)
    self.assertIn("total", result["memory_mb"])
    self.assertTrue(result["disk"])

  def test_python_version_matches_interpreter(self):
    result = probe.probe()
    self.assertEqual(result["python"]["version"],
                     "%d.%d.%d" % sys.version_info[:3])

  def test_missing_and_present_modules(self):
    result = probe.probe(
        extra_modules=("definitely_not_a_module_xyz", "json"))
    self.assertIsNone(result["modules"]["definitely_not_a_module_xyz"])
    self.assertTrue(result["modules"]["json"])

  def test_missing_command_is_none(self):
    result = probe.probe(extra_commands=("definitely-not-a-command-xyz",))
    self.assertIsNone(result["commands"]["definitely-not-a-command-xyz"])

  def test_markdown_is_short_and_mentions_python(self):
    text = probe.format_markdown(probe.probe())
    self.assertIn("Python", text)
    self.assertLessEqual(len(text.splitlines()), 80)

  def test_cli_writes_json(self):
    with tempfile.TemporaryDirectory() as out:
      self.assertEqual(probe.main(["--out", out]), 0)
      with open(os.path.join(out, "probe.json")) as f:
        self.assertIn("python", json.load(f))

  def test_runs_as_a_plain_script(self):
    with tempfile.TemporaryDirectory() as out:
      # Bytes, not text: the summary may hold paths the console codec cannot decode.
      done = subprocess.run([sys.executable, SCRIPT, "--out", out],
                            capture_output=True)
      self.assertEqual(done.returncode, 0,
                       done.stderr.decode("utf-8", "replace"))
      self.assertTrue(os.path.exists(os.path.join(out, "probe.json")))


if __name__ == "__main__":
  unittest.main()
