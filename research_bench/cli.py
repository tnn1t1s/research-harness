"""research-bench command line (supports local, SSH, and Medios GPU backends).

  research-bench -c CONFIG -s STATE submit SPEC.json [--id ID]
  research-bench -c CONFIG -s STATE run [--forever]
  research-bench -c CONFIG -s STATE status [--json]
  research-bench -c CONFIG -s STATE cancel ID
  research-bench -c CONFIG -s STATE retry ID
  research-bench -c CONFIG -s STATE retire
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import logging
import re
import sys
import time
import uuid
from pathlib import Path

from . import config as configmod
from .api import Client
from .direct import DirectRunner
from .framework import SUBSCRIBE_OPEN_TIMEOUT_S, Framework
from .preregistration import CalibrationError, validate_preregistration
from .resources import normalize_metadata
from .store import Store

ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
REQUIRED_SPEC = ("command", "cpus", "mem", "max_completion_s")
OPTIONAL_SPEC = (
    "name",
    "disk",
    "gpus",
    "gpu_metadata",
    "resources",
    "uris",
    "uri_sha256",
    "env",
    "secret_env",
    "volumes",
    "collect",
    "provenance",
    "container",
    "input_regime",
    "max_api_usd",
    "preregistration",
)


def _extract_image_name(container: dict, containerizer: str) -> str:
    if containerizer == "medios":
        if container.get("type") != "MEDIOS":
            raise SystemExit("spec: container.type must be 'MEDIOS' for this cluster's containerizer")
        return str(container.get("medios", {}).get("image", {}).get("docker", {}).get("name", ""))
    if container.get("type") != "DOCKER":
        raise SystemExit("spec: container.type must be 'DOCKER' for this cluster's docker_shell containerizer")
    return str(container.get("docker", {}).get("image", ""))


def validate_spec(spec: dict, cfg: configmod.Config) -> None:
    missing = [k for k in REQUIRED_SPEC if k not in spec]
    unknown = [k for k in spec if k not in REQUIRED_SPEC + OPTIONAL_SPEC]
    if missing or unknown:
        raise SystemExit(f"spec: missing {missing}, unknown {unknown}")
    if float(spec["cpus"]) <= 0 or float(spec["mem"]) <= 0 or float(spec["max_completion_s"]) <= 0:
        raise SystemExit("spec: cpus, mem and max_completion_s must be positive")
    if "disk" in spec and float(spec["disk"]) <= 0:
        raise SystemExit("spec: disk must be positive")
    if "gpus" in spec and float(spec["gpus"]) < 0:
        raise SystemExit("spec: gpus cannot be negative")
    if "resources" in spec:
        extra = spec["resources"]
        if not isinstance(extra, dict):
            raise SystemExit("spec: resources must be a mapping of {name: positive_scalar}")
        for rname, rval in extra.items():
            if not isinstance(rname, str) or not rname.strip():
                raise SystemExit("spec: resources keys must be non-empty strings")
            if rname in ("cpus", "mem", "disk", "gpus"):
                raise SystemExit(f"spec: resources cannot override built-in key {rname!r}")
            if float(rval) <= 0:
                raise SystemExit(f"spec: resources[{rname!r}] must be positive")
    if "gpu_metadata" in spec:
        if not spec.get("gpus"):
            raise SystemExit("spec: gpu_metadata requires gpus > 0")
        try:
            normalize_metadata(spec["gpu_metadata"])
        except ValueError as e:
            raise SystemExit(f"spec: invalid gpu_metadata: {e}") from e
    for u in spec.get("uris", []):
        if not str(u.get("value", "")).startswith(("http://", "https://", "file://")):
            raise SystemExit(f"spec: uri {u} must be http(s):// or file://")
    for i, v in enumerate(spec.get("volumes", [])):
        try:
            configmod.validate_volume(v, f"spec: volumes[{i}]")
        except ValueError as e:
            raise SystemExit(str(e)) from e
    if "secret_env" in spec:
        se = spec["secret_env"]
        if not isinstance(se, list) or not all(isinstance(k, str) and ENV_KEY_RE.match(k) for k in se):
            raise SystemExit("spec: secret_env must be a list of valid environment variable names")
        if len(set(se)) != len(se):
            raise SystemExit("spec: secret_env contains duplicate names")
        bad_prefix = [k for k in se if k.startswith("MEDIOS_") or k == "CUDA_VISIBLE_DEVICES"]
        if bad_prefix:
            raise SystemExit(f"spec: secret_env cannot include wrapper-logged keys {bad_prefix}")
        overlap = set(se) & (set(spec.get("env", {})) | set(cfg.default_cache_env))
        if overlap:
            raise SystemExit(f"spec: secret_env keys {sorted(overlap)} must not appear in plaintext env")
    if "input_regime" in spec:
        ir = spec["input_regime"]
        if not isinstance(ir, str) or not ir.strip():
            raise SystemExit("spec: input_regime must be a non-empty string when provided")
    if "max_api_usd" in spec and float(spec["max_api_usd"]) < 0:
        raise SystemExit("spec: max_api_usd cannot be negative")
    if "container" in spec and cfg.backend == "medios":
        assert cfg.containerizer is not None
        image = _extract_image_name(spec["container"], cfg.containerizer)
        if "@sha256:" not in image:
            raise SystemExit(f"spec: container image {image!r} must be pinned by digest (@sha256:...)")


def check_calibration(spec: dict) -> None:
    try:
        validate_preregistration(spec)
    except CalibrationError as e:
        raise SystemExit(str(e)) from e


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="research-bench", description="Submit and run preregistered experiments.")
    ap.add_argument("-c", "--config", type=Path, required=True, help="TOML backend config (local, ssh, or medios)")
    ap.add_argument("-s", "--state", type=Path, required=True, help="state and results directory")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("submit", help="Validate preregistration and enqueue a job spec")
    p.add_argument("spec", type=Path)
    p.add_argument("--id", help="Explicit run ID")

    p = sub.add_parser("run", help="Execute queued runs on the configured backend")
    p.add_argument("--forever", action="store_true", help="keep subscribed when the queue is empty (Medios only)")
    p.add_argument("--max-concurrent", type=int, default=None, help="override max concurrent tasks")

    p = sub.add_parser("status", help="Inspect queued, active, and finished runs")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("cancel", help="Cancel a queued or active run")
    p.add_argument("id")

    p = sub.add_parser("retry", help="Requeue a failed or cancelled run")
    p.add_argument("id")

    sub.add_parser("retire", help="Tear down a Medios framework registration")

    args = ap.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stderr,
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    cfg = configmod.load(args.config)
    store = Store(args.state)

    if args.cmd == "submit":
        spec = json.loads(args.spec.read_text())
        validate_spec(spec, cfg)
        if isinstance(spec.get("preregistration"), str):
            spec["preregistration"] = str((args.spec.resolve().parent / spec["preregistration"]).resolve())
        check_calibration(spec)
        exp_id = args.id or f"{spec.get('name', 'exp')}-{time.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:4]}"
        if not ID_RE.match(exp_id):
            raise SystemExit(f"experiment id {exp_id!r} must match {ID_RE.pattern}")
        store.add_experiment(exp_id, spec)
        print(exp_id)
        return 0

    if args.cmd == "run":
        if args.max_concurrent is not None:
            if args.max_concurrent < 1:
                raise SystemExit("--max-concurrent must be >= 1")
            cfg = dataclasses.replace(cfg, max_concurrent=args.max_concurrent)
        if not store.live_attempts():
            for experiment in store.experiments():
                if experiment["state"] == "queued":
                    check_calibration(json.loads(experiment["spec"]))
        if cfg.backend in ("local", "ssh"):
            DirectRunner(cfg, store).run()
        else:
            assert cfg.controller is not None
            Framework(cfg, store, Client(cfg.controller)).run(until_idle=not args.forever)
        return 0

    if args.cmd == "status":
        rows = []
        for e in store.experiments():
            atts = [dict(a) for a in store.attempts_for(e["id"])]
            rows.append(
                {
                    "id": e["id"],
                    "state": e["state"],
                    "note": e["note"],
                    "attempts": [
                        {k: a[k] for k in ("task_id", "state", "reason", "container_id", "result_dir")}
                        for a in atts
                    ],
                }
            )
        if args.json:
            print(json.dumps({"backend": cfg.backend, "framework_id": store.get_meta("framework_id"), "experiments": rows}, indent=2))
        else:
            print(f"backend={cfg.backend} framework={store.get_meta('framework_id')}")
            for r in rows:
                print(f"{r['id']:48} {r['state']:18} {r['note'] or ''}")
                for a in r["attempts"]:
                    print(f"    {a['task_id']:52} {a['state']:14} {a['reason'] or ''}")
        return 0

    if args.cmd == "cancel":
        prior = store.request_cancel(args.id)
        row = store.experiment(args.id)
        print(f"{args.id}: was {prior}; now {row['state'] if row else 'unknown'}")
        return 0

    if args.cmd == "retry":
        e = store.experiment(args.id)
        if e is None:
            raise SystemExit(f"unknown experiment {args.id!r}")
        if e["state"] not in ("uncertain", "failed", "admission_timeout", "cancelled"):
            raise SystemExit(f"{args.id} is {e['state']}; only finished experiments can be retried")
        check_calibration(json.loads(e["spec"]))
        store.set_experiment(args.id, "queued", f"retried by operator from {e['state']}")
        print(f"{args.id}: queued")
        return 0

    if args.cmd == "retire":
        if cfg.backend != "medios":
            print(f"backend={cfg.backend} has no persistent cluster subscription to retire")
            return 0
        if store.live_attempts():
            raise SystemExit("live attempts exist; cancel them and run until idle first")
        assert cfg.controller is not None
        fw = Framework(cfg, store, Client(cfg.controller))
        if not fw.framework_id:
            raise SystemExit("no framework ID recorded; nothing to retire")
        fw._open()
        assert fw.stream is not None
        fw.stream.events.get(timeout=SUBSCRIBE_OPEN_TIMEOUT_S)
        fw._call({"type": "TEARDOWN"})
        fw._close()
        store.set_meta("retired_framework_id", fw.framework_id)
        store.del_meta("framework_id")
        print(f"tore down {fw.framework_id}")
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
