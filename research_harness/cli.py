"""Unified `research` CLI wrapping papers, prereg, bench, graph, init, and doctor.

  research doctor [--json]
  research init DIR [--study-id SLUG] [--title TITLE]
  research papers ...
  research prereg ...
  research bench ...
  research graph ...
"""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import subprocess
import sys
from pathlib import Path

from research_bench import __version__, cli as bench_cli, preregistration as prereg_cli
from research_lineage import cli as graph_cli
from research_papers import catalog as papers_cat, cli as papers_cli

LOCAL_TOML = """# Direct execution on this machine (workstation or on-instance GPU).
backend = "local"
framework_name = "research-local"
max_collect_bytes = 16777216
"""

SSH_TOML = """# Direct execution on a standalone remote GPU instance over SSH/SCP.
backend = "ssh"
ssh_host = "ubuntu@replace-with-gpu-host"
ssh_port = 22
# ssh_identity_file = "~/.ssh/id_ed25519"
remote_work_dir = "/tmp/research-bench-runs"
max_collect_bytes = 16777216
"""

MEDIOS_TOML = """# Execution on a Medios HTTP v1 GPU cluster.
backend = "medios"
controller = "http://127.0.0.1:5150"
node_work_dir = "/var/lib/medios-gpu/node-live"
containerizer = "medios"

framework_name = "research-bench"
user = "ubuntu"
principal = "run:research-bench"
role = "*"

# Pin to a hardware class attribute when needed (e.g. "gpu:l4", "gpu:a100", "gpu:gb10"):
# host_attribute = "gpu:l4"

failover_timeout_s = 86400.0
request_deadline_s = 3600.0
max_collect_bytes = 16777216
"""


def _probe_tool(binary: str, version_arg: str = "--version") -> dict:
    path = shutil.which(binary)
    if not path:
        return {"found": False, "path": None, "version": None}
    ver = None
    try:
        p = subprocess.run([path, version_arg], capture_output=True, text=True, timeout=5)
        first = (p.stdout or p.stderr).strip().splitlines()
        ver = first[0][:120] if first else None
    except Exception:
        pass
    return {"found": True, "path": path, "version": ver}


def run_doctor(as_json: bool = False) -> int:
    report = {
        "research_harness": __version__,
        "python": platform.python_version(),
        "platform": f"{platform.system()} {platform.release()} ({platform.machine()})",
        "required_tools": {
            "git": _probe_tool("git"),
            "uv": _probe_tool("uv"),
            "ssh": _probe_tool("ssh", "-V"),
        },
        "optional_tools": {
            "nvidia-smi": _probe_tool("nvidia-smi"),
            "tectonic": _probe_tool("tectonic"),
            "pdftoppm": _probe_tool("pdftoppm", "-v"),
        },
    }
    missing_req = [k for k, v in report["required_tools"].items() if not v["found"]]
    if as_json:
        print(json.dumps(report, indent=2))
        return 1 if missing_req else 0

    print(f"research-harness v{__version__} ({report['platform']}, Python {report['python']})")
    print("\nRequired:")
    for name, info in report["required_tools"].items():
        mark = "OK  " if info["found"] else "MISS"
        print(f"  [{mark}] {name:12} {info['version'] or info['path'] or 'not installed'}")
    print("\nOptional (GPU telemetry & PDF paper builds):")
    for name, info in report["optional_tools"].items():
        mark = "OK  " if info["found"] else "SKIP"
        note = info["version"] or info["path"] or "not on this host"
        print(f"  [{mark}] {name:12} {note}")
    if missing_req:
        print(f"\nMissing required tools: {', '.join(missing_req)}", file=sys.stderr)
        return 1
    print("\nReady for paper collection, preregistration, GPU runs, and research-graph checks.")
    return 0


def run_init(repo_dir: Path, study_id: str, title: str) -> int:
    repo_dir = repo_dir.resolve()
    repo_dir.mkdir(parents=True, exist_ok=True)
    if not (repo_dir / ".git").exists():
        subprocess.run(["git", "-C", str(repo_dir), "init", "-q"], check=True)

    gi = repo_dir / ".gitignore"
    if not gi.exists():
        gi.write_text("runs/\n.outbox/\npreview/\n__pycache__/\n.DS_Store\n")

    deploy = repo_dir / "deploy"
    deploy.mkdir(parents=True, exist_ok=True)
    for fname, body in (("local.toml", LOCAL_TOML), ("ssh-gpu.toml", SSH_TOML), ("medios-gpu.toml", MEDIOS_TOML)):
        target = deploy / fname
        if not target.exists():
            target.write_text(body)

    papers_cat.init_collection(repo_dir / "papers")
    study_path = repo_dir / "studies" / f"01-{study_id}"
    prereg_cli.init_study(study_path, study_id=study_id, title=title)

    root_readme = repo_dir / "README.md"
    if not root_readme.exists():
        root_readme.write_text(
            f"# {repo_dir.name}\n\n"
            "Empirical study workspace powered by `research-harness`.\n\n"
            "## Layout\n\n"
            "- `papers/` — Verified paper catalog, BibTeX (`references.bib`), primary artifacts, and target claims.\n"
            "- `deploy/` — Execution backend configs (`local.toml`, `ssh-gpu.toml`, `medios-gpu.toml`).\n"
            f"- `studies/01-{study_id}/` — Preregistered calibration, specs, typed research graph, and measurements.\n"
            "- `reports/` — Reproducible reports and compiled PDFs built from returned run artifacts.\n"
        )
    (repo_dir / "reports").mkdir(parents=True, exist_ok=True)
    print(f"initialized research workspace at {repo_dir}")
    print(f"  paper catalog : {repo_dir / 'papers/catalog.json'}")
    print(f"  study graph   : {study_path / 'research/study.toml'}")
    print(f"  backends      : {deploy / 'local.toml'}, {deploy / 'ssh-gpu.toml'}, {deploy / 'medios-gpu.toml'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if not raw or raw[0] in ("-h", "--help"):
        print(
            "usage: research <command> [args...]\n\n"
            "commands:\n"
            "  doctor   Check Python, git, uv, ssh, GPU, and PDF build readiness\n"
            "  init     Initialize a fresh study workspace (papers/, deploy/, studies/)\n"
            "  papers   Collect and verify source papers, artifacts, BibTeX, and target claims\n"
            "  prereg   Compute spec digests and verify fail-closed git-ancestry preregistration\n"
            "  bench    Submit and run experiments across local, SSH, or Medios GPU backends\n"
            "  graph    Validate, render, export, and sync typed study research graphs\n"
        )
        return 0
    if raw[0] in ("-V", "--version"):
        print(f"research-harness {__version__}")
        return 0

    subcmd, rest = raw[0], raw[1:]
    if subcmd == "doctor":
        ap = argparse.ArgumentParser(prog="research doctor")
        ap.add_argument("--json", action="store_true")
        a = ap.parse_args(rest)
        return run_doctor(as_json=a.json)
    if subcmd == "init":
        ap = argparse.ArgumentParser(prog="research init")
        ap.add_argument("dir", type=Path)
        ap.add_argument("--study-id", default="reproduction")
        ap.add_argument("--title", default="Baseline Paper Reproduction")
        a = ap.parse_args(rest)
        return run_init(a.dir, study_id=a.study_id, title=a.title)
    if subcmd == "papers":
        return papers_cli.main(rest)
    if subcmd == "prereg":
        return prereg_cli.main(rest)
    if subcmd == "bench":
        return bench_cli.main(rest)
    if subcmd == "graph":
        return graph_cli.main(rest)

    print(f"research: unknown command {subcmd!r} (run 'research --help')", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
