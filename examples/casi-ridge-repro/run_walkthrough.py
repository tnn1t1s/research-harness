#!/usr/bin/env python3
"""End-to-end reproduction of a published ridge regression table.

Reproduces Table 7.3 of Efron & Hastie, "Computer Age Statistical Inference"
(Cambridge University Press, 2016): ordinary least squares and ridge
(lambda = 0.1) coefficients on the 442-patient diabetes data. It then runs one
preregistered experiment the book does not report: 10-fold cross-validated
prediction error of the same two fits.

The walkthrough exercises all four stages of `research-harness` in a real
multi-commit git workspace:

  1. Paper collection (`research papers`): the book PDF and the diabetes data,
     downloaded from the authors' site and checked against pinned SHA-256
     digests, plus 20 target claims read from Table 7.3
  2. Calibration and preregistration (`research prereg`): strict git-ancestry commits
  3. Execution (`research bench`): the configured backend (`local` by default,
     or any `deploy/*.toml` passed with `--deploy`)
  4. Typed research graph and claim ledger (`research graph`)

The PDF and the data are not redistributed with this repository; the book's
front matter permits personal use only. They are downloaded into the
workspace on each run (about 9 MB).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

HARNESS_ROOT = Path(__file__).resolve().parent.parent.parent
if str(HARNESS_ROOT) not in sys.path:
    sys.path.insert(0, str(HARNESS_ROOT))

from research_bench import cli as bench_cli
from research_bench.preregistration import digest, spec_digest, validate_preregistration
from research_harness.cli import run_init
from research_lineage import cli as graph_cli
from research_papers import cli as papers_cli

PAPER_ID = "efron2016-casi"
TABLE_LABEL = "7.3"
EXAMPLE_PAPER = Path(__file__).resolve().parent / "paper"
BUILD_PAPER = HARNESS_ROOT / "skills" / "paper-writing" / "scripts" / "build_paper.sh"

# Observation: the authors' site links the PDF through this Google Drive URL
# (hastie.su.domains/CASI/order.html, "Download PDF"); the digest is of the
# corrected printing of March 5, 2021, fetched 2026-12-11.
PDF_URL = "https://drive.google.com/uc?export=download&id=1--hEc7dt-bfMxF-qhKsPuDxDEVJzLalS"
PDF_SHA256 = "b9452a7e64809f003bf751bf942611c754d0c49c47615bcdd96e29eb560aa5fd"
DATA_URL = "https://hastie.su.domains/CASI_files/DATA/diabetes.csv"
DATA_SHA256 = "4c376aa92f55b7ed32545a4276bd7a6a2debafd38a14e1a01c3f2cfc46b0f5a1"

PREDICTORS = ("age", "sex", "bmi", "map", "tc", "ldl", "hdl", "tch", "ltg", "glu")

# Observation: Table 7.3, book p.100, columns beta-hat(0) and beta-hat(0.1),
# read from the rendered page (text extraction drops the minus signs).
TABLE_7_3 = {
    "age": (-10.0, 1.3),
    "sex": (-239.8, -207.2),
    "bmi": (519.8, 489.7),
    "map": (324.4, 301.8),
    "tc": (-792.2, -83.5),
    "ldl": (476.7, -70.8),
    "hdl": (101.0, -188.7),
    "tch": (177.1, 115.7),
    "ltg": (751.3, 443.8),
    "glu": (67.6, 86.7),
}
RIDGE_LAMBDA = 0.1  # Observation: the lambda of Table 7.3's beta-hat(0.1) column.
# Invariant: the table prints one decimal, so a correct reproduction rounds to
# the printed value; half a unit in the last printed digit.
CELL_TOLERANCE = 0.05
CV_FOLDS = 10  # Default: conventional fold count; observation i goes to fold i mod 10.
COLUMNS = (("b0", "beta_hat_0", 0), ("b01", "beta_hat_0.1", 1))

EVAL_SCRIPT = '''#!/usr/bin/env python3
"""Ridge regression on the CASI diabetes data, Python standard library only.

Scaling follows Efron & Hastie (2016) eq. 7.35: each predictor is centered and
scaled to unit Euclidean norm, and the response is centered.
"""
import argparse, csv, json

NAMES = ("age", "sex", "bmi", "map", "tc", "ldl", "hdl", "tch", "ltg", "glu")


def load(path):
    with open(path, newline="") as f:
        rows = list(csv.reader(f))
    header = rows[0]
    idx = [header.index(n) for n in NAMES]
    yi = header.index("prog")
    X = [[float(r[i]) for i in idx] for r in rows[1:]]
    y = [float(r[yi]) for r in rows[1:]]
    return X, y


def solve(A, b):
    p = len(b)
    M = [row[:] + [b[i]] for i, row in enumerate(A)]
    for c in range(p):
        piv = max(range(c, p), key=lambda r: abs(M[r][c]))
        M[c], M[piv] = M[piv], M[c]
        d = M[c][c]
        M[c] = [v / d for v in M[c]]
        for r in range(p):
            if r != c:
                f = M[r][c]
                M[r] = [a - f * m for a, m in zip(M[r], M[c])]
    return [M[i][p] for i in range(p)]


def fit(X, y, lam):
    """Return (column means, column norms, y mean, coefficients on the scaled predictors)."""
    n, p = len(X), len(X[0])
    means = [sum(r[j] for r in X) / n for j in range(p)]
    norms = [sum((r[j] - means[j]) ** 2 for r in X) ** 0.5 for j in range(p)]
    Z = [[(r[j] - means[j]) / norms[j] for j in range(p)] for r in X]
    ybar = sum(y) / n
    yc = [v - ybar for v in y]
    S = [[sum(z[a] * z[b] for z in Z) + (lam if a == b else 0.0) for b in range(p)] for a in range(p)]
    Zty = [sum(z[a] * yc[i] for i, z in enumerate(Z)) for a in range(p)]
    return means, norms, ybar, solve(S, Zty)


def predict(model, row):
    means, norms, ybar, beta = model
    return ybar + sum(beta[j] * (row[j] - means[j]) / norms[j] for j in range(len(beta)))


def table(X, y, lam):
    b0 = fit(X, y, 0.0)[3]
    bl = fit(X, y, lam)[3]
    return {"lambda": lam, "n": len(y), "beta_hat_0": dict(zip(NAMES, b0)), "beta_hat_lambda": dict(zip(NAMES, bl))}


def cv(X, y, lam, folds):
    sse = {"ols": 0.0, "ridge": 0.0}
    for k in range(folds):
        train = [i for i in range(len(y)) if i % folds != k]
        test = [i for i in range(len(y)) if i % folds == k]
        Xt, yt = [X[i] for i in train], [y[i] for i in train]
        for label, l in (("ols", 0.0), ("ridge", lam)):
            m = fit(Xt, yt, l)
            sse[label] += sum((y[i] - predict(m, X[i])) ** 2 for i in test)
    n = len(y)
    ols, ridge = sse["ols"] / n, sse["ridge"] / n
    return {"lambda": lam, "folds": folds, "n": n, "ols_cv_mse": ols, "ridge_cv_mse": ridge,
            "mse_ratio_ridge_over_ols": ridge / ols}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["table", "cv"])
    ap.add_argument("--data", required=True)
    ap.add_argument("--lam", type=float, required=True)
    ap.add_argument("--folds", type=int, default=10)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    X, y = load(args.data)
    res = table(X, y, args.lam) if args.mode == "table" else cv(X, y, args.lam, args.folds)
    with open(args.out, "w") as f:
        json.dump(res, f, indent=2)
    print(json.dumps(res))


if __name__ == "__main__":
    main()
'''


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True)


def _git_commit_all(repo: Path, msg: str) -> str:
    _git(repo, "add", "-A")
    _git(
        repo,
        "-c",
        "user.name=Research Harness Demo",
        "-c",
        "user.email=demo@example.org",
        "commit",
        "-q",
        "-m",
        msg,
    )
    return subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"]).decode().strip()


def _ref(repo: Path, path: Path) -> dict[str, str]:
    return {
        "path": path.resolve().relative_to(repo.resolve()).as_posix(),
        "sha256": digest(path.read_bytes()),
    }


def _source(url: str, sha256: str, name: str, cache: Path | None) -> str:
    """Where `research papers add` should stage an artifact from.

    Without a cache this is the URL itself. With a cache, the file is downloaded
    once into it (by digest) and the local copy is staged; `research papers`
    still checks the digest either way.
    """
    if cache is None:
        return url
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / f"{sha256}-{name}"
    if not path.is_file():
        req = urllib.request.Request(url, headers={"User-Agent": "research-harness-demo", "Accept": "*/*"})
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = resp.read()
        if hashlib.sha256(data).hexdigest() != sha256:
            raise SystemExit(f"{url}: SHA-256 mismatch, expected {sha256}")
        path.write_bytes(data)
    return str(path)


def _suite(column: str, name: str) -> str:
    return f"t73-{column}-{name}"


def run_walkthrough(workspace: Path, deploy: Path | None = None, artifact_cache: Path | None = None) -> dict:
    workspace = workspace.resolve()
    if workspace.exists():
        shutil.rmtree(workspace)

    # 0. Initialize the workspace layout and pick the execution backend.
    assert run_init(workspace, study_id="ridge-repro", title="Ridge Regression on the Diabetes Data (CASI Table 7.3)") == 0
    study_dir = workspace / "studies" / "01-ridge-repro"
    res_dir = study_dir / "research"
    papers_dir = workspace / "papers"
    state_dir = workspace / "runs" / "ridge-repro"
    if deploy is None:
        cfg_path = workspace / "deploy" / "local.toml"
    else:
        deploy = deploy.resolve()
        if not deploy.is_file():
            raise SystemExit(f"--deploy: {deploy} is not a file")
        cfg_path = workspace / "deploy" / deploy.name
        shutil.copyfile(deploy, cfg_path)

    # 1. Paper collection: book PDF and data from the authors' site, digests pinned.
    manifest = workspace / "casi_manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "id": PAPER_ID,
                "title": "Computer Age Statistical Inference: Algorithms, Evidence, and Data Science",
                "authors": ["Efron, Bradley", "Hastie, Trevor"],
                "year": 2016,
                "venue": "Cambridge University Press",
                "identifiers": {"isbn": "9781107149892", "url": "https://hastie.su.domains/CASI/"},
                "verified_sources": ["local_manifest"],
                "bibtex": (
                    "@book{efron2016_casi,\n"
                    "  title = {Computer Age Statistical Inference: Algorithms, Evidence, and Data Science},\n"
                    "  author = {Efron, Bradley and Hastie, Trevor},\n"
                    "  publisher = {Cambridge University Press},\n"
                    "  year = {2016},\n"
                    "  isbn = {9781107149892}\n"
                    "}"
                ),
            },
            indent=2,
        )
    )
    assert (
        papers_cli.main(
            [
                "add",
                "--from-json",
                str(manifest),
                "--id",
                PAPER_ID,
                "--file",
                f"casi.pdf={_source(PDF_URL, PDF_SHA256, 'casi.pdf', artifact_cache)}",
                "--sha256",
                f"casi.pdf={PDF_SHA256}",
                "--file",
                f"diabetes.csv={_source(DATA_URL, DATA_SHA256, 'diabetes.csv', artifact_cache)}",
                "--sha256",
                f"diabetes.csv={DATA_SHA256}",
                "--dir",
                str(papers_dir),
            ]
        )
        == 0
    )
    manifest.unlink()

    for column, metric, k in COLUMNS:
        label = "beta-hat(0)" if k == 0 else f"beta-hat({RIDGE_LAMBDA})"
        for name in PREDICTORS:
            assert (
                papers_cli.main(
                    [
                        "claim",
                        PAPER_ID,
                        "--claim-id",
                        _suite(column, name),
                        "--metric",
                        metric,
                        "--unit",
                        "coefficient",
                        "--value",
                        str(TABLE_7_3[name][k]),
                        "--tolerance",
                        str(CELL_TOLERANCE),
                        "--source",
                        f"Table 7.3 (p.100), row {name}, column {label}",
                        "--dir",
                        str(papers_dir),
                    ]
                )
                == 0
            )
    assert papers_cli.main(["verify", "--dir", str(papers_dir)]) == 0
    data_path = papers_dir / PAPER_ID / "diabetes.csv"

    # 2. Commit 1: evaluation script + calibration plan (one target per table cell).
    eval_py = study_dir / "src" / "eval_casi_ridge.py"
    eval_py.write_text(EVAL_SCRIPT)
    eval_py.chmod(0o755)
    candidate_sources = [{"path": eval_py.relative_to(workspace).as_posix(), "sha256": digest(eval_py.read_bytes())}]
    uris = [
        {"value": eval_py.as_uri(), "executable": True},
        {"value": data_path.as_uri()},
    ]
    uri_sha256 = {"eval_casi_ridge.py": digest(eval_py.read_bytes()), "diabetes.csv": DATA_SHA256}

    cal_spec_path = study_dir / "specs" / "cal-table73.json"
    cal_spec = {
        "name": "cal-table73",
        "command": f"python3 eval_casi_ridge.py table --data diabetes.csv --lam {RIDGE_LAMBDA} --out cal_report.json",
        "cpus": 1,
        "mem": 256,
        "gpus": 0,
        "max_completion_s": 60,
        "uris": uris,
        "uri_sha256": uri_sha256,
        "input_regime": "casi_diabetes_n442_p10",
        "collect": ["cal_report.json"],
        "provenance": {"study": "ridge-repro", "paper": PAPER_ID},
        "preregistration": "../research/registrations/cal-table73.json",
    }
    cal_sha = spec_digest(cal_spec)

    plan_path = res_dir / "calibration" / "plan.json"
    targets = []
    for column, metric, k in COLUMNS:
        for name in PREDICTORS:
            published = TABLE_7_3[name][k]
            targets.append(
                {
                    "suite": _suite(column, name),
                    "metric": metric,
                    "unit": "coefficient",
                    "protocol": (
                        "Predictors centered and scaled to unit Euclidean norm, response centered (eq. 7.35); "
                        f"beta-hat(lambda) = (S + lambda I)^-1 X'y (eq. 7.36), lambda = {0 if k == 0 else RIDGE_LAMBDA}"
                    ),
                    "acceptance_rule": f"abs(reproduced - {published}) <= {CELL_TOLERANCE}",
                    "reference_identity": f"{PAPER_ID}:{_suite(column, name)}",
                }
            )
    plan = {
        "version": 1,
        "study": "ridge-repro",
        "benchmark_snapshot": f"casi-diabetes-csv@sha256:{DATA_SHA256[:12]}",
        "container_image_digest": "host:python3-stdlib",
        "targets": targets,
        "candidate_sources": candidate_sources,
        "calibration_spec_sha256": [cal_sha],
    }
    plan_path.write_text(json.dumps(plan, indent=2) + "\n")
    c1 = _git_commit_all(workspace, "Commit 1: paper collection, evaluation script, and calibration plan")

    # 3. Commit 2: calibration registration + spec, then run the calibration.
    cal_spec_path.write_text(json.dumps(cal_spec, indent=2) + "\n")
    cal_reg_path = res_dir / "registrations" / "cal-table73.json"
    cal_reg = {
        "version": 1,
        "study": "ridge-repro",
        "kind": "calibration",
        "hypothesis": "All 20 coefficients of Table 7.3 reproduce within half a unit of the printed last digit.",
        "decision_rule": f"Accept calibration if every cell satisfies abs(reproduced - published) <= {CELL_TOLERANCE}.",
        "spec_sha256": cal_sha,
        "calibration_plan": _ref(workspace, plan_path),
    }
    cal_reg_path.write_text(json.dumps(cal_reg, indent=2) + "\n")
    c2 = _git_commit_all(workspace, "Commit 2: preregister calibration spec cal-table73")

    validate_preregistration(cal_spec, spec_dir=cal_spec_path.parent)
    assert bench_cli.main(["-c", str(cfg_path), "-s", str(state_dir), "submit", str(cal_spec_path), "--id", "cal-table73-1"]) == 0
    assert bench_cli.main(["-c", str(cfg_path), "-s", str(state_dir), "run"]) == 0

    cal_run_dirs = list((state_dir / "results" / "cal-table73-1").iterdir())
    assert len(cal_run_dirs) == 1
    cal_out = cal_run_dirs[0]
    cal_report = json.loads((cal_out / "cal_report.json").read_text())
    cal_manifest_sha = hashlib.sha256((cal_out / "manifest.json").read_bytes()).hexdigest()
    reproduced = {
        "b0": cal_report["beta_hat_0"],
        "b01": cal_report["beta_hat_lambda"],
    }
    deviations = {
        _suite(column, name): abs(reproduced[column][name] - TABLE_7_3[name][k])
        for column, _metric, k in COLUMNS
        for name in PREDICTORS
    }
    max_dev = max(deviations.values())
    accepted = max_dev <= CELL_TOLERANCE

    # 4. Commit 3: one reproduced observation per cell + the calibration assessment.
    obs_refs = []
    anchors = []
    for column, metric, k in COLUMNS:
        for name in PREDICTORS:
            suite = _suite(column, name)
            obs_path = res_dir / "calibration" / f"obs-{suite}.json"
            obs_path.write_text(
                json.dumps(
                    {
                        "study": "ridge-repro",
                        "suite": suite,
                        "metric": metric,
                        "unit": "coefficient",
                        "value": reproduced[column][name],
                        "manifest_sha256": cal_manifest_sha,
                        "candidate_sources": candidate_sources,
                        "provenance": {"run_id": "cal-table73-1", "task_id": cal_out.name},
                    },
                    indent=2,
                )
                + "\n"
            )
            obs_refs.append(_ref(workspace, obs_path))
            anchors.append(
                {
                    "suite": suite,
                    "kind": "published_reference",
                    "metric": metric,
                    "unit": "coefficient",
                    "value": TABLE_7_3[name][k],
                    "source": f"{PAPER_ID}:{suite}",
                    "snapshot_id": f"casi-2016-corrected-2021@sha256:{PDF_SHA256[:12]}",
                }
            )
    assessment_path = res_dir / "calibration" / "assessment.json"
    worst = max(deviations, key=deviations.get)
    assessment = {
        "version": 1,
        "study": "ridge-repro",
        "plan_sha256": digest(plan_path.read_bytes()),
        "decision": "accepted" if accepted else "rejected",
        "assessor": "walkthrough",
        "rationale": f"All 20 Table 7.3 cells reproduced; largest deviation {max_dev:.4f} ({worst}).",
        "reference_comparison": f"max abs(reproduced - published) = {max_dev:.4f}; tolerance {CELL_TOLERANCE}",
        "limitations": (
            "Coefficient columns only; the sd(0) and sd(0.1) columns are not reproduced. "
            "Values printed to one decimal, so agreement is to that precision."
        ),
        "reproduced_observations": obs_refs,
        "reference_anchors": anchors,
    }
    assessment_path.write_text(json.dumps(assessment, indent=2) + "\n")
    c3 = _git_commit_all(workspace, "Commit 3: record 20 calibration observations and the assessment")
    if not accepted:
        raise SystemExit(f"calibration rejected: {worst} deviates by {max_dev:.4f} > {CELL_TOLERANCE}")

    # 5. Commit 4: question + experiment prediction + registration, then run the experiment.
    q_path = res_dir / "nodes" / "Q-ridge-out-of-sample.md"
    q_path.write_text(
        "---\n"
        "id: Q-ridge-out-of-sample\n"
        "type: question\n"
        "title: Does the Table 7.3 ridge penalty also lower out-of-sample prediction error on the diabetes data?\n"
        "date: 2026-12-11\n"
        "status: open\n"
        f"decision: Compare {CV_FOLDS}-fold cross-validated MSE of OLS and ridge at lambda={RIDGE_LAMBDA}, the table's value, without retuning.\n"
        "result: Pending experiment E-ridge-cv10.\n"
        "---\n\n"
        f"Table 7.3 shows ridge at `lambda={RIDGE_LAMBDA}` shrinking several coefficients sharply (`tc`, `ldl`, `hdl`). "
        "The book does not report whether that shrinkage improves prediction on held-out patients.\n"
    )

    prediction = f"mse_ratio_ridge_over_ols <= 1.0 ({CV_FOLDS}-fold CV, observation i in fold i mod {CV_FOLDS})"
    e_head = (
        "---\n"
        "id: E-ridge-cv10\n"
        "type: experiment\n"
        f"title: {CV_FOLDS}-fold cross-validated MSE of OLS vs ridge (lambda={RIDGE_LAMBDA}) on the diabetes data\n"
        "date: 2026-12-11\n"
    )
    e_path = res_dir / "nodes" / "E-ridge-cv10.md"
    e_path.write_text(
        e_head
        + "status: open\n"
        "motivated_by: [Q-ridge-out-of-sample]\n"
        f"question: Is ridge (lambda={RIDGE_LAMBDA}) cross-validated MSE no larger than OLS cross-validated MSE?\n"
        f"prediction: {prediction}\n"
        "runs: [exp-cv10-1]\n"
        "result: Pending execution.\n"
        "---\n\n"
        "Preregistered out-of-sample comparison; lambda fixed from Table 7.3, scaling recomputed on each training fold.\n"
    )

    exp_spec_path = study_dir / "specs" / "exp-cv10.json"
    exp_spec = {
        "name": "exp-cv10",
        "command": f"python3 eval_casi_ridge.py cv --data diabetes.csv --lam {RIDGE_LAMBDA} --folds {CV_FOLDS} --out exp_report.json",
        "cpus": 1,
        "mem": 256,
        "gpus": 0,
        "max_completion_s": 60,
        "uris": uris,
        "uri_sha256": uri_sha256,
        "input_regime": "casi_diabetes_n442_p10",
        "collect": ["exp_report.json"],
        "provenance": {"study": "ridge-repro", "paper": PAPER_ID},
        "preregistration": "../research/registrations/exp-cv10.json",
    }
    exp_sha = spec_digest(exp_spec)
    exp_spec_path.write_text(json.dumps(exp_spec, indent=2) + "\n")

    exp_reg_path = res_dir / "registrations" / "exp-cv10.json"
    exp_reg = {
        "version": 1,
        "study": "ridge-repro",
        "kind": "experiment",
        "hypothesis": f"Ridge at lambda={RIDGE_LAMBDA} predicts held-out patients no worse than OLS ({CV_FOLDS}-fold CV MSE).",
        "decision_rule": "Mark supported if mse_ratio_ridge_over_ols <= 1.0; refuted otherwise.",
        "spec_sha256": exp_sha,
        "calibration_plan": _ref(workspace, plan_path),
        "calibration_assessment": _ref(workspace, assessment_path),
    }
    exp_reg_path.write_text(json.dumps(exp_reg, indent=2) + "\n")
    c4 = _git_commit_all(workspace, "Commit 4: preregister E-ridge-cv10 prediction and spec")

    validate_preregistration(exp_spec, spec_dir=exp_spec_path.parent)
    assert bench_cli.main(["-c", str(cfg_path), "-s", str(state_dir), "submit", str(exp_spec_path), "--id", "exp-cv10-1"]) == 0
    assert bench_cli.main(["-c", str(cfg_path), "-s", str(state_dir), "run"]) == 0

    exp_run_dirs = list((state_dir / "results" / "exp-cv10-1").iterdir())
    assert len(exp_run_dirs) == 1
    exp_out = exp_run_dirs[0]
    exp_report = json.loads((exp_out / "exp_report.json").read_text())
    ratio = exp_report["mse_ratio_ridge_over_ols"]
    supported = ratio <= 1.0
    ols_mse, ridge_mse = exp_report["ols_cv_mse"], exp_report["ridge_cv_mse"]
    verdict = "no larger than" if supported else "larger than"

    # 6. Commit 5: measurements TSV, finding, closed-out nodes, claim ledger.
    q_path.write_text(
        q_path.read_text()
        .replace("status: open", "status: answered")
        .replace(
            "result: Pending experiment E-ridge-cv10.",
            f"result: Answered by E-ridge-cv10 — ridge CV MSE {ridge_mse:.1f} vs OLS {ols_mse:.1f} (ratio {ratio:.4f}).",
        )
        + f"\n- 2026-12-11: Answered by `E-ridge-cv10` (`exp-cv10-1`, ratio `{ratio:.4f}`).\n"
    )
    e_path.write_text(
        e_head
        + f"status: {'supported' if supported else 'refuted'}\n"
        "motivated_by: [Q-ridge-out-of-sample]\n"
        "supports: [F-ridge-cv10]\n"
        "# closeout: no new question - single preregistered comparison, settled within scope\n"
        f"question: Is ridge (lambda={RIDGE_LAMBDA}) cross-validated MSE no larger than OLS cross-validated MSE?\n"
        f"prediction: {prediction}\n"
        "runs: [exp-cv10-1]\n"
        f"result: exp-cv10-1 — OLS CV MSE {ols_mse:.2f} vs ridge CV MSE {ridge_mse:.2f} (ratio {ratio:.4f}).\n"
        "---\n\n"
        "## Results\n\n"
        f"Run `exp-cv10-1`: OLS {CV_FOLDS}-fold CV MSE `{ols_mse:.2f}`, ridge `{ridge_mse:.2f}`, ratio `{ratio:.4f}`.\n\n"
        "## Conclusion\n\n"
        f"The prediction is {'supported' if supported else 'refuted'}: ridge cross-validated MSE was {verdict} OLS.\n"
    )
    f_path = res_dir / "nodes" / "F-ridge-cv10.md"
    f_path.write_text(
        "---\n"
        "id: F-ridge-cv10\n"
        "type: finding\n"
        f"title: Ridge at lambda={RIDGE_LAMBDA} gives {CV_FOLDS}-fold CV MSE {verdict} OLS on the diabetes data\n"
        "date: 2026-12-11\n"
        "status: current\n"
        "kind: observation\n"
        f"scope: CASI diabetes data (n=442, p=10), unit-norm scaling per training fold, folds by index mod {CV_FOLDS}, lambda={RIDGE_LAMBDA}\n"
        f"result: Ridge CV MSE {ridge_mse:.2f} vs OLS CV MSE {ols_mse:.2f} (ratio {ratio:.4f}).\n"
        "---\n\n"
        "Observed in preregistered run `exp-cv10-1` after reproducing Table 7.3 (`cal-table73-1`).\n"
    )

    m_path = res_dir / "measurements" / "E-ridge-cv10.tsv"
    m_path.write_text(
        "suite\tdataset\ttier\tmetric\tvalue\tunit\tcondition\trun\n"
        f"ridge-cv\tcasi_diabetes\tols_baseline\tcv_mse\t{ols_mse:.6f}\tsquared_error\tols_fp64\texp-cv10-1\n"
        f"ridge-cv\tcasi_diabetes\tridge_table73\tcv_mse\t{ridge_mse:.6f}\tsquared_error\tridge_lam{RIDGE_LAMBDA}_fp64\texp-cv10-1\n"
        f"ridge-cv\tcasi_diabetes\tridge_table73\tmse_ratio_ridge_over_ols\t{ratio:.6f}\tratio\tridge_lam{RIDGE_LAMBDA}_fp64\texp-cv10-1\n"
    )

    claims_md = workspace / "reports" / "01-ridge-repro" / "claims.md"
    claims_md.parent.mkdir(parents=True, exist_ok=True)
    claims_md.write_text(
        "# Claim Ledger: Ridge Regression on the Diabetes Data (CASI Table 7.3)\n\n"
        "| # | Claim | Type | Evidence | Scope |\n"
        "|---|---|---|---|---|\n"
        f"| 1 | All 20 coefficients of Table 7.3 reproduce; largest deviation `{max_dev:.4f}` (`{worst}`). | observation | `runs/ridge-repro/results/cal-table73-1/{cal_out.name}/cal_report.json` | Efron & Hastie (2016) Table 7.3, eq. 7.35 scaling |\n"
        f"| 2 | {CV_FOLDS}-fold CV MSE: OLS `{ols_mse:.2f}`, ridge (lambda={RIDGE_LAMBDA}) `{ridge_mse:.2f}`, ratio `{ratio:.4f}`. | observation | `runs/ridge-repro/results/exp-cv10-1/{exp_out.name}/exp_report.json` | n=442, folds by index mod {CV_FOLDS} |\n"
        f"| 3 | Ridge penalty `lambda = {RIDGE_LAMBDA}`. | parameter | `specs/cal-table73.json` | Taken from Table 7.3; not tuned |\n"
    )

    # First run without --check so README.md generated table & Mermaid blocks splice in cleanly.
    assert graph_cli.main(["check", str(res_dir), "--check-runs"]) == 0
    c5 = _git_commit_all(workspace, "Commit 5: record measurements, finding, claim ledger, and study graph")

    # 7. Commit 6: the paper (paper-writing skill). The worked example's main.tex and figures.py
    #    are copied in with the run artifacts they read; the PDF is built when tectonic is installed.
    paper_dir = claims_md.parent / "paper"
    shutil.copytree(EXAMPLE_PAPER, paper_dir, ignore=shutil.ignore_patterns("data", "figures", "numbers.*", "tab_*", "*.pdf", "*.log"))
    (paper_dir / "data").mkdir()
    shutil.copyfile(cal_out / "cal_report.json", paper_dir / "data" / "cal_report.json")
    shutil.copyfile(exp_out / "exp_report.json", paper_dir / "data" / "exp_report.json")
    shutil.copyfile(papers_dir / PAPER_ID / "paper.json", paper_dir / "data" / "paper.json")
    shutil.copyfile(papers_dir / "references.bib", paper_dir / "references.bib")
    report_pdf = None
    if shutil.which("tectonic"):
        subprocess.run([str(BUILD_PAPER), str(paper_dir)], check=True)
        report_pdf = paper_dir / "main.pdf"
    else:
        print("note: tectonic not installed; paper sources copied but not compiled (brew install tectonic)")
    rel_paper = paper_dir.relative_to(workspace).as_posix()
    # Artifact files are checked relative to the study's research/ directory.
    files = [paper_dir / "main.tex", paper_dir / "figures.py"] + ([report_pdf] if report_pdf else [])
    files_field = ", ".join(Path(os.path.relpath(f, res_dir)).as_posix() for f in files)
    (res_dir / "nodes" / "A-ridge-repro-report.md").write_text(
        "---\n"
        "id: A-ridge-repro-report\n"
        "type: artifact\n"
        f"title: Reproduction report for CASI Table {TABLE_LABEL} and the cross-validation check\n"
        "date: 2026-12-11\n"
        "status: current\n"
        "kind: report\n"
        "describes: [E-ridge-cv10, F-ridge-cv10]\n"
        f"files: [{files_field}]\n"
        f"result: Preprint reporting all 20 reproduced cells (max deviation {max_dev:.4f}) and the CV ratio {ratio:.4f}.\n"
        "---\n\n"
        f"Built with `skills/paper-writing/scripts/build_paper.sh {rel_paper}`; every number comes from `figures.py`.\n"
    )
    assert graph_cli.main(["check", str(res_dir), "--check-runs"]) == 0
    c6 = _git_commit_all(workspace, "Commit 6: reproduction report (paper) and its artifact node")

    # Final strict check + mechanical close-out audit + lineage trace
    assert graph_cli.main(["check", str(res_dir), "--check", "--check-runs"]) == 0
    assert graph_cli.main(["audit", str(res_dir), "--all"]) == 0
    assert graph_cli.main(["lineage", str(res_dir), "E-ridge-cv10"]) == 0
    graph_html = workspace / "preview" / "ridge-repro-graph.html"
    assert graph_cli.main(["view", str(res_dir), "--out", str(graph_html)]) == 0

    summary = {
        "workspace": str(workspace),
        "paper_pdf": str(papers_dir / PAPER_ID / "casi.pdf"),
        # Observation: book page 100 is page 118 of the PDF (front matter is unnumbered).
        "paper_table": "Table 7.3, book page 100 (PDF page 118)",
        "graph_view": str(graph_html),
        "claims": str(claims_md),
        "report_pdf": str(report_pdf) if report_pdf else None,
        "backend_config": str(cfg_path),
        "commits": [c1[:10], c2[:10], c3[:10], c4[:10], c5[:10], c6[:10]],
        "calibration_max_abs_deviation": max_dev,
        "calibration_worst_cell": worst,
        "experiment_ols_cv_mse": ols_mse,
        "experiment_ridge_cv_mse": ridge_mse,
        "experiment_ratio": ratio,
        "supported": supported,
    }
    print("\n=== Table 7.3 Reproduction Walkthrough Passed ===")
    print(json.dumps(summary, indent=2))
    return summary


def main() -> int:
    ap = argparse.ArgumentParser(description="Reproduce CASI Table 7.3 and run one preregistered experiment, in 5 commits.")
    ap.add_argument("--workspace", type=Path, default=Path("/tmp/research-harness-demo"))
    ap.add_argument(
        "--deploy",
        type=Path,
        default=None,
        help="Backend config (deploy/*.toml) to run the specs on; default is the workspace's local.toml",
    )
    ap.add_argument(
        "--artifact-cache",
        type=Path,
        default=None,
        help="Directory to keep downloaded PDF/data between runs (checked by SHA-256)",
    )
    args = ap.parse_args()
    run_walkthrough(args.workspace, deploy=args.deploy, artifact_cache=args.artifact_cache)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
