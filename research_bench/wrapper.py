"""Shell wrapper executed inside every task sandbox (local, SSH, or Medios).

Captures host and GPU telemetry (including live peak VRAM and power sampling when
`nvidia-smi` is available), optional URI SHA-256 verification, POSIX-safe nanosecond
wall-clock timestamps, and exit status without altering the wrapped command's exit code.
"""

from __future__ import annotations

import shlex

NOW_NS_SNIPPET = (
    "if command -v python3 >/dev/null 2>&1; then "
    "python3 -c 'import time; print(time.time_ns())'; "
    "else t=$(date +%s%N 2>/dev/null); case \"$t\" in *[!0-9]*|\"\") echo \"$(date +%s)000000000\";; *) echo \"$t\";; esac; fi"
)

MACHINE_PROBE = r"""
{
  echo "date_utc=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "hostname=$(hostname)"
  echo "user=$(id -un 2>/dev/null || echo unknown)"
  echo "uname=$(uname -a)"
  echo "nproc=$(nproc 2>/dev/null || sysctl -n hw.ncpu 2>/dev/null || echo unknown)"
  echo "sandbox=$PWD"
  echo "cuda_visible_devices=${CUDA_VISIBLE_DEVICES:-unset}"
  if command -v nvidia-smi >/dev/null 2>&1; then
    echo "gpu_query_start:"
    nvidia-smi --query-gpu=index,name,uuid,driver_version,memory.total,memory.used,utilization.gpu,power.draw --format=csv,noheader,nounits 2>/dev/null || echo "nvidia_smi_error"
  else
    echo "gpu_query_start=no_nvidia_smi"
  fi
} > resb/machine.txt
"""

GPU_SAMPLER_START = r"""
resb_sampler_pid=""
if command -v nvidia-smi >/dev/null 2>&1; then
  (
    echo "timestamp,index,memory_used_mib,utilization_gpu_pct,power_draw_w" > resb/gpu_samples.csv
    while :; do
      nvidia-smi --query-gpu=timestamp,index,memory.used,utilization.gpu,power.draw --format=csv,noheader,nounits >> resb/gpu_samples.csv 2>/dev/null || true
      sleep 1
    done
  ) &
  resb_sampler_pid=$!
fi
"""

GPU_POST_PROBE = r"""
if [ -n "$resb_sampler_pid" ]; then
  kill "$resb_sampler_pid" 2>/dev/null || true
  wait "$resb_sampler_pid" 2>/dev/null || true
fi
{
  if command -v nvidia-smi >/dev/null 2>&1; then
    echo "gpu_query_end:"
    nvidia-smi --query-gpu=index,name,uuid,memory.used,utilization.gpu,power.draw --format=csv,noheader,nounits 2>/dev/null || echo "nvidia_smi_error"
  fi
} >> resb/machine.txt
"""


def _sha256_check(uri_sha256: dict[str, str] | None) -> str:
    if not uri_sha256:
        return ""
    lines = []
    for filename, expected in sorted(uri_sha256.items()):
        lines.append(
            f"printf '%s  %s\\n' {shlex.quote(expected)} {shlex.quote(filename)} | "
            "(sha256sum -c - || shasum -a 256 -c -) || exit 97"
        )
    return "\n".join(lines) + "\n"


def wrap(command: str, uri_sha256: dict[str, str] | None = None) -> str:
    """Wrap `command` with host/GPU telemetry, optional URI SHA-256 checks, and timing."""
    return (
        "mkdir -p resb\n"
        + MACHINE_PROBE
        + _sha256_check(uri_sha256)
        + GPU_SAMPLER_START
        + f"({NOW_NS_SNIPPET}) > resb/t_start_ns\n"
        + f"sh -c {shlex.quote(command)}\n"
        + "rc=$?\n"
        + f"({NOW_NS_SNIPPET}) > resb/t_end_ns\n"
        + GPU_POST_PROBE
        + "echo $rc > resb/exit_status\n"
        + "exit $rc\n"
    )


WRAPPER_FILES = ("resb/machine.txt", "resb/t_start_ns", "resb/t_end_ns", "resb/exit_status")
OPTIONAL_WRAPPER_FILES = ("resb/gpu_samples.csv",)
