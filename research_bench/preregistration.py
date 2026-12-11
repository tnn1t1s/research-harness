"""Fail-closed git-ancestry calibration and preregistration gate (DR-0001).

Enforces strict commit ordering in the study's git repository:
  1. calibration/plan.json
  2. calibration registration(s) -> calibration run(s)
  3. reproduced observation(s) + accepted calibration/assessment.json
  4. experiment registration(s) -> experiment run(s)

Every top-level field of a job spec except `preregistration` is covered by `spec_digest`.
There is no skip flag.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import subprocess
import sys
from pathlib import Path

STUDY_ID_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")


class CalibrationError(ValueError):
    pass


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def spec_digest(spec: dict) -> str:
    return digest(
        json.dumps(
            {k: v for k, v in spec.items() if k != "preregistration"},
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    )


def git(root: Path, *args: str) -> bytes:
    try:
        return subprocess.check_output(["git", "-C", str(root), *args], stderr=subprocess.PIPE)
    except subprocess.CalledProcessError as e:
        raise CalibrationError("preregistration git check failed: " + e.stderr.decode().strip()) from e


def repo_root(path: Path) -> Path:
    target = path if path.is_dir() else path.parent
    return Path(git(target, "rev-parse", "--show-toplevel").decode().strip()).resolve()


def committed(root: Path, relative: str) -> tuple[bytes, str]:
    if not isinstance(relative, str):
        raise CalibrationError("record paths must be strings")
    p = (root / relative).resolve()
    if not p.is_relative_to(root) or p == root:
        raise CalibrationError("record path escapes repository")
    rel = p.relative_to(root).as_posix()
    data = git(root, "show", "HEAD:" + rel)
    if not p.is_file() or p.read_bytes() != data:
        raise CalibrationError(f"{rel}: must be committed and unchanged")
    for c in git(root, "log", "--reverse", "--format=%H", "--", rel).decode().splitlines():
        try:
            historical = git(root, "show", c + ":" + rel)
        except CalibrationError:
            continue
        if historical == data:
            return data, c
    raise CalibrationError(f"{rel}: no committed history")


def older(root: Path, first: str, later: str, message: str) -> None:
    if first == later:
        raise CalibrationError(message)
    try:
        git(root, "merge-base", "--is-ancestor", first, later)
    except CalibrationError as e:
        raise CalibrationError(message) from e


def required_text(record: dict, names: tuple[str, ...]) -> None:
    for key in names:
        if not isinstance(record.get(key), str) or not record[key].strip():
            raise CalibrationError(f"missing nonempty {key}")


def finite_number(value, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise CalibrationError(f"{label} must be a finite number")
    return float(value)


def reference(root: Path, ref) -> tuple[bytes, str]:
    if not isinstance(ref, dict) or set(ref) != {"path", "sha256"}:
        raise CalibrationError("references require path and sha256")
    data, commit = committed(root, ref["path"])
    if digest(data) != ref["sha256"]:
        raise CalibrationError("reference hash mismatch: " + ref["path"])
    return data, commit


def _validate_target(target: dict) -> tuple[str, str, str]:
    if not isinstance(target, dict):
        raise CalibrationError("calibration plan targets must be objects")
    required_text(target, ("suite", "metric", "unit", "protocol", "acceptance_rule", "reference_identity"))
    return target["suite"], target["metric"], target["unit"]


def _validate_observation(obs: dict, study: str, targets: dict[str, tuple[str, str]], candidates: list) -> str:
    if not isinstance(obs, dict):
        raise CalibrationError("reproduced observation must be an object")
    required_text(obs, ("suite", "metric", "unit", "manifest_sha256"))
    if obs.get("study") != study:
        raise CalibrationError("reproduced observation study mismatch")
    suite = obs["suite"]
    if suite not in targets:
        raise CalibrationError(f"reproduced observation suite {suite!r} not in calibration plan targets")
    exp_metric, exp_unit = targets[suite]
    if obs["metric"] != exp_metric or obs["unit"] != exp_unit:
        raise CalibrationError(f"reproduced observation metric/unit mismatch for suite {suite!r}")
    if obs.get("candidate_sources") != candidates:
        raise CalibrationError(f"reproduced observation candidate_sources mismatch for suite {suite!r}")
    finite_number(obs.get("value"), f"reproduced observation value ({suite})")
    if not isinstance(obs.get("provenance"), dict) or not obs["provenance"]:
        raise CalibrationError(f"reproduced observation missing provenance ({suite})")
    return suite


def _validate_anchor(anchor: dict, targets: dict[str, tuple[str, str]]) -> str:
    if not isinstance(anchor, dict):
        raise CalibrationError("reference anchor must be an object")
    required_text(anchor, ("suite", "kind", "metric", "unit", "source", "snapshot_id"))
    if anchor["kind"] not in ("published_reference", "self_anchored_control"):
        raise CalibrationError("reference anchor kind must be 'published_reference' or 'self_anchored_control'")
    suite = anchor["suite"]
    if suite not in targets:
        raise CalibrationError(f"reference anchor suite {suite!r} not in calibration plan targets")
    exp_metric, exp_unit = targets[suite]
    if anchor["metric"] != exp_metric or anchor["unit"] != exp_unit:
        raise CalibrationError(f"reference anchor metric/unit mismatch for suite {suite!r}")
    finite_number(anchor.get("value"), f"reference anchor value ({suite})")
    return suite


def validate_preregistration(spec: dict, spec_dir: Path | None = None) -> None:
    try:
        _validate(spec, spec_dir=spec_dir)
    except CalibrationError:
        raise
    except (ValueError, TypeError, KeyError, OSError) as e:
        raise CalibrationError("invalid preregistration: " + str(e)) from e


def _validate(spec: dict, spec_dir: Path | None = None) -> None:
    location = spec.get("preregistration")
    if not isinstance(location, str) or not location:
        raise CalibrationError("calibration gate: spec requires a committed preregistration path")
    base = spec_dir if spec_dir is not None else Path.cwd()
    path = (base / location).resolve() if not Path(location).is_absolute() else Path(location).resolve()
    root = repo_root(path.parent)
    data, reg_commit = committed(root, str(path))
    reg = json.loads(data)
    if reg.get("version") != 1 or reg.get("kind") not in ("calibration", "experiment"):
        raise CalibrationError("registration requires version 1 and kind calibration or experiment")
    required_text(reg, ("study", "hypothesis", "decision_rule"))
    if reg.get("spec_sha256") != spec_digest(spec):
        raise CalibrationError("spec differs from preregistered command/resources/inputs")

    plan_data, plan_commit = reference(root, reg.get("calibration_plan"))
    plan = json.loads(plan_data)
    if plan.get("version") != 1 or plan.get("study") != reg["study"]:
        raise CalibrationError("calibration plan version/study mismatch")
    required_text(plan, ("benchmark_snapshot", "container_image_digest"))
    if "@sha256:" not in plan["container_image_digest"] and not plan["container_image_digest"].startswith("host:"):
        raise CalibrationError("calibration plan container_image_digest must be pinned with @sha256: or start with host:")

    raw_targets = plan.get("targets")
    if not isinstance(raw_targets, list) or not raw_targets:
        raise CalibrationError("calibration plan requires a nonempty targets list")
    targets: dict[str, tuple[str, str]] = {}
    for t in raw_targets:
        suite, metric, unit = _validate_target(t)
        if suite in targets:
            raise CalibrationError(f"calibration plan has duplicate target suite {suite!r}")
        targets[suite] = (metric, unit)

    candidates = plan.get("candidate_sources")
    if not isinstance(candidates, list) or not candidates:
        raise CalibrationError("calibration plan must bind candidate_sources")
    for ref in candidates:
        reference(root, ref)

    older(root, plan_commit, reg_commit, "calibration plan must precede experiment registration")
    if reg["kind"] == "calibration":
        if reg["spec_sha256"] not in plan.get("calibration_spec_sha256", []):
            raise CalibrationError("calibration run is not explicitly allowed by the committed plan")
        return

    assessment_data, assessment_commit = reference(root, reg.get("calibration_assessment"))
    assessment = json.loads(assessment_data)
    if assessment.get("version") != 1 or assessment.get("study") != reg["study"]:
        raise CalibrationError("calibration assessment version/study mismatch")
    if assessment.get("plan_sha256") != digest(plan_data) or assessment.get("decision") != "accepted":
        raise CalibrationError("calibration assessment must accept the committed plan")
    required_text(assessment, ("assessor", "rationale", "reference_comparison", "limitations"))

    older(root, plan_commit, assessment_commit, "calibration plan must precede accepted assessment")
    older(root, assessment_commit, reg_commit, "accepted calibration assessment must precede experiment registration")

    obs_refs = assessment.get("reproduced_observations")
    if not isinstance(obs_refs, list) or not obs_refs:
        raise CalibrationError("calibration assessment requires nonempty reproduced_observations")
    seen_obs: set[str] = set()
    for ref in obs_refs:
        obs_bytes, obs_commit = reference(root, ref)
        if obs_commit != assessment_commit:
            older(root, obs_commit, assessment_commit, "reproduced observation must be committed by assessment")
        suite = _validate_observation(json.loads(obs_bytes), reg["study"], targets, candidates)
        if suite in seen_obs:
            raise CalibrationError(f"duplicate reproduced observation for suite {suite!r}")
        seen_obs.add(suite)
    missing_obs = set(targets) - seen_obs
    if missing_obs:
        raise CalibrationError(f"calibration assessment missing reproduced_observations for suites {sorted(missing_obs)}")

    anchors = assessment.get("reference_anchors")
    if not isinstance(anchors, list) or not anchors:
        raise CalibrationError("calibration assessment requires nonempty reference_anchors")
    seen_anchors: set[str] = set()
    for a in anchors:
        suite = _validate_anchor(a, targets)
        if suite in seen_anchors:
            raise CalibrationError(f"duplicate reference anchor for suite {suite!r}")
        seen_anchors.add(suite)
    missing_anchors = set(targets) - seen_anchors
    if missing_anchors:
        raise CalibrationError(f"calibration assessment missing reference_anchors for suites {sorted(missing_anchors)}")


def init_study(
    study_dir: Path,
    *,
    study_id: str,
    title: str,
    primary_metric: str | None = None,
    primary_unit: str | None = None,
    runs_rel: str | None = None,
) -> Path:
    if not STUDY_ID_RE.match(study_id):
        raise CalibrationError(f"study id {study_id!r} must match {STUDY_ID_RE.pattern}")
    study_dir = study_dir.resolve()
    res = study_dir / "research"
    for sub in ("calibration", "registrations", "nodes", "measurements"):
        (res / sub).mkdir(parents=True, exist_ok=True)
    (study_dir / "specs").mkdir(parents=True, exist_ok=True)
    (study_dir / "src").mkdir(parents=True, exist_ok=True)

    if runs_rel is None:
        try:
            import os

            root = repo_root(res)
            runs_target = root / "runs" / study_id / "results"
            computed_runs = Path(os.path.relpath(runs_target, res)).as_posix()
        except CalibrationError:
            computed_runs = f"../../../runs/{study_id}/results"
    else:
        computed_runs = f"{runs_rel.rstrip('/')}/{study_id}/results"

    toml_lines = [
        "[study]",
        f'id = "{study_id}"',
        f'title = "{title}"',
    ]
    if primary_metric:
        toml_lines.append(f'primary_metric = "{primary_metric}"')
    if primary_unit:
        toml_lines.append(f'primary_unit = "{primary_unit}"')
    toml_lines += [
        "",
        "[runs]",
        f'root = "{computed_runs}"',
        "",
    ]
    study_toml = res / "study.toml"
    if not study_toml.exists():
        study_toml.write_text("\n".join(toml_lines))

    readme = res / "README.md"
    if not readme.exists():
        readme.write_text(
            f"# {title}\n\n"
            f"Study ID: `{study_id}`\n\n"
            "<!-- BEGIN GENERATED table -->\n"
            "<!-- END GENERATED table -->\n\n"
            "## Lineage\n\n"
            "<!-- BEGIN GENERATED graph -->\n"
            "<!-- END GENERATED graph -->\n"
        )
    return res


def main(argv: list[str] | None = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    # Backwards compatibility: `research-prereg path/to/spec.json` -> `research-prereg check path/to/spec.json`
    if raw_args and raw_args[0] not in ("check", "digest", "ref", "init", "-h", "--help"):
        raw_args = ["check", *raw_args]

    ap = argparse.ArgumentParser(prog="research-prereg", description="Scaffold and verify fail-closed study preregistrations.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_chk = sub.add_parser("check", help="Verify git-ancestry preregistration and calibration for a job spec")
    p_chk.add_argument("spec_path", type=Path)

    p_dig = sub.add_parser("digest", help="Compute canonical spec_sha256 for a job spec JSON")
    p_dig.add_argument("spec_path", type=Path)

    p_ref = sub.add_parser("ref", help="Compute {path, sha256} JSON reference for a repo-tracked file")
    p_ref.add_argument("file_path", type=Path)

    p_init = sub.add_parser("init", help="Scaffold a new study directory layout")
    p_init.add_argument("study_dir", type=Path)
    p_init.add_argument("--id", required=True, help="Study ID slug (lowercase letters, digits, hyphens)")
    p_init.add_argument("--title", required=True, help="Human-readable study title")
    p_init.add_argument("--metric", default=None, help="Optional primary metric name")
    p_init.add_argument("--unit", default=None, help="Optional primary metric unit")

    args = ap.parse_args(raw_args)
    try:
        if args.cmd == "check":
            spec_path = args.spec_path.resolve()
            spec = json.loads(spec_path.read_text())
            validate_preregistration(spec, spec_dir=spec_path.parent)
            print(f"ok: {spec_path.name} (spec_sha256={spec_digest(spec)[:16]}...)")
            return 0
        if args.cmd == "digest":
            spec = json.loads(args.spec_path.resolve().read_text())
            print(spec_digest(spec))
            return 0
        if args.cmd == "ref":
            fpath = args.file_path.resolve()
            if not fpath.is_file():
                raise CalibrationError(f"file not found: {fpath}")
            try:
                root = repo_root(fpath)
                rel = fpath.relative_to(root).as_posix()
            except CalibrationError:
                rel = fpath.as_posix()
            print(json.dumps({"path": rel, "sha256": digest(fpath.read_bytes())}))
            return 0
        if args.cmd == "init":
            res = init_study(
                args.study_dir,
                study_id=args.id,
                title=args.title,
                primary_metric=args.metric,
                primary_unit=args.unit,
            )
            print(f"initialized study {args.id!r} at {res}")
            return 0
    except CalibrationError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
