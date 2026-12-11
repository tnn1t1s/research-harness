#!/usr/bin/env python3
"""Build static GitHub Pages / custom-domain distribution in `site/`.

Generates:
  - `site/.nojekyll` (so GitHub Pages serves `/.well-known/agent-skills/index.json`)
  - `site/skills/<name>/...` (exact copies of `skills/<name>/...`)
  - `site/.well-known/agent-skills/index.json` with SHA-256 digests for `npx skills add <url>`
  - `site/try.txt` (paste-into-agent zero-sudo onboarding prompt)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILLS_SRC = ROOT / "skills"
SITE_DIR = ROOT / "site"


def parse_frontmatter(md_text: str) -> dict[str, str]:
    m = re.match(r"^---\n(.*?)\n---\n", md_text, re.S)
    if not m:
        raise ValueError("SKILL.md missing YAML frontmatter")
    out: dict[str, str] = {}
    for line in m.group(1).splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        out[k.strip()] = v.strip()
    return out


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build_site(base_url: str, repo_slug: str, site_dir: Path = SITE_DIR) -> dict:
    site_dir.mkdir(parents=True, exist_ok=True)
    (site_dir / ".nojekyll").write_text("")

    skills_dest = site_dir / "skills"
    if skills_dest.exists():
        shutil.rmtree(skills_dest)
    shutil.copytree(SKILLS_SRC, skills_dest)

    base = base_url.rstrip("/")
    entries = []
    skill_order = [
        "research-graph",
        "research-mode",
        "paper-collections",
        "preregister-study",
        "gpu-experiment",
        "results-and-paper",
        "paper-writing",
    ]
    found_dirs = sorted(p for p in SKILLS_SRC.iterdir() if p.is_dir() and (p / "SKILL.md").is_file())
    found_dirs.sort(key=lambda p: (skill_order.index(p.name) if p.name in skill_order else 99, p.name))

    for sdir in found_dirs:
        skill_md = sdir / "SKILL.md"
        raw = skill_md.read_bytes()
        meta = parse_frontmatter(raw.decode("utf-8"))
        name = meta["name"]
        url = f"{base}/skills/{name}/SKILL.md" if base else f"/skills/{name}/SKILL.md"
        entries.append(
            {
                "name": name,
                "description": meta["description"],
                "url": url,
                "sha256": sha256_bytes(raw),
            }
        )

    well_known = site_dir / ".well-known" / "agent-skills"
    well_known.mkdir(parents=True, exist_ok=True)
    index_payload = {"version": 1, "repository": f"https://github.com/{repo_slug}", "skills": entries}
    (well_known / "index.json").write_text(json.dumps(index_payload, indent=2) + "\n")

    try_txt = f"""research-harness: setup instructions for a coding agent.

You will install the research-harness CLI and agent skills in user space, verify
readiness with `research doctor`, run the example reproduction of a published
table (paper collection -> git preregistration -> execution -> typed research
graph check), and then ask the researcher which paper they want to reproduce next.

Rules:
- User space only. Never use sudo or alter system Python.
- Keep work clean and report each stage concisely.

1. Install the CLI via uv (installing uv first if missing). uv puts tools in
   ~/.local/bin; the export makes them reachable from this shell:

    command -v uv >/dev/null 2>&1 || curl -LsSf https://astral.sh/uv/install.sh | sh
    export PATH="$HOME/.local/bin:$PATH"
    uv tool install --force git+https://github.com/{repo_slug}.git

2. Install the modular agent skills into the current workspace:

    npx --yes skills add {repo_slug}

   (If Node/npx is unavailable, clone https://github.com/{repo_slug}.git to a temporary
   directory and copy its `skills/*` folders into `.agents/skills/`.)

3. Verify the installation and run the reproduction walkthrough. It downloads
   about 9 MB (the book PDF and its data) and takes a few seconds after that.
   `uv run` executes it in the clone's own environment, which has the
   dependencies the walkthrough imports:

    research doctor
    git clone --depth 1 https://github.com/{repo_slug}.git /tmp/research-harness-check
    uv run --directory /tmp/research-harness-check python examples/casi-ridge-repro/run_walkthrough.py --workspace "$PWD/research-harness-demo"
    rm -rf /tmp/research-harness-check

4. Show the researcher what the walkthrough produced. Its last output is a JSON
   summary; use the paths and numbers in it.

   a. The paper. Give the path in `paper_pdf` and open it (on macOS, `open <path>`).
      Point them at Table 7.3 on book page 100 (PDF page 118): the 20 ridge and
      OLS coefficients that were reproduced.
   b. What happened, in a few sentences: all 20 coefficients reproduced (give
      `calibration_max_abs_deviation` and the 0.05 tolerance); the experiment's
      prediction was committed before it ran; its result (`experiment_ols_cv_mse`,
      `experiment_ridge_cv_mse`, `experiment_ratio`, `supported`); and which
      backend ran it (`backend_config`). The claim ledger is at `claims`.
      Round for the reader: the deviation to 3 decimals, the MSE values to 1,
      the ratio to 4 (for example 0.049, 2984.6 vs 2981.7, ratio 0.9990).
   c. The research graph. Open the HTML file in `graph_view` in their browser
      (on macOS, `open <path>`). It shows the question, the experiment, the
      finding and the report, with their links; clicking a node shows its
      prediction, result and measurements. For any study later: `research graph
      view <study>/research --open`.
   d. The reproduction paper. If `report_pdf` is set, open it: a short preprint
      built by the paper-writing skill, in which every number, the table and the
      figure come from the run artifacts. If it is null, tectonic is not
      installed; offer `brew install tectonic` (macOS) and rerun step 3.

5. Ask the researcher for the DOI, arXiv ID, or title of the paper they want to
   reproduce next.
"""
    (site_dir / "try.txt").write_text(try_txt)
    return index_payload


def main() -> int:
    ap = argparse.ArgumentParser(description="Build site/ static distribution and .well-known skill index.")
    ap.add_argument("--base-url", default="", help="Optional canonical origin (e.g. https://tnn1t1s.github.io/research-harness)")
    ap.add_argument("--repo", default="tnn1t1s/research-harness", help="GitHub owner/repo slug")
    args = ap.parse_args()
    idx = build_site(base_url=args.base_url, repo_slug=args.repo)
    print(f"ok: built site/.well-known/agent-skills/index.json ({len(idx['skills'])} skills) and site/try.txt")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
