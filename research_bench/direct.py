"""Direct execution backends (`backend = "local"` and `backend = "ssh"`).

Provides the exact same fail-closed preregistration gate, secret_env redaction,
wrapper host/GPU telemetry, max_collect_bytes guard, timeline_ns, gpu_hours, and
SHA-256 `manifest.json` structure as the Medios cluster framework—without requiring
a cluster scheduler on a standalone workstation or single AWS GPU instance.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shlex
import shutil
import socket
import subprocess
import urllib.parse
import urllib.request
import uuid as uuidlib
from pathlib import Path

from . import __version__, config as configmod, harness_provenance
from .api import CollectTooLargeError
from .framework import build_want, parse_gpu_telemetry_summary, timeline
from .preregistration import CalibrationError, validate_preregistration
from .resources import build_request_resources, requested_gpus
from .store import Store, now_ns
from .wrapper import OPTIONAL_WRAPPER_FILES, WRAPPER_FILES, wrap

log = logging.getLogger(__name__)


def _stage_uris_locally(uris: list[dict], sandbox: Path) -> None:
    for u in uris:
        val = str(u.get("value", ""))
        parsed = urllib.parse.urlsplit(val)
        fname = Path(parsed.path).name or "artifact"
        dest = sandbox / fname
        if val.startswith("file://"):
            src = Path(urllib.request.url2pathname(parsed.path))
            shutil.copy2(src, dest)
        elif val.startswith(("http://", "https://")):
            with urllib.request.urlopen(val, timeout=60) as resp:
                dest.write_bytes(resp.read())
        else:
            raise ValueError(f"unsupported URI scheme: {val!r}")
        if u.get("executable"):
            dest.chmod(dest.stat().st_mode | 0o111)


def _ssh_base_cmd(cfg: configmod.Config) -> list[str]:
    assert cfg.ssh_host is not None
    cmd = ["ssh", "-p", str(cfg.ssh_port), "-o", "BatchMode=yes"]
    if cfg.ssh_identity_file:
        cmd.extend(["-i", str(Path(cfg.ssh_identity_file).expanduser())])
    cmd.extend(cfg.ssh_extra_args)
    cmd.append(cfg.ssh_host)
    return cmd


def _scp_base_cmd(cfg: configmod.Config) -> list[str]:
    cmd = ["scp", "-P", str(cfg.ssh_port), "-o", "BatchMode=yes", "-q"]
    if cfg.ssh_identity_file:
        cmd.extend(["-i", str(Path(cfg.ssh_identity_file).expanduser())])
    cmd.extend(cfg.ssh_extra_args)
    return cmd


class DirectRunner:
    """Execute queued experiments sequentially on `local` or `ssh` backend."""

    def __init__(self, cfg: configmod.Config, store: Store):
        assert cfg.backend in ("local", "ssh")
        self.cfg = cfg
        self.store = store
        self.framework_id = f"{cfg.backend}-{cfg.framework_name}"
        store.set_meta("framework_id", self.framework_id)

    def run(self) -> None:
        while True:
            exp = self.store.next_queued()
            if exp is None:
                return
            self._execute_one(exp)

    def _execute_one(self, exp) -> None:
        spec = json.loads(exp["spec"])
        try:
            validate_preregistration(spec)
        except CalibrationError as e:
            self.store.set_experiment(exp["id"], "failed", f"calibration gate: {e}")
            return

        secret_keys = list(spec.get("secret_env", []))
        secret_values: dict[str, str] = {}
        missing_secrets = []
        for k in secret_keys:
            val = os.environ.get(k, "").strip()
            if not val:
                missing_secrets.append(k)
            else:
                secret_values[k] = val
        if missing_secrets:
            self.store.set_experiment(
                exp["id"],
                "failed",
                f"missing required secret_env in local environment: {', '.join(missing_secrets)}",
            )
            return

        n = len(self.store.attempts_for(exp["id"])) + 1
        task_id = f"resb-{exp['id']}-a{n}-{uuidlib.uuid4().hex[:8]}"
        t_req = now_ns()
        want = build_want(self.cfg, spec)
        resources = build_request_resources(want)
        base_env = {**self.cfg.default_cache_env, **{k: str(v) for k, v in spec.get("env", {}).items()}}
        wire_env = {**base_env, **secret_values}
        stored_env = {**base_env, **{k: "<redacted>" for k in secret_keys}}
        wrapped_script = wrap(spec["command"], spec.get("uri_sha256"))

        node_id = socket.gethostname() if self.cfg.backend == "local" else str(self.cfg.ssh_host)
        stored_task = {
            "name": task_id,
            "task_id": {"value": task_id},
            "node_id": {"value": node_id},
            "backend": self.cfg.backend,
            "resources": resources,
            "command": {
                "shell": True,
                "value": wrapped_script,
                "environment": {
                    "variables": [{"name": k, "value": v} for k, v in sorted(stored_env.items())]
                },
            },
            "max_completion_time": {"nanoseconds": int(spec["max_completion_s"] * 1e9)},
            "labels": {
                "labels": [
                    {"key": "research-bench.experiment", "value": exp["id"]},
                    {"key": "research-bench.attempt", "value": str(n)},
                    {"key": "research-bench.version", "value": __version__},
                ]
            },
        }

        self.store.add_attempt(
            task_id=task_id,
            experiment_id=exp["id"],
            attempt=n,
            node_id=node_id,
            node_url=None,
            offer_id=f"{self.cfg.backend}-direct",
            state="TASK_STARTING",
            resources=json.dumps(resources),
            task_info=json.dumps(stored_task),
            requested_ns=t_req,
            offered_ns=t_req,
            launch_sent_ns=t_req,
            starting_ns=t_req,
        )
        self.store.set_experiment(exp["id"], "active")

        if self.cfg.backend == "local":
            self._run_local(exp, spec, task_id, wrapped_script, wire_env)
        else:
            self._run_ssh(exp, spec, task_id, wrapped_script, wire_env)

    def _run_local(self, exp, spec: dict, task_id: str, wrapped_script: str, wire_env: dict[str, str]) -> None:
        base_work = Path(self.cfg.work_dir).expanduser().resolve() if self.cfg.work_dir else (self.store.dir / "sandboxes").resolve()
        sandbox = base_work / exp["id"] / task_id
        sandbox.mkdir(parents=True, exist_ok=True)
        out = self.store.dir / "results" / exp["id"] / task_id
        out.mkdir(parents=True, exist_ok=True)

        try:
            _stage_uris_locally(spec.get("uris", []), sandbox)
        except Exception as e:
            t_end = now_ns()
            self.store.update_attempt(
                task_id,
                state="TASK_FAILED",
                reason="URI_FETCH_FAILED",
                message=str(e),
                terminal_ns=t_end,
            )
            self.store.set_experiment(exp["id"], "failed", f"URI fetch failed: {e}")
            self._collect_from_dir(exp, spec, task_id, sandbox, str(sandbox), out)
            return

        run_env = {**os.environ, **wire_env}
        stdout_path = sandbox / "stdout"
        stderr_path = sandbox / "stderr"
        script_path = sandbox / ".resb_entry.sh"
        script_path.write_text(wrapped_script)

        t_run = now_ns()
        self.store.update_attempt(task_id, state="TASK_RUNNING", running_ns=t_run, container_id=task_id)
        log.info("running %s locally in %s", task_id, sandbox)

        timed_out = False
        rc = 1
        with stdout_path.open("wb") as fout, stderr_path.open("wb") as ferr:
            try:
                proc = subprocess.run(
                    ["sh", str(script_path)],
                    cwd=str(sandbox),
                    env=run_env,
                    stdout=fout,
                    stderr=ferr,
                    timeout=float(spec["max_completion_s"]),
                )
                rc = proc.returncode
            except subprocess.TimeoutExpired:
                timed_out = True

        t_term = now_ns()
        if timed_out:
            self.store.update_attempt(
                task_id,
                state="TASK_FAILED",
                reason="REASON_MAX_COMPLETION_TIME_REACHED",
                message=f"exceeded max_completion_s={spec['max_completion_s']}",
                terminal_ns=t_term,
            )
            self.store.set_experiment(exp["id"], "failed", "TASK_FAILED REASON_MAX_COMPLETION_TIME_REACHED")
        elif rc == 0:
            self.store.update_attempt(task_id, state="TASK_FINISHED", message="exit 0", terminal_ns=t_term)
            self.store.set_experiment(exp["id"], "done")
        else:
            self.store.update_attempt(
                task_id,
                state="TASK_FAILED",
                reason="NONZERO_EXIT",
                message=f"exit {rc}",
                terminal_ns=t_term,
            )
            self.store.set_experiment(exp["id"], "failed", f"TASK_FAILED exit {rc}")

        self._collect_from_dir(exp, spec, task_id, sandbox, str(sandbox), out)

    def _run_ssh(self, exp, spec: dict, task_id: str, wrapped_script: str, wire_env: dict[str, str]) -> None:
        assert self.cfg.ssh_host is not None
        remote_box = f"{self.cfg.remote_work_dir.rstrip('/')}/{exp['id']}/{task_id}"
        out = self.store.dir / "results" / exp["id"] / task_id
        out.mkdir(parents=True, exist_ok=True)
        staging = (self.store.dir / "ssh_staging" / exp["id"] / task_id).resolve()
        staging.mkdir(parents=True, exist_ok=True)

        # Build remote bootstrap script exporting env vars safely (never passed on process argv).
        env_lines = [f"export {k}={shlex.quote(v)}" for k, v in sorted(wire_env.items())]
        full_remote_script = "\n".join(["set -u", *env_lines, wrapped_script])
        local_entry = staging / ".resb_entry.sh"
        local_entry.write_text(full_remote_script)

        try:
            _stage_uris_locally(spec.get("uris", []), staging)
        except Exception as e:
            t_end = now_ns()
            self.store.update_attempt(
                task_id, state="TASK_FAILED", reason="URI_FETCH_FAILED", message=str(e), terminal_ns=t_end
            )
            self.store.set_experiment(exp["id"], "failed", f"URI fetch failed: {e}")
            self._collect_from_dir(exp, spec, task_id, staging, f"{self.cfg.ssh_host}:{remote_box}", out)
            return

        # Create remote sandbox and copy staged files.
        ssh_cmd = _ssh_base_cmd(self.cfg)
        mk = subprocess.run([*ssh_cmd, f"mkdir -p {shlex.quote(remote_box)}"], capture_output=True, text=True, timeout=30)
        if mk.returncode != 0:
            t_end = now_ns()
            msg = mk.stderr.strip() or f"ssh mkdir exited {mk.returncode}"
            self.store.update_attempt(task_id, state="TASK_FAILED", reason="SSH_CONNECT_FAILED", message=msg, terminal_ns=t_end)
            self.store.set_experiment(exp["id"], "failed", f"SSH setup failed: {msg}")
            self._collect_from_dir(exp, spec, task_id, staging, f"{self.cfg.ssh_host}:{remote_box}", out)
            return

        to_upload = [str(p) for p in staging.iterdir()]
        if to_upload:
            up = subprocess.run(
                [*_scp_base_cmd(self.cfg), *to_upload, f"{self.cfg.ssh_host}:{remote_box}/"],
                capture_output=True,
                text=True,
                timeout=120,
            )
            if up.returncode != 0:
                t_end = now_ns()
                msg = up.stderr.strip() or f"scp upload exited {up.returncode}"
                self.store.update_attempt(task_id, state="TASK_FAILED", reason="SCP_UPLOAD_FAILED", message=msg, terminal_ns=t_end)
                self.store.set_experiment(exp["id"], "failed", f"SCP upload failed: {msg}")
                self._collect_from_dir(exp, spec, task_id, staging, f"{self.cfg.ssh_host}:{remote_box}", out)
                return

        t_run = now_ns()
        self.store.update_attempt(task_id, state="TASK_RUNNING", running_ns=t_run, container_id=task_id)
        log.info("running %s via SSH on %s:%s", task_id, self.cfg.ssh_host, remote_box)

        remote_exec = f"cd {shlex.quote(remote_box)} && sh .resb_entry.sh >stdout 2>stderr"
        timed_out = False
        rc = 1
        try:
            proc = subprocess.run(
                [*ssh_cmd, remote_exec],
                capture_output=True,
                timeout=float(spec["max_completion_s"]),
            )
            rc = proc.returncode
        except subprocess.TimeoutExpired:
            timed_out = True

        # Pull back stdout, stderr, wrapper files, and requested collect artifacts.
        pulled_dir = staging / "pulled"
        pulled_dir.mkdir(parents=True, exist_ok=True)
        for rel in ("stdout", "stderr", *WRAPPER_FILES, *OPTIONAL_WRAPPER_FILES, *spec.get("collect", [])):
            dest_file = pulled_dir / rel
            dest_file.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(
                [*_scp_base_cmd(self.cfg), f"{self.cfg.ssh_host}:{remote_box}/{rel}", str(dest_file)],
                capture_output=True,
                timeout=120,
            )

        t_term = now_ns()
        if timed_out:
            self.store.update_attempt(
                task_id,
                state="TASK_FAILED",
                reason="REASON_MAX_COMPLETION_TIME_REACHED",
                message=f"exceeded max_completion_s={spec['max_completion_s']}",
                terminal_ns=t_term,
            )
            self.store.set_experiment(exp["id"], "failed", "TASK_FAILED REASON_MAX_COMPLETION_TIME_REACHED")
        elif rc == 0:
            self.store.update_attempt(task_id, state="TASK_FINISHED", message="exit 0", terminal_ns=t_term)
            self.store.set_experiment(exp["id"], "done")
        else:
            self.store.update_attempt(
                task_id,
                state="TASK_FAILED",
                reason="NONZERO_EXIT",
                message=f"exit {rc}",
                terminal_ns=t_term,
            )
            self.store.set_experiment(exp["id"], "failed", f"TASK_FAILED exit {rc}")

        self._collect_from_dir(exp, spec, task_id, pulled_dir, f"{self.cfg.ssh_host}:{remote_box}", out)

    def _collect_from_dir(
        self,
        exp,
        spec: dict,
        task_id: str,
        source_dir: Path,
        sandbox_label: str,
        out: Path,
    ) -> None:
        files: dict[str, dict] = {}
        for name in ("stdout", "stderr", *WRAPPER_FILES, *spec.get("collect", [])):
            src = source_dir / name
            if not src.is_file():
                files[name] = {"error": f"file not found: {name}"}
                continue
            size = src.stat().st_size
            if size > self.cfg.max_collect_bytes:
                files[name] = {
                    "error": str(
                        CollectTooLargeError(
                            f"{name}: size {size} bytes exceeds max_collect_bytes ({self.cfg.max_collect_bytes})"
                        )
                    )
                }
                continue
            data = src.read_bytes()
            dest = out / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            files[name] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}

        for opt_name in OPTIONAL_WRAPPER_FILES:
            src = source_dir / opt_name
            if src.is_file() and src.stat().st_size <= self.cfg.max_collect_bytes:
                data = src.read_bytes()
                dest = out / opt_name
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)
                files[opt_name] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}

        a = self.store.attempt(task_id)
        assert a is not None
        exp_fresh = self.store.experiment(exp["id"])
        assert exp_fresh is not None
        tl = timeline(a, out)
        gpus = requested_gpus(build_want(self.cfg, spec))
        cmd_dur_ns = tl["node_clock"]["command_duration"]
        gpu_hours = (cmd_dur_ns / 1e9 / 3600.0) * gpus if (cmd_dur_ns is not None and gpus > 0) else 0.0
        manifest = {
            "research_harness": harness_provenance(),
            "backend": self.cfg.backend,
            "experiment": {k: exp_fresh[k] for k in exp_fresh.keys() if k != "spec"} | {"spec": spec},
            "attempt": {k: a[k] for k in a.keys() if k not in ("task_info", "resources")}
            | {"task_info": json.loads(a["task_info"]), "resources": json.loads(a["resources"])},
            "framework_id": self.framework_id,
            "sandbox": sandbox_label,
            "files": files,
            "updates": [],
            "timeline_ns": tl,
            "compute": {
                "requested_gpus": gpus,
                "gpu_hours": round(gpu_hours, 6),
                "gpu_telemetry": parse_gpu_telemetry_summary(out),
            },
            "config": configmod.effective(self.cfg),
        }
        (out / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str) + "\n")
        self.store.update_attempt(task_id, collected_ns=now_ns(), result_dir=str(out))
        log.info("%s: results in %s", task_id, out)
