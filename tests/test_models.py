"""The Gemini 4 models are agy catalog models: their slug is name + effort, not a custom gemini-api entry."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import serve  # noqa: E402


class ModelSlugTest(unittest.TestCase):

  def test_gemini4_models_use_catalog_slug(self):
    for name in ("gemini-4-neon", "gemini-4-carbon", "gemini-4-hydrogen", "gemini-4-argon"):
      with mock.patch.dict(os.environ, {"MODEL_NAME": name}, clear=False):
        os.environ.pop("AGY_MODEL", None)
        self.assertIsNone(serve.custom_model())
        self.assertEqual(serve.model_slug(), "%s-%s" % (name, serve.EFFORT))

  def test_unknown_model_is_custom(self):
    with mock.patch.dict(os.environ, {"MODEL_NAME": "some-other-model"}, clear=False):
      os.environ.pop("AGY_MODEL", None)
      self.assertIsNotNone(serve.custom_model())


if __name__ == "__main__":
  unittest.main()
