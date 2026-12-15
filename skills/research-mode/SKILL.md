---
name: research-mode
description: End-to-end empirical research and paper reproduction orchestrator. Guides a scientist and coding agent through reading the research graph to prevent duplicate work, verified paper collection, fail-closed git preregistration, local/SSH/Medios GPU execution, research-graph lineage close-out, and artifact-driven report builds.
---

# Research Mode: End-to-End Paper Reproduction Playbook

Use this playbook to reproduce a published paper or run an empirical study from first graph check to compiled report, with human-in-the-loop single-sweep discipline.

## Standing Rules

1. **Read the research graph first (`research-graph` skill):** Before proposing a paper reproduction, baseline, or follow-up experiment, inspect existing local and remote graph nodes (`research graph status`, `research graph search`, `research graph lineage`) so you never duplicate an `open` run or repeat a `refuted` / `dead-end` branch.
2. **Interactive single-sweep execution:** Run one preregistered calibration or experiment at a time. When a run finishes, report the measured numbers against the preregistered target, state the single recommended next step, and wait for the researcher's decision. Never launch follow-up GPU sweeps autonomously.
3. **Evidence before claims:** Every citation is fetched programmatically via `research papers`; every job spec is locked in git before execution via `research prereg`; every reported number is read by script from a returned run artifact with a SHA-256 manifest.
4. **Preserve negative runs and repairs:** Never rewrite git history or delete a failed run. Record refuted predictions in the research graph and register repairs prospectively as new versioned specs (`v2`, `v3`).
5. **A reproduction is scoped to the paper:** The targets are the values the paper reports, with the method it describes. Any deviation is a failed reproduction, not an extension: a reproduced value outside its preregistered tolerance, a changed method or parameter, or an analysis or claim the paper does not make. Record the failure as a `refuted` experiment and say so in the report. An idea for an analysis beyond the paper goes into the graph as a `parked` question for separate work; it is not run, and it does not appear in the reproduction report.

## Quick Readiness & Initialization

```sh
research doctor
research init my-study --study-id repro-01 --title "Reproducing Author et al."
cd my-study
```

## The Five-Step Reproduction Loop

Load each step's dedicated skill when you reach it:

### Step 0: Check Existing Graph & Lineage (`research-graph` skill)
- Run `research graph status studies/<study>/research` (and `research graph pull` if a shared hosted endpoint is configured).
- Run `research graph search studies/<study>/research "<keywords>"` to check prior findings, open questions, and closed branches.

### Step 1: Paper Collection (`paper-collections` skill)
- Verify and add the target paper and baselines by DOI or arXiv ID (`research papers add --doi ...` or `--arxiv ...`), staging and checksumming primary PDFs, JATS XML, or model archives.
- Extract target numerical claims (`research papers claim ...`), run `research papers verify`, and commit `papers/`.

### Step 2: Calibration & Preregistration (`preregister-study` + `research-graph` skills)
- Commit `src/` + `research/calibration/plan.json`, commit the calibration registration, run calibration via `research bench`, and commit reproduced observations + an accepted `research/calibration/assessment.json`.
- For a reproduction, the reproduction itself is the preregistered experiment: commit `nodes/Q-...md` and `nodes/E-...md` (`status: open`, `prediction:` that every target falls within tolerance, `runs:` naming the calibration run) with the calibration plan, before the run. For a study beyond reproduction, commit each experiment's `nodes/Q-...md`, `nodes/E-...md` (`status: open`, `prediction:`, and `builds_on:` or `motivated_by:` anchor), and `registrations/<run>.json`.
- Verify with `research prereg check specs/<spec>.json` (and `research graph sync` if sharing a hosted workspace so peers see the `open` run).

### Step 3: GPU Execution (`gpu-experiment` skill)
- When the user provides a Medios controller URL (e.g., *"Medios controller is running on `http://...:5150`"*), follow `gpu-experiment` §3: install the Medios skills, inspect the cluster with `medios-inspect`, then populate `deploy/medios-gpu.toml` and size `cpus`, `mem`, and `gpu_metadata` to the node's actual free resources.
- Otherwise run via `deploy/ssh-gpu.toml` (standalone remote cloud GPU over SSH) or `deploy/local.toml`.
- Inspect `runs/<study-id>/results/<run-id>/<task-id>/manifest.json` for SHA-256 digests, `gpu_hours`, and peak `nvidia-smi` VRAM and power telemetry.

### Step 4: Graph Close-Out & Reproducible Report (`research-graph` + `results-and-paper` skills)
- Grade `<E-id>.md`, write `measurements/<E-id>.tsv`, link new `F-` findings and `Q-` questions (or explicit `# closeout:` waivers), update motivating `Q-` nodes, and verify:
  ```sh
  research graph check studies/<study>/research --check-runs
  research graph audit studies/<study>/research --all
  ```
- Sync to the hosted graph if configured (`research graph sync`), author the typed `claims.md` ledger, and write and build the paper with the `paper-writing` skill (`figures.py` -> `numbers.tex` -> `tectonic`, checked by `build_paper.sh`).
