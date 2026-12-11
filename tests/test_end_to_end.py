"""End-to-end and fail-closed gate tests for research-harness."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from examples_loader import ARTIFACT_CACHE, load_walkthrough_module
from research_bench import cli as bench_cli
from research_bench.preregistration import CalibrationError, spec_digest, validate_preregistration
from research_harness import cli as root_cli
from research_lineage import cli as graph_cli
from research_papers.catalog import verify_collection

ROOT = Path(__file__).resolve().parent.parent


def test_end_to_end_walkthrough_and_secret_redaction(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mod = load_walkthrough_module()
    ws = tmp_path / "demo-ws"
    summary = mod.run_walkthrough(ws, artifact_cache=ARTIFACT_CACHE)

    assert summary["calibration_max_abs_deviation"] <= mod.CELL_TOLERANCE
    assert summary["supported"] is True
    assert summary["cells_within_tolerance"] == 20

    # Graph view: one self-contained page, every node present, no external requests
    page = Path(summary["graph_view"]).read_text()
    for nid in ("Q-table73-reproduces", "E-table73-repro", "F-table73-repro", "A-ridge-repro-report"):
        assert f'data-id="ridge-repro/{nid}"' in page
    assert "http://" not in page and "https://" not in page
    assert Path(summary["paper_pdf"]).read_bytes()[:5] == b"%PDF-"

    # Reproduction paper: sources and inputs always copied; PDF built when tectonic is installed
    paper_dir = ws / "reports" / "01-ridge-repro" / "paper"
    for name in ("main.tex", "figures.py", "references.bib", "data/cal_report.json", "data/paper.json"):
        assert (paper_dir / name).is_file()
    if shutil.which("tectonic"):
        assert Path(summary["report_pdf"]).read_bytes()[:5] == b"%PDF-"
        numbers = json.loads((paper_dir / "numbers.json").read_text())
        assert numbers["NCellsWithin"] == numbers["NCells"] == "20"
    else:
        assert summary["report_pdf"] is None

    # Export portable JSON graph and dry-run sync keys
    res_dir = ws / "studies" / "01-ridge-repro" / "research"
    exported_path = tmp_path / "exported.json"
    assert graph_cli.main(["export", str(res_dir), str(exported_path), "--check-runs"]) == 0
    exported = json.loads(exported_path.read_text())
    assert exported["format"] == "research-harness-graph"
    assert len(exported["nodes"]) == 4
    assert len(exported["measurements"]) == 21  # 20 coefficient cells + the aggregate max deviation
    assert graph_cli.main(["sync", str(res_dir), "--outbox", str(tmp_path / "outbox.json"), "--dry-run"]) == 0

    # Test fail-closed gate: tampering with spec command after registration must be rejected
    cal_spec_path = ws / "studies" / "01-ridge-repro" / "specs" / "cal-table73.json"
    tampered = json.loads(cal_spec_path.read_text())
    tampered["command"] = tampered["command"].replace("--lam 0.1", "--lam 0.5")
    with pytest.raises(CalibrationError, match="spec differs from preregistered"):
        validate_preregistration(tampered, spec_dir=cal_spec_path.parent)

    # Test secret_env redaction in manifest.json and SQLite store
    monkeypatch.setenv("DEMO_API_TOKEN", "super-secret-value-do-not-leak")
    sec_spec_path = ws / "studies" / "01-ridge-repro" / "specs" / "exp-secret.json"
    sec_spec = {
        "name": "exp-secret",
        "command": "python3 -c \"import os, pathlib; assert os.environ['DEMO_API_TOKEN'].startswith('super-'); pathlib.Path('ok.txt').write_text('ok')\"",
        "cpus": 1,
        "mem": 256,
        "gpus": 0,
        "max_completion_s": 30,
        "secret_env": ["DEMO_API_TOKEN"],
        "collect": ["ok.txt"],
        "preregistration": "../research/registrations/exp-secret.json",
    }
    sec_spec_path.write_text(json.dumps(sec_spec, indent=2) + "\n")
    plan_path = res_dir / "calibration" / "plan.json"
    assess_path = res_dir / "calibration" / "assessment.json"
    sec_reg_path = res_dir / "registrations" / "exp-secret.json"
    sec_reg_path.write_text(
        json.dumps(
            {
                "version": 1,
                "study": "ridge-repro",
                "kind": "experiment",
                "hypothesis": "Secret env reaches task runtime while remaining redacted in stored task_info and manifest.",
                "decision_rule": "Task exits 0 and manifest contains zero occurrences of secret value.",
                "spec_sha256": spec_digest(sec_spec),
                "calibration_plan": {
                    "path": plan_path.relative_to(ws).as_posix(),
                    "sha256": hashlib.sha256(plan_path.read_bytes()).hexdigest(),
                },
                "calibration_assessment": {
                    "path": assess_path.relative_to(ws).as_posix(),
                    "sha256": hashlib.sha256(assess_path.read_bytes()).hexdigest(),
                },
            },
            indent=2,
        )
        + "\n"
    )
    subprocess.run(["git", "-C", str(ws), "add", "-A"], check=True)
    subprocess.run(
        ["git", "-C", str(ws), "-c", "user.name=Test", "-c", "user.email=t@example.org", "commit", "-q", "-m", "reg secret"],
        check=True,
    )

    cfg_path = ws / "deploy" / "local.toml"
    state_dir = ws / "runs" / "ridge-repro"
    assert bench_cli.main(["-c", str(cfg_path), "-s", str(state_dir), "submit", str(sec_spec_path), "--id", "exp-secret-1"]) == 0
    assert bench_cli.main(["-c", str(cfg_path), "-s", str(state_dir), "run"]) == 0

    sec_out = next((state_dir / "results" / "exp-secret-1").iterdir())
    manifest_text = (sec_out / "manifest.json").read_text()
    assert "super-secret-value-do-not-leak" not in manifest_text
    assert "<redacted>" in manifest_text
    assert (sec_out / "ok.txt").read_text() == "ok"


def test_fail_closed_paper_checksum_and_same_commit_prediction(tmp_path: Path) -> None:
    mod = load_walkthrough_module()
    ws = tmp_path / "neg-ws"
    mod.run_walkthrough(ws, artifact_cache=ARTIFACT_CACHE)

    # 1. Tampering with a staged paper file must fail `research-papers verify`
    staged_csv = ws / "papers" / mod.PAPER_ID / "diabetes.csv"
    staged_csv.write_text("corrupted,data\n")
    errs = verify_collection(ws / "papers")
    assert any("SHA-256 mismatch" in e for e in errs)

    # 2. Committing prediction and measurements in the SAME commit must fail `research-graph check`
    res_dir = ws / "studies" / "01-ridge-repro" / "research"
    bad_e = res_dir / "nodes" / "E-retroactive.md"
    bad_e.write_text(
        "---\n"
        "id: E-retroactive\n"
        "type: experiment\n"
        "title: Retroactive prediction committed together with measurements\n"
        "date: 2026-12-11\n"
        "status: supported\n"
        "question: Did prediction come first?\n"
        "prediction: ratio <= 0.5\n"
        "runs: [cal-table73-1]\n"
        "result: Should fail prediction-before-measurement check.\n"
        "---\n\nBody.\n"
    )
    bad_m = res_dir / "measurements" / "E-retroactive.tsv"
    bad_m.write_text(
        "suite\tdataset\ttier\tmetric\tvalue\tunit\tcondition\trun\n"
        "s\td\tt\tm\t0.1\tratio\tc\tcal-table73-1\n"
    )
    subprocess.run(["git", "-C", str(ws), "add", "-A"], check=True)
    subprocess.run(
        ["git", "-C", str(ws), "-c", "user.name=Test", "-c", "user.email=t@example.org", "commit", "-q", "-m", "same commit cheat"],
        check=True,
    )
    assert graph_cli.main(["check", str(res_dir)]) == 1


def test_doctor_and_well_known_skills_manifest(tmp_path: Path) -> None:
    assert root_cli.main(["doctor", "--json"]) == 0

    import importlib.util

    spec = importlib.util.spec_from_file_location("build_site", ROOT / "scripts" / "build_site.py")
    assert spec and spec.loader
    bs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bs)
    test_site = tmp_path / "site"
    idx = bs.build_site(
        base_url="https://example.org/research-harness",
        repo_slug="tnn1t1s/research-harness",
        site_dir=test_site,
    )

    index_path = test_site / ".well-known" / "agent-skills" / "index.json"
    assert index_path.is_file()
    assert (test_site / ".nojekyll").is_file()
    assert (test_site / "try.txt").is_file()
    assert len(idx["skills"]) == 7
    assert idx["skills"][0]["name"] == "research-graph"

    for entry in idx["skills"]:
        src_md = ROOT / "skills" / entry["name"] / "SKILL.md"
        site_md = test_site / "skills" / entry["name"] / "SKILL.md"
        assert src_md.is_file() and site_md.is_file()
        expected_sha = hashlib.sha256(src_md.read_bytes()).hexdigest()
        assert entry["sha256"] == expected_sha
        assert hashlib.sha256(site_md.read_bytes()).hexdigest() == expected_sha
