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

### 3. Medios Cluster (`deploy/medios-gpu.toml`, `deploy/medios-local.toml`)
Use when the user gives you a Medios controller URL (for example, *"Medios controller is running on `http://172.31.10.5:5150`"*), or has started a local cluster with the Medios quick-start.

Medios publishes its own agent skills, maintained with its source. Install them when using this backend:

```sh
npx --yes skills add medios-lab/medios
```

(Without Node/npx, clone https://github.com/medios-lab/medios.git and copy its `skills/*` folders into `.agents/skills/`.) Use them for everything about the cluster itself:
- **`medios-inspect`:** before writing the config or sizing a spec, read the controller's registered nodes (`GET_NODES`: active nodes, `total_resources` minus `allocated_resources`, `gpus` metadata labels, `node_info.attributes`) and the node's own flags (`GET_FLAGS`: `containerizers`, `work_dir`). Also use it to triage zero offers, `TASK_LOST`, `TASK_ERROR` and `TASK_FAILED`.
- **`medios-node-setup`:** to stand up or tear down a cluster.
- **`medios-workloads`:** for container images, `command.uris` and stores.

Map what `medios-inspect` reports onto the `research bench` config and spec:

| `research bench` key | Where it comes from |
|---|---|
| `controller` | The controller URL (`http://<host>:<port>`) |
| `node_work_dir` | The node's `work_dir` flag; `research bench` reads collected files from the sandbox under it |
| `containerizer` | `"medios"` if the node's `containerizers` flag includes `medios` |
| `user` | An OS account that exists on every node the tasks may run on. Required and never defaulted: a nonexistent user ends tasks in `TASK_LOST` |
| `host_attribute` | Optional. `"<name>:<value>"` of a node attribute to restrict offers to (e.g. `gpu:l4`); omit to accept any node |
| spec `cpus`, `mem` | At most the node's free `cpus` and `mem`; asking for more declines every offer |
| spec `gpu_metadata` | The exact `metadata.labels` on the node's `gpus` resource; omit when `gpus` has none |

```toml
backend = "medios"
controller = "http://<controller-host>:5150"
node_work_dir = "<node work_dir>"
containerizer = "medios"
framework_name = "research-bench"
user = "<os account on the nodes>"
principal = "run:research-bench"
role = "*"
host_attribute = "gpu:l4"
max_collect_bytes = 16777216
```

For a single-machine cluster started by the Medios quick-start, start from `deploy/medios-local.toml` and add `user` (it is left out so `research bench` refuses the file until it is set). `research bench` must reach both the controller and each node's HTTP address (to read collected files), so run it on the same machine or network as the cluster. Specs that pass files by `file://` URI need that path to exist on the node running the task.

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

## Optional Live Epoch Logging (Trackio)

For multi-epoch training runs, log per-epoch curves (`train_loss`, `val_acc`, `lr`, GPU VRAM) to a Trackio server when configured, while degrading cleanly to stdout when unset:

- Pass `TRACKIO_URL` (e.g., `http://<trackio-host>:31002`) in `env` and `TRACKIO_WRITE_TOKEN` in `secret_env` (never hardcode tokens).
- In the training script, wrap `trackio.init(project=..., name=run_id, config=...)`, `trackio.log({"epoch": epoch, ...})`, and `trackio.finish()` behind an optional guard checking `os.environ.get("TRACKIO_URL")` so the script still runs identically on standalone nodes without a tracker.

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
