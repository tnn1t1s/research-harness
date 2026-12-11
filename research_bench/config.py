"""Deployment and execution backend configuration, loaded from a TOML file.

Supports three execution backends behind identical preregistration and run-manifest guarantees:
- `backend = "local"`  — executes in an isolated local sandbox directory (workstation or on-instance GPU)
- `backend = "ssh"`    — executes on a standalone remote GPU host over SSH/SCP (e.g. AWS g6.2xlarge)
- `backend = "medios"` — subscribes to a Medios HTTP v1 resource controller and launches on offered GPU nodes
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, fields
from pathlib import Path

BACKENDS = ("local", "ssh", "medios")


def validate_volume(vol: dict, label: str = "volume") -> dict:
    """Validate a bind-mount volume entry (absolute host/container paths, RW/RO)."""
    if not isinstance(vol, dict):
        raise ValueError(f"{label}: volume must be a mapping")
    forbidden = set(vol) & {"source", "image"}
    if forbidden:
        raise ValueError(f"{label}: unsupported volume keys {sorted(forbidden)} (bind mounts only)")
    unknown = set(vol) - {"host_path", "container_path", "mode"}
    if unknown:
        raise ValueError(f"{label}: unknown volume keys {sorted(unknown)}")
    host_path = vol.get("host_path")
    container_path = vol.get("container_path")
    mode = vol.get("mode", "RW")
    if not isinstance(host_path, str) or not host_path.startswith("/"):
        raise ValueError(f"{label}: host_path must be an absolute path")
    if not isinstance(container_path, str) or not container_path.startswith("/"):
        raise ValueError(f"{label}: container_path must be an absolute path")
    if mode not in ("RW", "RO"):
        raise ValueError(f"{label}: mode {mode!r} must be 'RW' or 'RO'")
    return {"host_path": host_path, "container_path": container_path, "mode": mode}


@dataclass(frozen=True)
class Config:
    backend: str

    # --- Medios cluster settings (required when backend == "medios") ---
    controller: str | None
    node_work_dir: str | None
    containerizer: str | None
    framework_name: str
    user: str | None
    principal: str
    role: str

    # --- Direct local / SSH settings ---
    work_dir: str | None             # optional local sandbox base dir (defaults to <state_dir>/sandboxes)
    ssh_host: str | None             # required when backend == "ssh" (e.g. "ubuntu@203.0.113.10" or "gpu-box")
    ssh_port: int
    ssh_identity_file: str | None
    ssh_extra_args: tuple[str, ...]
    remote_work_dir: str

    # --- Placement / resource isolation ---
    host_attribute: str | None
    node_id: str | None
    slot_resource: str | None
    slot_amount: float

    # --- Environment & volume hygiene ---
    default_volumes: tuple[dict, ...]
    default_cache_env: dict[str, str]

    # --- Protocol timing & safety limits ---
    failover_timeout_s: float
    heartbeat_misses: int
    request_retry_initial_s: float
    request_retry_max_s: float
    request_deadline_s: float
    resubscribe_backoff_initial_s: float
    resubscribe_backoff_max_s: float
    decline_refuse_s: float
    kill_wait_s: float
    max_record_bytes: int
    max_collect_bytes: int
    auto_retry_limit: int
    max_concurrent: int = 1


DEFAULTS = {
    "backend": "medios",
    "controller": None,
    "node_work_dir": None,
    "containerizer": None,
    "framework_name": "research-bench",
    "user": None,
    "principal": "run:research-bench",
    "role": "*",
    "work_dir": None,
    "ssh_host": None,
    "ssh_port": 22,
    "ssh_identity_file": None,
    "ssh_extra_args": (),
    "remote_work_dir": "/tmp/research-bench-runs",
    "host_attribute": None,
    "node_id": None,
    "slot_resource": None,
    "slot_amount": 1.0,
    "default_volumes": (),
    "default_cache_env": {},
    "failover_timeout_s": 86400.0,
    "heartbeat_misses": 5,
    "request_retry_initial_s": 2.0,
    "request_retry_max_s": 15.0,
    "request_deadline_s": 3600.0,
    "resubscribe_backoff_initial_s": 1.0,
    "resubscribe_backoff_max_s": 15.0,
    "decline_refuse_s": 5.0,
    "kill_wait_s": 120.0,
    "max_record_bytes": 4 * 1024 * 1024,
    "max_collect_bytes": 16 * 1024 * 1024,
    "auto_retry_limit": 2,
    "max_concurrent": 1,
}


def load(path: Path) -> Config:
    raw = tomllib.loads(path.read_text())
    # If `controller` is absent and `backend` is omitted, infer ssh if ssh_host is set else local?
    # No: keep explicit validation so misconfigured Medios configs fail closed!
    names = {f.name for f in fields(Config)}
    unknown = set(raw) - names
    if unknown:
        raise SystemExit(f"{path}: unknown config keys {sorted(unknown)}")
    merged = {**DEFAULTS, **raw}
    vols = tuple(
        validate_volume(v, f"{path}: default_volumes[{i}]")
        for i, v in enumerate(merged["default_volumes"])
    )
    cache_env = {str(k): str(v) for k, v in dict(merged["default_cache_env"]).items()}
    ssh_extra = tuple(str(x) for x in merged["ssh_extra_args"])
    merged["default_volumes"] = vols
    merged["default_cache_env"] = cache_env
    merged["ssh_extra_args"] = ssh_extra
    cfg = Config(**merged)

    if cfg.backend not in BACKENDS:
        raise SystemExit(f"{path}: backend {cfg.backend!r} must be one of {BACKENDS}")
    if int(cfg.max_concurrent) < 1:
        raise SystemExit(f"{path}: max_concurrent must be >= 1, got {cfg.max_concurrent}")

    if cfg.backend == "medios":
        missing_medios = [
            k for k in ("controller", "node_work_dir", "containerizer", "user") if not getattr(cfg, k)
        ]
        if missing_medios:
            raise SystemExit(f"{path}: backend='medios' requires config keys {missing_medios}")
        if cfg.containerizer not in ("medios", "docker_shell"):
            raise SystemExit(f"{path}: containerizer {cfg.containerizer!r} must be 'medios' or 'docker_shell'")
        kind, _, name = cfg.principal.partition(":")
        if kind not in ("operator", "team", "run") or not name:
            raise SystemExit(f"{path}: principal {cfg.principal!r} must be operator:/team:/run:<name>")
    elif cfg.backend == "ssh":
        if not cfg.ssh_host or not str(cfg.ssh_host).strip():
            raise SystemExit(f"{path}: backend='ssh' requires ssh_host")
        if int(cfg.ssh_port) <= 0:
            raise SystemExit(f"{path}: ssh_port must be positive")
    return cfg


def effective(cfg: Config) -> dict:
    """The values actually in force, recorded with every run manifest."""
    out = {}
    for f in fields(Config):
        v = getattr(cfg, f.name)
        out[f.name] = list(v) if isinstance(v, tuple) else v
    return out
