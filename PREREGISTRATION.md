# Mandatory Calibration and Preregistration (DR-0001)

Every run submitted through `research-bench` (`research bench`) is gated by `research_bench/preregistration.py` across all three execution backends (`local`, `ssh`, and `medios`). There is no skip flag.

## Strict Git Commit Order

1. **Commit the candidate script(s) and calibration plan (`research/calibration/plan.json`).**
   - `version`: `1`
   - `study`: study ID matching `research/study.toml`
   - `benchmark_snapshot`: pinned dataset DOI, tag, or release digest
   - `container_image_digest`: OCI image pinned with `@sha256:...` or explicit host profile `host:...`
   - `targets`: nonempty list of `{suite, metric, unit, protocol, acceptance_rule, reference_identity}`
   - `candidate_sources`: nonempty list of `{path, sha256}` references to committed evaluation scripts
   - `calibration_spec_sha256`: explicit allowlist of bootstrap calibration job spec digests

2. **Commit each calibration job registration strictly after `plan.json`.**
   - `version: 1`, `study`, `kind: "calibration"`, `hypothesis`, `decision_rule`, `spec_sha256`, `calibration_plan: {path, sha256}`.

3. **Run the calibration job(s), then commit reproduced observations and the accepted assessment (`research/calibration/assessment.json`).**
   - One reproduced observation JSON per target suite (`study`, `suite`, `metric`, `unit`, `value`, `manifest_sha256`, `candidate_sources`, `provenance`).
   - `assessment.json` with `decision: "accepted"`, `plan_sha256`, `assessor`, `rationale`, `reference_comparison`, `limitations`, `reproduced_observations`, and `reference_anchors`.

4. **Commit experiment predictions and registrations strictly after `assessment.json`.**
   - Commit `nodes/E-<slug>.md` with `prediction:` before any measurements exist.
   - Commit `registrations/<run>.json` with `kind: "experiment"`, `calibration_plan: {path, sha256}`, and `calibration_assessment: {path, sha256}`.

## Helpful Commands

```sh
research prereg digest specs/cal.json
research prereg ref src/evaluate.py
research prereg check specs/cal.json
```
