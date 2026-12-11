---
name: preregister-study
description: Scaffold empirical studies and enforce fail-closed git-ancestry calibration and preregistration (DR-0001) using research-prereg. Use before running any calibration or experiment job on local, SSH, or Medios compute.
---

# Fail-Closed Study Calibration & Preregistration

Every run submitted to `research bench` must pass `research prereg check`. There is no flag to bypass the gate. Git commit ancestry proves that the calibration plan, hypothesis, decision rule, and exact job specification existed before measurements were produced.

## Study Layout

```text
studies/<NN>-<study-id>/
├── specs/
│   ├── cal-baseline.json
│   └── exp-01.json
├── src/
│   └── run_baseline.py
└── research/
    ├── study.toml
    ├── README.md
    ├── calibration/
    │   ├── plan.json
    │   ├── obs-suite1.json
    │   └── assessment.json
    ├── registrations/
    │   ├── cal-baseline.json
    │   └── exp-01.json
    ├── nodes/
    │   ├── Q-repro-baseline.md
    │   ├── E-repro-baseline.md
    │   └── F-repro-baseline.md
    └── measurements/
        └── E-repro-baseline.tsv
```

## Required Git Commit Order

### Commit 1: Candidate script + Calibration Plan (`research/calibration/plan.json`)

1. Write your evaluation script in `src/` and job spec `specs/cal-baseline.json` (with `"preregistration": "../research/registrations/cal-baseline.json"`).
2. Compute the script reference and spec digest:
   ```sh
   research prereg ref studies/01-repro/src/run_baseline.py
   research prereg digest studies/01-repro/specs/cal-baseline.json
   ```
3. Write `research/calibration/plan.json`:
   ```json
   {
     "version": 1,
     "study": "repro",
     "benchmark_snapshot": "dataset-v1.0",
     "container_image_digest": "host:python3.12-cuda12",
     "targets": [
       {
         "suite": "primary-suite",
         "metric": "rmse",
         "unit": "units",
         "protocol": "Held-out test split, seed 42",
         "acceptance_rule": "abs(reproduced - published) <= 0.010",
         "reference_identity": "Author et al. Table 2"
       }
     ],
     "candidate_sources": [
       {"path": "studies/01-repro/src/run_baseline.py", "sha256": "<64-hex>"}
     ],
     "calibration_spec_sha256": ["<cal-spec-64-hex>"]
   }
   ```
4. Commit `src/` and `plan.json` to git.

### Commit 2: Calibration Registration (`research/registrations/cal-baseline.json`)

Strictly in a new commit after `plan.json`:

```json
{
  "version": 1,
  "study": "repro",
  "kind": "calibration",
  "hypothesis": "Baseline evaluation reproduces Author et al. Table 2 within 0.010.",
  "decision_rule": "Accept calibration if abs(rmse - 0.125) <= 0.010.",
  "spec_sha256": "<cal-spec-64-hex>",
  "calibration_plan": {
    "path": "studies/01-repro/research/calibration/plan.json",
    "sha256": "<plan-64-hex>"
  }
}
```

Commit `specs/cal-baseline.json` and `registrations/cal-baseline.json`, verify with `research prereg check`, and run the calibration job via `research bench`.

### Commit 3: Reproduced Observation + Accepted Assessment (`research/calibration/assessment.json`)

After the calibration run finishes, hash its returned `manifest.json` and commit one observation file per target suite (`research/calibration/obs-primary.json`) plus `research/calibration/assessment.json`:

```json
{
  "study": "repro",
  "suite": "primary-suite",
  "metric": "rmse",
  "unit": "units",
  "value": 0.1248,
  "manifest_sha256": "<manifest-64-hex>",
  "candidate_sources": [
    {"path": "studies/01-repro/src/run_baseline.py", "sha256": "<64-hex>"}
  ],
  "provenance": {"run_id": "cal-baseline-1", "host": "gpu-node"}
}
```

```json
{
  "version": 1,
  "study": "repro",
  "plan_sha256": "<plan-64-hex>",
  "decision": "accepted",
  "assessor": "operator",
  "rationale": "Reproduced Table 2 within 0.0002 (threshold 0.010).",
  "reference_comparison": "0.1248 reproduced vs 0.1250 published.",
  "limitations": "Single seed on one GPU host.",
  "reproduced_observations": [
    {"path": "studies/01-repro/research/calibration/obs-primary.json", "sha256": "<obs-64-hex>"}
  ],
  "reference_anchors": [
    {
      "suite": "primary-suite",
      "kind": "published_reference",
      "metric": "rmse",
      "unit": "units",
      "value": 0.1250,
      "source": "Author et al. Table 2",
      "snapshot_id": "dataset-v1.0"
    }
  ]
}
```

### Commit 4: Experiment Node Prediction + Experiment Registration

Strictly in a new commit after `assessment.json`:
1. Commit `nodes/Q-...md` and `nodes/E-...md` with `status: open` and an explicit `prediction:` line (`research graph check` verifies that the `prediction:` commit strictly precedes `measurements/E-...tsv`!).
2. Commit `specs/exp-01.json` and `registrations/exp-01.json` (`kind: "experiment"`, referencing both `calibration_plan` and `calibration_assessment` `{path, sha256}`).
3. Run `research prereg check studies/01-repro/specs/exp-01.json` — when it prints `ok:`, you are cleared to launch on GPU.
