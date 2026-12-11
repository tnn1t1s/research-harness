"""Helper for loading example scripts cleanly in pytest."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# The walkthrough downloads the book PDF and data (~9 MB); tests share one copy.
ARTIFACT_CACHE = ROOT / ".pytest_cache" / "walkthrough-artifacts"


def load_walkthrough_module():
    path = ROOT / "examples" / "casi-ridge-repro" / "run_walkthrough.py"
    spec = importlib.util.spec_from_file_location("walkthrough", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod
