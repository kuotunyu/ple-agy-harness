"""Reports what the current container offers: interpreter, CPU, memory, tools.

  python3 probe.py [--out DIR]

Writes DIR/probe.json and prints a short summary. Modules are detected without
importing them.
"""

import argparse
import importlib.util
import os
import platform
import shutil
import sys
import tempfile

try:
  from . import _common as common
except ImportError:  # run as a plain script
  sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
  import _common as common

COMMANDS = (
    "python3", "pip", "pip3", "pdftotext", "pdftoppm", "pdfinfo", "qpdf", "gs",
    "tesseract", "libreoffice", "soffice", "unoconv", "pandoc", "convert",
    "magick", "FreeCADCmd", "freecadcmd", "gmsh", "fds", "git", "node", "java",
    "gcc", "make", "zip", "unzip", "7z", "jq", "curl", "wget", "sqlite3", "dot")

MODULES = (
    "numpy", "scipy", "pandas", "sympy", "matplotlib", "openpyxl", "xlsxwriter",
    "xlrd", "pycel", "formulas", "docx", "pptx", "pypdf", "PyPDF2", "fitz",
    "pdfplumber", "pdfminer", "reportlab", "ezdxf", "ifcopenshell", "FreeCAD",
    "shapely", "trimesh", "networkx", "pint", "ortools", "pulp", "cvxpy", "PIL",
    "cv2", "pytesseract", "yaml", "lxml", "bs4", "requests", "CoolProp",
    "fluids", "ht", "pandapower", "pvlib", "Pynite", "sectionproperties")

# Import name -> distribution name, where they differ.
_DIST = {
    "docx": "python-docx", "pptx": "python-pptx", "fitz": "PyMuPDF",
    "PIL": "Pillow", "cv2": "opencv-python", "yaml": "PyYAML",
    "bs4": "beautifulsoup4", "pdfminer": "pdfminer.six", "Pynite": "PyNiteFEA"}


def _module_version(name):
  """Returns a module's version, "present" if unknown, or None if absent."""
  try:
    spec = importlib.util.find_spec(name)
  except (ImportError, ValueError, AttributeError):
    spec = None
  if spec is None:
    return None
  try:
    from importlib import metadata
  except ImportError:
    return "present"
  for dist in (_DIST.get(name, name), name):
    try:
      return metadata.version(dist)
    except Exception:  # pylint: disable=broad-except
      continue
  return "present"


def _memory_mb():
  """Reads total and available memory from /proc/meminfo when it exists."""
  out = {"total": None, "available": None}
  try:
    with open("/proc/meminfo") as f:
      for line in f:
        key, _, rest = line.partition(":")
        if key == "MemTotal":
          out["total"] = int(rest.split()[0]) // 1024
        elif key == "MemAvailable":
          out["available"] = int(rest.split()[0]) // 1024
  except (OSError, ValueError, IndexError):
    pass
  return out


def _disk():
  """Returns free space for the working directory and the temp directory."""
  out = []
  for path in (os.getcwd(), tempfile.gettempdir()):
    try:
      free = shutil.disk_usage(path).free // (1024 * 1024)
    except OSError:
      free = None
    out.append({"path": path, "free_mb": free})
  return out


def probe(extra_modules=(), extra_commands=()):
  """Collects facts about the environment.

  Args:
    extra_modules: More module names to look for.
    extra_commands: More command names to look for.

  Returns:
    A JSON-serialisable dict; see the module docstring.
  """
  return {
      "python": {
          "version": "%d.%d.%d" % sys.version_info[:3],
          "executable": sys.executable,
      },
      "platform": {
          "system": platform.system(),
          "release": platform.release(),
          "machine": platform.machine(),
          "libc": " ".join(platform.libc_ver()).strip(),
      },
      "cpu_count": os.cpu_count(),
      "memory_mb": _memory_mb(),
      "disk": _disk(),
      "commands": {
          name: shutil.which(name)
          for name in tuple(COMMANDS) + tuple(extra_commands)
      },
      "modules": {
          name: _module_version(name)
          for name in tuple(MODULES) + tuple(extra_modules)
      },
  }


def format_markdown(result):
  """Renders a probe result as a short Markdown summary."""
  py, plat, mem = result["python"], result["platform"], result["memory_mb"]
  have_cmd = sorted(k for k, v in result["commands"].items() if v)
  miss_cmd = sorted(k for k, v in result["commands"].items() if not v)
  have_mod = sorted(
      "%s %s" % (k, v) if v != "present" else k
      for k, v in result["modules"].items() if v)
  miss_mod = sorted(k for k, v in result["modules"].items() if not v)
  disk = ", ".join(
      "%s: %s MB free" % (d["path"], d["free_mb"]) for d in result["disk"])
  lines = [
      "## Environment",
      "- Python %s (%s)" % (py["version"], py["executable"]),
      "- Platform: %s %s %s %s" % (
          plat["system"], plat["release"], plat["machine"], plat["libc"]),
      "- CPUs: %s; memory MB: %s available of %s" % (
          result["cpu_count"], mem["available"], mem["total"]),
      "- Disk: %s" % disk,
      "- Commands available: %s" % (", ".join(have_cmd) or "none"),
      "- Commands not found: %s" % (", ".join(miss_cmd) or "none"),
      "- Python modules available: %s" % (", ".join(have_mod) or "none"),
      "- Python modules not found: %s" % (", ".join(miss_mod) or "none"),
  ]
  return "\n".join(lines) + "\n"


def main(argv=None):
  parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
  parser.add_argument("--out", default="/tmp/plekit-out")
  args = parser.parse_args(argv)
  common.safe_output()
  result = probe()
  common.write_json(result, os.path.join(args.out, "probe.json"))
  sys.stdout.write(format_markdown(result))
  return 0


if __name__ == "__main__":
  sys.exit(main())
