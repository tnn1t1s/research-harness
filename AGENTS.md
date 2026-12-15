# Standing Rules for Agents (`research-harness`)

## Human-in-the-Loop Single-Sweep Execution

- Default to interactive, single-sweep execution. Never launch multi-sweep campaigns, download multi-gigabyte unapproved archives, or burn cloud GPU-hours/API credits without operator agreement.
- When a calibration or experiment run finishes, report the exact numbers against the preregistered target, state the single recommended next step, and pause for the researcher's decision.

## Empirical Discipline

- **Follow `METHODOLOGY.md`:** Read `METHODOLOGY.md` before starting any paper reproduction or onboarding handoff. Never conflate reproduction with follow-on research, checkpoint audits with training reproductions, sampled checks with full benchmarks, or engineer smoke tests with researcher handoffs.
- **Verified paper collections first:** Every source paper and baseline enters via `research papers` (`papers/catalog.json` and `papers/references.bib`), fetched from primary registries (CrossRef, arXiv, Semantic Scholar) with checksummed local primary files. Never generate BibTeX or published table values from memory.
- **Calibration and preregistration before execution (DR-0001):** Every job spec submitted to `research bench` must bind by SHA-256 (`spec_digest`) to a git-committed preregistration referencing an earlier committed calibration plan and (for non-calibration runs) an earlier accepted calibration assessment. There is no skip flag.
- **Prediction before measurement:** Commit each experiment node's `prediction:` line strictly before committing `measurements/<E-id>.tsv`.
- **Preserve negative results and prospective repairs:** Keep failed preregistrations and negative runs intact in git history; register repairs prospectively as new versioned specs (`v2`, `v3`) and report what changed.
- **Typed claims and artifact-built reports:** Separate observations, invariants, hypotheses, heuristics, parameters, defaults, and open research questions in `claims.md`. Generate every number and figure in a report from returned run artifacts via script (`generate_figures.py` -> `numbers.tex` -> `tectonic`).
