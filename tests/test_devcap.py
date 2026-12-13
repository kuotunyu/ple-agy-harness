import os
import unittest

try:
  import taskbridge
except (ImportError, SyntaxError):  # needs Python 3.10+ and websockets
  taskbridge = None


@unittest.skipIf(taskbridge is None, "taskbridge needs Python 3.10+")
class DevCapTest(unittest.TestCase):

  def tearDown(self):
    os.environ.pop("PLE_DEV_MAX_SEC", None)

  def session(self, limit):
    task = {"instruction": "x", "limits": {"agent_timeout_sec": limit}}
    return taskbridge.Session(None, task)

  def test_task_limit_applies_without_the_dev_cap(self):
    self.assertAlmostEqual(self.session(21600).time_left(), 21600, delta=5)

  def test_dev_cap_only_shortens(self):
    os.environ["PLE_DEV_MAX_SEC"] = "5400"
    self.assertAlmostEqual(self.session(21600).time_left(), 5400, delta=5)
    self.assertAlmostEqual(self.session(1800).time_left(), 1800, delta=5)
    os.environ["PLE_DEV_MAX_SEC"] = "junk"
    self.assertAlmostEqual(self.session(1800).time_left(), 1800, delta=5)


if __name__ == "__main__":
  unittest.main()
