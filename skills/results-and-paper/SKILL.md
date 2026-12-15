---
name: results-and-paper
description: Close out experiment runs into typed research-graph nodes and 8-column measurement tables, and author the typed claim ledger (Researchable Software standard) that a paper may only restate. Hands off to the paper-writing skill to draft and build the paper.
---

# Results, Typed Research Graph & Reproducible Reports

Once a run finishes and its `manifest.json` is collected, close out the evidence in two layers: the typed git-native research graph (`research graph`) and an artifact-generated report (`reports/<slug>/`).

## 1. Close Out the Typed Research Graph

### Measurement Table (`research/measurements/<E-id>.tsv`)
Every measurement file is named after its experiment node (`E-<slug>.tsv`) and uses the 8 tab-separated columns:

```tsv
suite	dataset	tier	metric	value	unit	condition	run
primary-suite	test	reproduced	rmse	0.124800	units	ridge_alpha1.0_fp32	repro-run-1
primary-suite	_aggregate	reproduced	gpu_hours	0.014200	gpu_hours	1x_L4	repro-run-1
```

Remember: `<E-id>.md` must have had its `prediction:` line committed in an **earlier** git commit than `measurements/<E-id>.tsv`.

### Typed Nodes (`research/nodes/*.md`)
- **Question (`Q-<slug>.md`):** `status: open | answered | parked`, `decision:`, `result:`.
- **Experiment (`E-<slug>.md`):** `status: supported | inconclusive | refuted | dead-end | open`, `question:`, `prediction:`, `runs: [<run-id>]`, `supports: [F-<slug>]`, `result:`.
- **Finding (`F-<slug>.md`):** `status: current | superseded | rejected`, `kind: observation | invariant | hypothesis | heuristic | parameter | default`, `scope:` (exact dataset, seed, hardware, and regime observed), `result:`. Every `observation` finding must be supported by at least one `E-` node.
- **Artifact (`A-<slug>.md`):** `kind: report | analysis | candidate`, `describes: [...]`, `files: [...]`, `result:`.

Validate everything and update `research/README.md` tables and Mermaid lineage diagram:

```sh
research graph check studies/<study>/research --check-runs
research graph export studies/<study>/research studies/<study>/research/export.json
```

## 2. Build the Claim Ledger (`reports/<slug>/claims.md`)

Before writing report prose, list every claim in `claims.md`:

| # | Claim | Type | Evidence Artifact | Scope |
|---|---|---|---|---|
| 1 | Reproduced validation RMSE matches published Table 2 within 0.0002. | observation | `data/report.json` + `papers/<id>/paper.json` | 1 run, seed 42, NVIDIA L4 |
| 2 | Residual 0.0002 gap comes from float32 vs float64 reduction order. | hypothesis | not tested | open |
| 3 | Regularization weight `alpha = 1.0`. | default | authors' config | chosen to match paper; not tuned |

Rules from the Researchable Software standard:
1. **Wording follows type:** Write "we observe, in one run" for an `observation`; "we hypothesize" for an untested explanation; "default, not tuned" for a selected parameter. Never call a setting "optimal", "best", or "state-of-the-art" without bounded evidence.
2. **Numbers come from scripts, never memory:** the paper's `figures.py` reads copies of the run artifacts and writes LaTeX macros to `numbers.tex` plus vector figures (see [paper-writing](../paper-writing/SKILL.md)). Never hand-type a result literal into `.tex` prose.
3. **Explicit Limitations section:** Every report includes a `Limitations` section in the main text derived directly from the `Scope` column and any `open` research questions.
4. **Plain technical prose:** see [paper-writing/references/prose.md](../paper-writing/references/prose.md).

## 3. Write and Build the Paper

Hand off to the [paper-writing](../paper-writing/SKILL.md) skill: it picks a standard format (preprint, IEEE conference, journal, or a venue's own template), drafts from `claims.md`, generates every number and figure with `figures.py`, and builds and checks the PDF:

```sh
skills/paper-writing/scripts/build_paper.sh reports/01-reproduction/paper --preview --open
```

Then add an `A-<slug>` artifact node (`kind: report`, `describes:` the experiments and findings it reports, `files:` the paper sources and PDF) and rerun `research graph check`.
