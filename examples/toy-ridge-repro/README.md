# Toy Reproduction Walkthrough (Domain-Neutral)

This 5-second pure-Python example walks through the entire `research-harness` workflow in a temporary git repository without downloading external datasets or requiring a GPU:

1. **Workspace & Paper Collection (`research init`, `research papers`):** Registers a Hoerl & Kennard (1970) Ridge Regression reference manifest, checksums a synthetic target CSV, records a target claim (`0.3866` within `0.015`), and verifies `papers/catalog.json` + `papers/references.bib`.
2. **Calibration Plan & Run (`research prereg`, `research bench`):** Commits `plan.json` and `eval_ridge.py` first, commits `cal-rho90.json` registration second, runs calibration in an isolated `local` sandbox, and commits the reproduced observation + accepted `assessment.json` third.
3. **Preregistered Shift Experiment:** Commits `Q-severe-collinearity-shift.md`, `E-severe-collinearity-rho98.md` (with `prediction:` committed before any measurements exist), and `exp-rho98.json` fourth; executes via `research bench`.
4. **Research Graph & Claim Ledger (`research graph`):** Commits `measurements/E-severe-collinearity-rho98.tsv`, `F-ridge-rho98-shrinkage.md`, and `reports/01-ridge-repro/claims.md` fifth, then verifies git-ancestry prediction ordering, run manifests, and generated Mermaid lineage blocks.

Run it:

```sh
uv run python examples/toy-ridge-repro/run_walkthrough.py --workspace /tmp/toy-repro-demo
```
