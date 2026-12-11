"""Load and validate a study's typed git-native research graph.

Validation is fresh-clone safe by default: git-tracked nodes, edges,
measurement tables, and prediction-before-measurement git ordering are always
checked. Checking local git-ignored run directories under [runs].root is opt-in
(`check_runs=True`).
"""

from __future__ import annotations

import math
import re
import subprocess
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .schema import (
    ARTIFACT_FILES,
    ARTIFACT_KINDS,
    ATTRIBUTION,
    CORE_LISTS,
    EDGES,
    KINDS,
    MEASUREMENT_COLUMNS,
    NOT_RECORDED,
    PREDICTION,
    STUDY_ID_RE,
    TYPES,
)

STUDY_FILE = "study.toml"


@dataclass
class Study:
    dir: Path
    id: str
    title: str
    primary_metric: str | None
    primary_unit: str | None
    runs_root: Path | None
    extra: dict
    links: dict
    nodes: dict = field(default_factory=dict)
    bodies: dict = field(default_factory=dict)
    measurements: dict = field(default_factory=dict)

    def allowed(self, t: str) -> set[str]:
        x = self.extra.get(t, {})
        return (
            set(TYPES[t]["required"])
            | set(x.get("required", []))
            | set(x.get("optional", []))
            | set(EDGES)
            | set(ATTRIBUTION)
            | (set(PREDICTION) if t == "experiment" else set())
            | (set(ARTIFACT_FILES) if t == "artifact" else set())
        )

    def lists(self, t: str) -> set[str]:
        return CORE_LISTS | set(self.extra.get(t, {}).get("lists", []))


def read_study(d: Path | str) -> Study:
    d = Path(d).resolve()
    p = d / STUDY_FILE
    if not p.is_file():
        raise SystemExit(f"{p}: no {STUDY_FILE}")
    cfg = tomllib.loads(p.read_text())
    unknown = set(cfg) - {"study", "runs", "fields", "links"}
    if unknown:
        raise SystemExit(f"{p}: unknown sections {sorted(unknown)}")
    try:
        s = cfg["study"]
        sid, title = s["id"], s["title"]
    except KeyError as e:
        raise SystemExit(f"{p}: missing key {e}")
    bad_study_keys = set(s) - {"id", "title", "primary_metric", "primary_unit"}
    if bad_study_keys:
        raise SystemExit(f"{p}: [study]: unknown keys {sorted(bad_study_keys)}")
    if not re.match(STUDY_ID_RE, sid):
        raise SystemExit(f"{p}: study id {sid!r} must match {STUDY_ID_RE}")
    runs_cfg = cfg.get("runs")
    runs_root = None
    if runs_cfg is not None:
        if "root" not in runs_cfg or set(runs_cfg) != {"root"}:
            raise SystemExit(f"{p}: [runs] must contain only 'root'")
        runs_root = (d / runs_cfg["root"]).resolve()
    extra = cfg.get("fields", {})
    for t, spec in extra.items():
        if t not in TYPES:
            raise SystemExit(f"{p}: [fields.{t}]: no such node type")
        bad = set(spec) - {"required", "optional", "lists"}
        if bad:
            raise SystemExit(f"{p}: [fields.{t}]: unknown keys {sorted(bad)}")
    links = {k: (d / v).resolve() for k, v in cfg.get("links", {}).items()}
    return Study(
        d,
        sid,
        title,
        s.get("primary_metric"),
        s.get("primary_unit"),
        runs_root,
        extra,
        links,
    )


def parse(path: Path, list_fields: set[str]) -> tuple[dict, str]:
    text = path.read_text()
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if not m:
        raise ValueError("no front-matter block")
    meta: dict = {}
    for n, line in enumerate(m.group(1).splitlines(), 2):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if ":" not in line:
            raise ValueError(f"line {n}: expected 'key: value'")
        k, v = line.split(":", 1)
        k, v = k.strip(), v.strip()
        if k in meta:
            raise ValueError(f"line {n}: duplicate key {k}")
        if k in list_fields:
            if not (v.startswith("[") and v.endswith("]")):
                raise ValueError(f"line {n}: {k} must be a [list]")
            parsed_v: object = [x.strip() for x in v[1:-1].split(",") if x.strip()]
        else:
            parsed_v = v
        meta[k] = parsed_v
    return meta, text[m.end() :]


def all_lists(study: Study) -> set[str]:
    out = set(CORE_LISTS)
    for t in TYPES:
        out |= study.lists(t)
    return out


def load_nodes(study: Study) -> list[str]:
    errors = []
    lists = all_lists(study)
    nodes_dir = study.dir / "nodes"
    if not nodes_dir.is_dir():
        return []
    for p in sorted(nodes_dir.glob("*.md")):
        try:
            meta, body = parse(p, lists)
        except ValueError as e:
            errors.append(f"{p.name}: {e}")
            continue
        nid = meta.get("id", "")
        if p.stem != nid:
            errors.append(f"{p.name}: id {nid!r} does not match file name")
        if nid in study.nodes:
            errors.append(f"{p.name}: duplicate id {nid}")
        study.nodes[nid] = meta
        study.bodies[nid] = body
    return errors


def run_ok(study: Study, r: str, check_runs: bool) -> bool:
    if not check_runs or r == NOT_RECORDED or study.runs_root is None:
        return True
    return (study.runs_root / r).is_dir()


def check_node(study: Study, nid: str, meta: dict, check_runs: bool = False) -> list[str]:
    errors = []
    name = f"{nid}.md"
    t = meta.get("type")
    if t not in TYPES:
        return [f"{name}: unknown type {t!r}"]
    spec = TYPES[t]
    for k in spec["required"] + study.extra.get(t, {}).get("required", []):
        if not meta.get(k):
            errors.append(f"{name}: missing {k}")
    unknown = set(meta) - study.allowed(t)
    if unknown:
        errors.append(
            f"{name}: fields {sorted(unknown)} are not declared for a {t} "
            f"(core schema or [fields.{t}] in {STUDY_FILE})"
        )
    for k in set(meta) & (all_lists(study) - study.lists(t)):
        errors.append(f"{name}: {k} is not a list field for a {t}")
    if not nid.startswith(spec["prefix"]):
        errors.append(f"{name}: {t} id must start with {spec['prefix']}")
    if meta.get("status") not in spec["status"]:
        errors.append(f"{name}: status {meta.get('status')!r} not in {sorted(spec['status'])}")
    if t == "finding" and meta.get("kind") not in KINDS:
        errors.append(f"{name}: kind {meta.get('kind')!r} not in {sorted(KINDS)}")
    if t == "artifact":
        kind = meta.get("kind")
        if kind not in ARTIFACT_KINDS:
            errors.append(f"{name}: kind {kind!r} not in {sorted(ARTIFACT_KINDS)}")
        else:
            body = study.bodies.get(nid, "")
            for h in ARTIFACT_KINDS[kind]:
                if not re.search(rf"^{re.escape(h)}\s*$", body, re.M):
                    errors.append(f"{name}: a {kind} artifact needs a '{h}' section")
        for f in meta.get("files", []):
            if not (study.dir / f).exists():
                errors.append(f"{name}: file {f!r} not found relative to {study.dir}")
    if t == "experiment":
        runs = meta.get("runs") or []
        if not runs:
            errors.append(f"{name}: runs is empty; write [{NOT_RECORDED}]")
        for r in runs:
            if not run_ok(study, r, check_runs):
                errors.append(f"{name}: run {r!r} not found under {study.runs_root}")
    return errors


def resolve(study: Study, ref: str, cache: dict) -> dict | None:
    if "/" not in ref:
        return study.nodes.get(ref)
    sid, nid = ref.split("/", 1)
    if sid == study.id:
        return study.nodes.get(nid)
    if sid not in study.links:
        return None
    if sid not in cache:
        other = read_study(study.links[sid])
        if other.id != sid:
            raise SystemExit(f"{study.dir / STUDY_FILE}: link {sid} points at study {other.id!r}")
        load_nodes(other)
        cache[sid] = other
    return cache[sid].nodes.get(nid)


def check_edges(study: Study) -> list[str]:
    errors, cache = [], {}
    for nid, meta in study.nodes.items():
        t = meta.get("type")
        if t not in TYPES:
            continue
        for edge, (srcs, dsts) in EDGES.items():
            targets = meta.get(edge, [])
            if targets and t not in srcs:
                errors.append(f"{nid}: a {t} cannot have {edge}")
            for tgt in targets:
                node = resolve(study, tgt, cache)
                if node is None:
                    errors.append(f"{nid}: {edge} -> {tgt}: no such node")
                elif node.get("type") not in dsts:
                    errors.append(f"{nid}: {edge} -> {tgt}: target is a {node.get('type')}")
    supported = {x for m in study.nodes.values() for x in m.get("supports", [])}
    supported |= {x.split("/", 1)[1] for x in supported if x.startswith(study.id + "/")}
    for nid, meta in study.nodes.items():
        if meta.get("type") == "finding" and meta.get("kind") == "observation" and nid not in supported:
            errors.append(f"{nid}: observation with no experiment that supports it")
    return errors


def load_measurements(study: Study, check_runs: bool = False) -> list[str]:
    errors = []
    d = study.dir / "measurements"
    for p in sorted(d.glob("*.tsv")) if d.is_dir() else []:
        rel = f"measurements/{p.name}"
        node = study.nodes.get(p.stem)
        if node is None or node.get("type") != "experiment":
            errors.append(f"{rel}: no experiment {p.stem}")
            continue
        lines = p.read_text().splitlines()
        if not lines or lines[0].split("\t") != MEASUREMENT_COLUMNS:
            errors.append(f"{rel}: header must be {chr(9).join(MEASUREMENT_COLUMNS)!r}")
            continue
        rows = []
        for n, line in enumerate(lines[1:], 2):
            if not line.strip():
                continue
            cols = line.split("\t")
            if len(cols) != len(MEASUREMENT_COLUMNS):
                errors.append(f"{rel}:{n}: {len(cols)} columns, want {len(MEASUREMENT_COLUMNS)}")
                continue
            row: dict = dict(zip(MEASUREMENT_COLUMNS, cols))
            try:
                val = float(row["value"])
                if not math.isfinite(val):
                    raise ValueError("non-finite")
                row["value"] = val
            except ValueError:
                errors.append(f"{rel}:{n}: value {row['value']!r} is not a finite number")
                continue
            for k in ("suite", "dataset", "tier", "metric", "unit", "condition", "run"):
                if not row[k]:
                    errors.append(f"{rel}:{n}: empty {k}")
            if row["run"] and not run_ok(study, row["run"], check_runs):
                errors.append(f"{rel}:{n}: run {row['run']!r} not found under {study.runs_root}")
            if row["run"] not in node.get("runs", []):
                errors.append(f"{rel}:{n}: run {row['run']!r} is not in {p.stem}'s runs")
            rows.append(row)
        study.measurements[p.stem] = rows
    return errors


def git(study: Study, *args: str) -> tuple[int, str]:
    r = subprocess.run(["git", "-C", str(study.dir), *args], capture_output=True, text=True)
    return r.returncode, r.stdout.strip()


def check_predictions(study: Study) -> list[str]:
    """Require each experiment's `prediction:` commit to strictly precede its measurements commit."""
    errors = []
    for nid, meta in study.nodes.items():
        pred = meta.get("prediction")
        mfile = study.dir / "measurements" / f"{nid}.tsv"
        if meta.get("type") != "experiment" or not pred or not mfile.is_file():
            continue
        nfile = study.dir / "nodes" / f"{nid}.md"
        code, out = git(
            study,
            "log",
            "--full-history",
            "--reverse",
            "--format=%H",
            "-S",
            f"prediction: {pred}",
            "--",
            str(nfile),
        )
        if code != 0:
            errors.append(f"{nid}: git log failed; a prediction needs the study in a git repository")
            continue
        pcommit = out.splitlines()[0] if out else ""
        if not pcommit:
            errors.append(f"{nid}: prediction is not committed, but measurements exist")
            continue
        _, added = git(study, "log", "--full-history", "--diff-filter=A", "--format=%H", "--", str(mfile))
        added = added.splitlines()[-1] if added else ""
        if not added:
            continue
        if added == pcommit or git(study, "merge-base", "--is-ancestor", pcommit, added)[0] != 0:
            errors.append(
                f"{nid}: measurements were added in {added[:12]}, "
                f"not after the prediction commit {pcommit[:12]}"
            )
    return errors


def load(d: Path | str, check_runs: bool = False) -> tuple[Study, list[str]]:
    study = read_study(d)
    errors = load_nodes(study)
    for nid, meta in study.nodes.items():
        errors += check_node(study, nid, meta, check_runs=check_runs)
    errors += check_edges(study)
    errors += load_measurements(study, check_runs=check_runs)
    errors += check_predictions(study)
    return study, errors
