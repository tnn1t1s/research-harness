# Reproduction walkthrough: CASI Table 7.3

This example reproduces Table 7.3 of Efron & Hastie, *Computer Age Statistical
Inference* (Cambridge University Press, 2016), p.100: ordinary least squares
coefficients β̂(0) and ridge coefficients β̂(0.1) for the 442-patient diabetes
data, ten predictors. It then runs one preregistered experiment the book does
not report, a 10-fold cross-validated comparison of the two fits. It runs in a
temporary git repository, needs no GPU, and finishes in a few seconds after the
downloads.

The book PDF (about 9 MB) and `diabetes.csv` are downloaded from the authors'
site on each run and checked against SHA-256 digests pinned in
`run_walkthrough.py`. Neither file is stored in this repository; the book's
front matter permits personal use only.

1. **Paper collection (`research init`, `research papers`).** Adds the book with
   both files staged and checksummed, and records 20 target claims, one per
   coefficient cell of Table 7.3, each with tolerance 0.05. The table prints one
   decimal, so a correct reproduction rounds to the printed value. The `sd(0)`
   and `sd(0.1)` columns are not targets.
2. **Calibration plan and run (`research prereg`, `research bench`).** Commits
   `plan.json` and `eval_casi_ridge.py` first, the `cal-table73.json`
   registration second, runs the calibration on the configured backend, and
   commits the 20 reproduced observations and the assessment third. The
   calibration is accepted only if every cell is within tolerance.
3. **Preregistered experiment.** Commits `Q-ridge-out-of-sample.md`,
   `E-ridge-cv10.md` (its `prediction:` committed before any measurement
   exists) and `exp-cv10.json` fourth, then runs it.
4. **Research graph and claim ledger (`research graph`).** Commits
   `measurements/E-ridge-cv10.tsv`, `F-ridge-cv10.md` and
   `reports/01-ridge-repro/claims.md` fifth, then checks prediction ordering
   against git history, run manifests, and the generated lineage blocks.
   Finally writes `preview/ridge-repro-graph.html`, a page showing the graph
   (`research graph view`).

Run it on the local backend:

```sh
uv run python examples/casi-ridge-repro/run_walkthrough.py --workspace /tmp/research-harness-demo
```

`--artifact-cache DIR` keeps the downloaded files between runs. `--deploy FILE`
runs both specs on another backend. For a cluster started by the Medios
quick-start on the same machine:

```sh
cp deploy/medios-local.toml /tmp/medios-local.toml
echo "user = \"$(id -un)\"" >> /tmp/medios-local.toml
uv run python examples/casi-ridge-repro/run_walkthrough.py --workspace /tmp/research-harness-demo --deploy /tmp/medios-local.toml
```

To inspect or debug the cluster, install the Medios agent skills (`npx --yes skills add medios-lab/medios`); `gpu-experiment` describes how they map onto this config.

The specs reference the evaluation script and the data by `file://` URI, so the
Medios node must be able to read the workspace path, as it can when it runs on
the same machine.
