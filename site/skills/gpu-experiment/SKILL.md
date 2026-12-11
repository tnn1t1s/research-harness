---
name: gpu-experiment
description: Configure, submit, monitor, and collect preregistered GPU or CPU experiments across local workstations, standalone SSH GPU instances (such as AWS g6.2xlarge), and Medios GPU clusters using research-bench.
---

# Multi-Backend GPU Execution (`research bench`)

`research bench` runs preregistered job specs across three interchangeable backends (`local`, `ssh`, and `medios`) while producing an identical SQLite run ledger, host/GPU telemetry probe (`resb/`), and SHA-256 `manifest.json`.

## Choosing a Backend (`deploy/*.toml`)

### 1. Local Workstation or On-Instance GPU (`deploy/local.toml`)
Use when running directly on a GPU machine (for example, inside an SSH session on a controller/GPU box) or running a quick CPU verification locally:

```toml
backend = "local"
framework_name = "research-local"
max_collect_bytes = 16777216
```

### 2. Standalone Remote GPU over SSH (`deploy/ssh-gpu.toml`)
Use when launching from your laptop onto a standalone cloud GPU instance (such as an AWS `g6.2xlarge` NVIDIA L4) without installing any cluster scheduler daemon:

```toml
backend = "ssh"
ssh_host = "ubuntu@203.0.113.25"
ssh_port = 22
ssh_identity_file = "~/.ssh/id_ed25519"
remote_work_dir = "/tmp/research-bench-runs"
max_collect_bytes = 16777216
```

Verify connectivity before submitting: `ssh -i ~/.ssh/id_ed25519 ubuntu@203.0.113.25 nvidia-smi`.

### 3. Medios GPU Cluster (`deploy/medios-gpu.toml`)
Use when scheduling onto a Medios HTTP v1 resource controller:

```toml
backend = "medios"
controller = "http://127.0.0.1:5150"
node_work_dir = "/var/lib/medios-gpu/node-live"
containerizer = "medios"
framework_name = "research-bench"
user = "ubuntu"
principal = "run:research-bench"
role = "*"
host_attribute = "gpu:l4"
max_collect_bytes = 16777216
```

## Job Spec Contract (`specs/<name>.json`)

```json
{
  "name": "repro-run",
  "command": "python3 run_eval.py --out report.json",
  "cpus": 4,
  "mem": 16384,
  "gpus": 1,
  "max_completion_s": 3600,
  "uris": [
    {"value": "file:///absolute/or/staged/path/run_eval.py", "executable": false}
  ],
  "env": {
    "PYTHONUNBUFFERED": "1"
  },
  "secret_env": [],
  "input_regime": "native",
  "collect": [
    "report.json",
    "measurements.tsv"
  ],
  "provenance": {
    "study": "repro",
    "paper": "author2024"
  },
  "preregistration": "../research/registrations/repro-run.json"
}
```

Key guarantees:
- **Self-contained scripts:** Either embed the runner via base64/heredoc inside `command` (so the exact code bytes are hashed inside `spec_sha256`) or pass `uris` + `uri_sha256` so the wrapper verifies SHA-256 before execution.
- **Secret redaction:** Any environment variable listed in `secret_env` is read from your local environment at launch time and recorded strictly as `"<redacted>"` in `state.db` and `manifest.json`.
- **Small structured collection:** `collect` pulls back compact summary files (`<= 16 MiB` default, guarded by `max_collect_bytes`). Write multi-gigabyte checkpoints or raw predictions to object storage or a mounted volume.

## Submit, Run, Inspect, Retire

```sh
# 1. Validate spec + git-ancestry preregistration and enqueue
research bench -c deploy/ssh-gpu.toml -s runs/repro submit studies/01-repro/specs/repro-run.json --id repro-run-1

# 2. Execute until queue is idle and collect artifacts
research bench -c deploy/ssh-gpu.toml -s runs/repro run

# 3. Check status and locate result_dir
research bench -c deploy/ssh-gpu.toml -s runs/repro status --json

# 4. On Medios clusters, tear down ephemeral framework registration when done
research bench -c deploy/medios-gpu.toml -s runs/repro retire
```

## Returned Run Directory & GPU Telemetry

Every completed attempt writes `runs/<study>/results/<run-id>/<task-id>/`:
- `manifest.json` — SHA-256 and byte size of every collected file, `research-harness` git SHA, `timeline_ns` (`command_duration`), `compute.gpu_hours`, and `compute.gpu_telemetry` (`peak_vram_used_mib`, `peak_gpu_util_pct`, `peak_power_w`).
- `stdout` and `stderr` — complete task logs.
- `resb/machine.txt` and `resb/gpu_samples.csv` — host kernel/CPU count and 1 Hz `nvidia-smi` memory/power time series.
- Every file listed in `spec.collect`.
