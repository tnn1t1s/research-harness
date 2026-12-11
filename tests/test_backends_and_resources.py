"""Unit tests for SSH backend, Medios resource metadata carving, RecordIO, and config validation."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from examples_loader import load_walkthrough_module
from research_bench import cli as bench_cli, config as configmod
from research_bench.preregistration import spec_digest
from research_bench.recordio import Decoder, RecordIOError
from research_bench.resources import ResourceRequest, available_scalar, carve_with_remaining, normalize_metadata


def test_config_validation(tmp_path: Path) -> None:
    p_local = tmp_path / "local.toml"
    p_local.write_text('backend = "local"\n')
    cfg = configmod.load(p_local)
    assert cfg.backend == "local"

    p_bad_ssh = tmp_path / "bad_ssh.toml"
    p_bad_ssh.write_text('backend = "ssh"\n')
    with pytest.raises(SystemExit, match="requires ssh_host"):
        configmod.load(p_bad_ssh)

    p_bad_medios = tmp_path / "bad_medios.toml"
    p_bad_medios.write_text('backend = "medios"\ncontroller = "http://127.0.0.1:5150"\n')
    with pytest.raises(SystemExit, match="requires config keys"):
        configmod.load(p_bad_medios)


def test_metadata_aware_gpu_carving_and_recordio() -> None:
    offer_res = [
        {"name": "cpus", "type": "SCALAR", "scalar": {"value": 8.0}},
        {"name": "mem", "type": "SCALAR", "scalar": {"value": 32768.0}},
        {
            "name": "gpus",
            "type": "SCALAR",
            "scalar": {"value": 1.0},
            "metadata": {"labels": [{"key": "class", "value": "l4"}]},
        },
    ]
    l4_meta = normalize_metadata({"class": "l4"})
    a100_meta = normalize_metadata({"class": "a100"})
    assert available_scalar(offer_res, "gpus", l4_meta) == 1.0
    assert available_scalar(offer_res, "gpus", a100_meta) == 0.0

    carved, rem = carve_with_remaining(
        offer_res,
        [ResourceRequest("cpus", 4.0), ResourceRequest("mem", 16384.0), ResourceRequest("gpus", 1.0, l4_meta)],
    )
    assert len(carved) == 3
    assert available_scalar(rem, "cpus") == 4.0
    assert available_scalar(rem, "gpus", l4_meta) == 0.0

    dec = Decoder(max_record_bytes=1024)
    msg = b'{"type":"HEARTBEAT"}'
    framed = f"{len(msg)}\n".encode() + msg
    assert dec.feed(framed[:5]) == []
    assert dec.feed(framed[5:]) == [msg]

    bad = Decoder(max_record_bytes=4)
    with pytest.raises(RecordIOError, match="exceeds limit"):
        bad.feed(b"10\n0123456789")


def test_ssh_backend_simulated_over_local_loopback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Simulate SSH + SCP against a local fake remote directory without network access."""
    mod = load_walkthrough_module()
    ws = tmp_path / "ssh-ws"
    mod.run_walkthrough(ws)

    fake_remote_root = tmp_path / "fake-remote-gpu"
    fake_remote_root.mkdir()

    real_run = subprocess.run

    def fake_subprocess_run(cmd, *args, **kwargs):
        if isinstance(cmd, list) and cmd and cmd[0] == "ssh":
            remote_cmd = cmd[-1]
            return real_run(["sh", "-c", remote_cmd], *args, **kwargs)
        if isinstance(cmd, list) and cmd and cmd[0] == "scp":
            # Either upload: scp ... files... host:dir/  OR download: scp ... host:file local_dest
            srcs_and_dst = [c for c in cmd[1:] if not c.startswith("-") and c not in ("22", "BatchMode=yes")]
            dst = srcs_and_dst[-1]
            srcs = srcs_and_dst[:-1]
            import shutil

            if ":" in dst:
                _, rdir = dst.split(":", 1)
                Path(rdir).mkdir(parents=True, exist_ok=True)
                for s in srcs:
                    shutil.copy2(s, Path(rdir) / Path(s).name)
                return subprocess.CompletedProcess(cmd, 0, "", "")
            if len(srcs) == 1 and ":" in srcs[0]:
                _, rfile = srcs[0].split(":", 1)
                if not Path(rfile).is_file():
                    return subprocess.CompletedProcess(cmd, 1, "", "not found")
                Path(dst).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(rfile, dst)
                return subprocess.CompletedProcess(cmd, 0, "", "")
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", fake_subprocess_run)

    ssh_toml = ws / "deploy" / "ssh-sim.toml"
    ssh_toml.write_text(
        'backend = "ssh"\n'
        'ssh_host = "ubuntu@fake-gpu"\n'
        f'remote_work_dir = "{fake_remote_root.as_posix()}"\n'
    )

    res_dir = ws / "studies" / "01-ridge-repro" / "research"
    plan_path = res_dir / "calibration" / "plan.json"
    assess_path = res_dir / "calibration" / "assessment.json"

    ssh_spec_path = ws / "studies" / "01-ridge-repro" / "specs" / "exp-ssh.json"
    ssh_spec = {
        "name": "exp-ssh",
        "command": "python3 -c \"import json; open('ssh_out.json','w').write(json.dumps({'gpu_ok': True}))\"",
        "cpus": 2,
        "mem": 1024,
        "gpus": 1,
        "max_completion_s": 30,
        "collect": ["ssh_out.json"],
        "preregistration": "../research/registrations/exp-ssh.json",
    }
    ssh_spec_path.write_text(json.dumps(ssh_spec, indent=2) + "\n")
    ssh_reg_path = res_dir / "registrations" / "exp-ssh.json"
    ssh_reg_path.write_text(
        json.dumps(
            {
                "version": 1,
                "study": "ridge-repro",
                "kind": "experiment",
                "hypothesis": "SSH backend executes wrapped command and collects artifacts with SHA-256 manifest.",
                "decision_rule": "ssh_out.json collected and gpu_ok is true.",
                "spec_sha256": spec_digest(ssh_spec),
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
    real_run(["git", "-C", str(ws), "add", "-A"], check=True)
    real_run(
        ["git", "-C", str(ws), "-c", "user.name=Test", "-c", "user.email=t@example.org", "commit", "-q", "-m", "reg ssh"],
        check=True,
    )

    state_dir = ws / "runs" / "ridge-repro-ssh"
    assert bench_cli.main(["-c", str(ssh_toml), "-s", str(state_dir), "submit", str(ssh_spec_path), "--id", "exp-ssh-1"]) == 0
    assert bench_cli.main(["-c", str(ssh_toml), "-s", str(state_dir), "run"]) == 0

    out_dir = next((state_dir / "results" / "exp-ssh-1").iterdir())
    manifest = json.loads((out_dir / "manifest.json").read_text())
    assert manifest["backend"] == "ssh"
    assert manifest["compute"]["requested_gpus"] == 1.0
    assert json.loads((out_dir / "ssh_out.json").read_text()) == {"gpu_ok": True}
    assert "sha256" in manifest["files"]["ssh_out.json"]
