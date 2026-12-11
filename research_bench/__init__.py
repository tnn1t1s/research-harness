"""research-bench: Multi-backend empirical execution harness (local, SSH, Medios)."""

from __future__ import annotations

import subprocess
from pathlib import Path

__version__ = "0.1.0"


def harness_provenance() -> dict:
    """Return package version and git state of research-harness itself."""
    root = Path(__file__).resolve().parent.parent
    info: dict = {"name": "research-harness", "version": __version__, "git_sha": None, "git_dirty": None}
    try:
        sha = (
            subprocess.check_output(
                ["git", "-C", str(root), "rev-parse", "HEAD"],
                stderr=subprocess.DEVNULL,
            )
            .decode()
            .strip()
        )
        dirty = bool(
            subprocess.check_output(
                ["git", "-C", str(root), "status", "--porcelain"],
                stderr=subprocess.DEVNULL,
            ).strip()
        )
        info["git_sha"] = sha
        info["git_dirty"] = dirty
    except (OSError, subprocess.CalledProcessError):
        pass
    return info
