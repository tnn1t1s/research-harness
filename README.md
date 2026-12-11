# research-harness

Domain-neutral empirical research harness and modular agent skills for reproducing scientific papers end-to-end: **verified paper collections**, **fail-closed git preregistration**, **local / SSH / Medios GPU execution**, and **typed research graphs + artifact-built reports**.

## Install

### Agent Skills (Claude Code, Cursor, Codex, Antigravity)

```sh
npx skills add tnn1t1s/research-harness
```

Or via a hosted landing page serving `/.well-known/agent-skills/index.json`:

```sh
npx skills add https://<your-domain-or-github-pages-url>
```

### CLI + Skills (User Space, No `sudo`)

```sh
uv tool install git+https://github.com/tnn1t1s/research-harness.git
research doctor
```

Or from a local checkout:

```sh
sh site/install.sh --local "$PWD"
```

### Claude Code Plugin Marketplace

```text
/plugin marketplace add tnn1t1s/research-harness
/plugin install research-harness@research-harness
```

## What's Inside

### CLI Commands
- `research` — Unified entrypoint (`research doctor`, `research init`, `research papers`, `research prereg`, `research bench`, `research graph`).
- `research-papers` — Query CrossRef, arXiv, and Semantic Scholar; write deterministic `papers/catalog.json` + `papers/references.bib`; checksum primary PDFs/XML/weights; record target numerical claims (`claims_target`).
- `research-prereg` — Scaffold studies (`init`), compute `spec_sha256` (`digest`) and `{path, sha256}` references (`ref`), and enforce strict git-ancestry calibration & preregistration (`check`).
- `research-bench` — Execute preregistered specs identically across:
  - `backend = "local"` (current workstation or on-instance GPU)
  - `backend = "ssh"` (standalone remote cloud GPU over SSH/SCP, zero daemon install)
  - `backend = "medios"` (Medios HTTP v1 GPU cluster scheduler)
  Captures 1 Hz `nvidia-smi` peak VRAM/power telemetry, `gpu_hours`, redacted `secret_env`, and per-file SHA-256 `manifest.json`.
- `research-graph` — Read, search, trace lineage, audit, validate, and sync typed `Q-`, `E-`, `F-`, `A-` research graphs:
  - `status` & `search [--include-remote]` — check in-flight runs, refuted/dead-end branches, findings, and peer records before starting work so sessions never duplicate experiments.
  - `lineage` — trace upstream ancestors and downstream descendants across all 7 edge types (`builds_on`, `motivated_by`, `supports`, `refutes`, `raises`, `supersedes`, `describes`) and cross-linked studies.
  - `check` & `audit` — enforce schema validity, 8-column `measurements/<E-id>.tsv`, prediction-before-measurement git ordering, generated `README.md` tables & Mermaid diagrams, and mechanical round close-out completeness.
  - `pull` & `sync` — stdlib HTTPS cursor-paginated reader and durable atomic outbox publisher for shared hosted `research-graph` workspaces.

### Modular Agent Skills (`skills/`)
1. [`skills/research-graph/SKILL.md`](./skills/research-graph/SKILL.md) — **Core shared-memory skill:** read/search before planning to prevent duplicate work, trace lineage, commit pre-run predictions, close out findings/questions, pass `audit`, and sync with hosted `research-graph`.
2. [`skills/research-mode/SKILL.md`](./skills/research-mode/SKILL.md) — Interactive single-sweep orchestrator playbook for reproducing a paper start to finish.
3. [`skills/paper-collections/SKILL.md`](./skills/paper-collections/SKILL.md) — Verified paper collection, primary artifact hashing, and target claim extraction.
4. [`skills/preregister-study/SKILL.md`](./skills/preregister-study/SKILL.md) — Fail-closed git-ancestry calibration and preregistration workflow.
5. [`skills/gpu-experiment/SKILL.md`](./skills/gpu-experiment/SKILL.md) — Local, SSH GPU, and Medios cluster execution and telemetry.
6. [`skills/results-and-paper/SKILL.md`](./skills/results-and-paper/SKILL.md) — Graph close-out, measurement tables, and the Researchable Software `claims.md` ledger.
7. [`skills/paper-writing/SKILL.md`](./skills/paper-writing/SKILL.md) — Write and build a paper in a standard format (preprint, IEEE conference, Elsevier journal, or a venue template) where every number and figure comes from `figures.py`, citations come from the paper collection, and `build_paper.sh` fails on typed literals, undefined references, or overfull lines.

## Try the reproduction walkthrough

[`examples/casi-ridge-repro/run_walkthrough.py`](./examples/casi-ridge-repro/run_walkthrough.py) reproduces Table 7.3 of Efron & Hastie, *Computer Age Statistical Inference* (2016): OLS and ridge coefficients on the diabetes data. It runs the whole workflow in a clean git workspace: it collects the book and data with pinned checksums, commits the reproduction's prediction (every cell within tolerance) and its registration before running, runs it on `research-bench`, records measurements and a finding, passes `research-graph check --check --check-runs`, and builds a short reproduction paper from the run artifacts (`examples/casi-ridge-repro/paper/`, when `tectonic` is installed). Any deviation from the published table counts as a failed reproduction. It downloads about 9 MB from the authors' site. See [its README](./examples/casi-ridge-repro/README.md) for running it on a Medios cluster.

```sh
uv sync
uv run python examples/casi-ridge-repro/run_walkthrough.py --workspace /tmp/research-harness-demo
```

## Development & Site Build

```sh
uv sync
uv run python scripts/build_site.py
uv run pytest -q
```

Serve `site/` on GitHub Pages (with `site/.nojekyll` included) to host both the interactive install page (`site/index.html`), the agent bootstrap (`site/try.txt`), and the SHA-256 verified skill manifest (`site/.well-known/agent-skills/index.json`).
