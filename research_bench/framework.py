"""Medios HTTP v1 scheduler state machine for research-bench (`backend = "medios"`)."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import queue
import time
import uuid as uuidlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import httpx

from . import __version__, config as configmod, harness_provenance
from .api import CallError, Client, CollectTooLargeError, Stream
from .preregistration import CalibrationError, validate_preregistration
from .resources import (
    ResourceRequest,
    available_scalar,
    build_request_resources,
    carve_with_remaining,
    format_request,
    normalize_metadata,
    requested_gpus,
)
from .store import TERMINAL, Store, now_ns
from .wrapper import OPTIONAL_WRAPPER_FILES, WRAPPER_FILES, wrap

log = logging.getLogger(__name__)

TICK_S = 0.5
SUBSCRIBE_OPEN_TIMEOUT_S = 15.0
NEVER_STARTED_REASONS = frozenset({"REASON_INVALID_OFFERS", "REASON_OFFER_RESCINDED"})


class FatalError(RuntimeError):
    """Unrecoverable controller error; do not resubscribe."""


@dataclass
class _Request:
    exp_id: str
    first_sent_ns: int | None
    next_send: float
    backoff: float
    deadline: float


def _attr(offer: dict, name: str) -> str | None:
    for a in offer.get("attributes", []):
        if a["name"] == name:
            return a.get("text", {}).get("value")
    return None


def _parse_attr_constraint(constraint: str) -> tuple[str, str]:
    if ":" in constraint:
        k, v = constraint.split(":", 1)
        return k.strip(), v.strip()
    if "=" in constraint:
        k, v = constraint.split("=", 1)
        return k.strip(), v.strip()
    return "host", constraint


def check_offer(
    offer: dict,
    framework_id: str,
    host_attribute: str | None,
    want: list[ResourceRequest],
) -> str | None:
    if offer["framework_id"]["value"] != framework_id:
        return f"framework {offer['framework_id']['value']}"
    if host_attribute is not None:
        attr_key, attr_val = _parse_attr_constraint(host_attribute)
        actual = _attr(offer, attr_key)
        if actual != attr_val:
            return f"{attr_key} attribute {actual!r} (want {attr_val!r})"
    offer_resources = offer.get("resources", [])
    for req in want:
        have = available_scalar(offer_resources, req.name, req.metadata)
        if have + 1e-9 < req.amount:
            return f"{format_request(req)} (have {have:g})"
    return None


def node_url(offer: dict) -> str | None:
    u = offer.get("url")
    if not u:
        return None
    addr = u["address"]
    host = addr.get("ip") or addr.get("hostname")
    return f"{u.get('scheme', 'http')}://{host}:{addr['port']}"


def build_want(cfg: configmod.Config, spec: dict) -> list[ResourceRequest]:
    reqs = [
        ResourceRequest("cpus", float(spec["cpus"])),
        ResourceRequest("mem", float(spec["mem"])),
    ]
    if spec.get("disk"):
        reqs.append(ResourceRequest("disk", float(spec["disk"])))
    if spec.get("gpus"):
        gpu_meta = normalize_metadata(spec.get("gpu_metadata"))
        reqs.append(ResourceRequest("gpus", float(spec["gpus"]), gpu_meta))
    if cfg.slot_resource:
        reqs.append(ResourceRequest(cfg.slot_resource, float(cfg.slot_amount)))
    for rname, rval in (spec.get("resources") or {}).items():
        if float(rval) > 0:
            reqs.append(ResourceRequest(str(rname), float(rval)))
    return reqs


def build_container(cfg: configmod.Config, spec: dict) -> dict | None:
    spec_container = spec.get("container")
    volumes = [*cfg.default_volumes, *spec.get("volumes", [])]
    if not spec_container and not volumes:
        return None
    container = json.loads(json.dumps(spec_container)) if spec_container else {"type": "MEDIOS"}
    if volumes:
        existing = container.get("volumes", [])
        container["volumes"] = [*existing, *volumes]
    return container


def timeline(a, out: Path) -> dict:
    def read_int(p: Path) -> int | None:
        try:
            return int(p.read_text().strip())
        except (OSError, ValueError):
            return None

    t0, t1 = read_int(out / "resb/t_start_ns"), read_int(out / "resb/t_end_ns")
    diff = lambda x, y: (y - x) if (x and y) else None
    return {
        "framework_clock": {
            "queue_delay": diff(a["requested_ns"], a["offered_ns"]),
            "offer_to_launch_sent": diff(a["offered_ns"], a["launch_sent_ns"]),
            "launch_sent_to_running": diff(a["launch_sent_ns"], a["running_ns"]),
            "launch_sent_to_terminal": diff(a["launch_sent_ns"], a["terminal_ns"]),
        },
        "node_clock": {"command_start": t0, "command_end": t1, "command_duration": diff(t0, t1)},
    }


def parse_gpu_telemetry_summary(out: Path) -> dict:
    """Summarize peak nvidia-smi VRAM (MiB) and power (W) from resb/gpu_samples.csv if present."""
    csv_path = out / "resb/gpu_samples.csv"
    if not csv_path.is_file():
        return {"samples": 0, "peak_vram_used_mib": None, "peak_gpu_util_pct": None, "peak_power_w": None}
    peak_mem: float | None = None
    peak_util: float | None = None
    peak_pwr: float | None = None
    n = 0
    for line in csv_path.read_text(errors="replace").splitlines()[1:]:
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 5:
            continue
        n += 1
        try:
            mem = float(parts[2])
            peak_mem = mem if peak_mem is None else max(peak_mem, mem)
        except ValueError:
            pass
        try:
            util = float(parts[3])
            peak_util = util if peak_util is None else max(peak_util, util)
        except ValueError:
            pass
        try:
            pwr = float(parts[4])
            peak_pwr = pwr if peak_pwr is None else max(peak_pwr, pwr)
        except ValueError:
            pass
    return {
        "samples": n,
        "peak_vram_used_mib": peak_mem,
        "peak_gpu_util_pct": peak_util,
        "peak_power_w": peak_pwr,
    }


class Framework:
    def __init__(
        self,
        cfg: configmod.Config,
        store: Store,
        client: Client,
        stream_factory: Callable[[dict], Stream] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        assert cfg.controller is not None
        self.cfg = cfg
        self.store = store
        self.client = client
        self.stream_factory = stream_factory or (
            lambda body: Stream(str(cfg.controller), body, cfg.max_record_bytes)
        )
        self.clock = clock
        self.stream: Stream | None = None
        self.stream_id: str | None = None
        self.framework_id: str | None = store.get_meta("framework_id")
        self.node_id: str | None = store.get_meta("node_id") or cfg.node_id
        self.heartbeat_s: float | None = None
        self.last_event = clock()
        self.rescinded: set[str] = set()
        self.req: _Request | None = None
        self.suppressed = False
        self.kill_sent: dict[str, float] = {}

    def _call(self, body: dict) -> None:
        if self.framework_id and "framework_id" not in body:
            body = {"framework_id": {"value": self.framework_id}, **body}
        assert self.stream_id is not None
        self.client.call(body, self.stream_id)

    def subscribe_body(self) -> dict:
        info = {
            "name": self.cfg.framework_name,
            "user": self.cfg.user,
            "principal": self.cfg.principal,
            "role": self.cfg.role,
            "failover_timeout": self.cfg.failover_timeout_s,
            "capabilities": [
                {"type": "GPU_RESOURCES"},
                {"type": "PARTITION_AWARE"},
            ],
        }
        if self.framework_id:
            info["id"] = {"value": self.framework_id}
        body = {"type": "SUBSCRIBE", "subscribe": {"framework_info": info}}
        if self.framework_id:
            body["framework_id"] = {"value": self.framework_id}
        return body

    def idle(self) -> bool:
        return not (self.store.open_experiments() or self.store.live_attempts() or self.store.uncollected())

    def run(self, until_idle: bool = True, should_stop: Callable[[], bool] = lambda: False) -> None:
        backoff = self.cfg.resubscribe_backoff_initial_s
        while True:
            if (until_idle and self.idle()) or should_stop():
                self._close()
                return
            try:
                self._open()
                backoff = self.cfg.resubscribe_backoff_initial_s
                self._pump(until_idle, should_stop)
            except FatalError:
                self._close()
                raise
            except (OSError, TimeoutError, CallError, httpx.HTTPError) as e:
                log.warning("subscription lost: %s; resubscribing in %.0f s", e, backoff)
            self._close()
            if (until_idle and self.idle()) or should_stop():
                return
            time.sleep(backoff)
            backoff = min(backoff * 2, self.cfg.resubscribe_backoff_max_s)

    def _open(self) -> None:
        self.stream = self.stream_factory(self.subscribe_body())
        self.stream.wait_open(SUBSCRIBE_OPEN_TIMEOUT_S)
        if not self.stream.stream_id:
            ev = self.stream.events.get_nowait() if not self.stream.events.empty() else ("closed", "no stream id")
            raise OSError(f"SUBSCRIBE failed: {ev[1] if isinstance(ev, tuple) else ev}")
        self.stream_id = self.stream.stream_id
        self.last_event = self.clock()
        self.heartbeat_s = None
        self.req = None
        self.suppressed = False

    def _close(self) -> None:
        if self.stream:
            self.stream.close()
        self.stream = None
        self.stream_id = None

    def _pump(self, until_idle: bool, should_stop: Callable[[], bool]) -> None:
        assert self.stream is not None
        while True:
            try:
                ev = self.stream.events.get(timeout=TICK_S)
            except queue.Empty:
                ev = None
            if isinstance(ev, tuple):
                raise OSError(f"stream closed: {ev[1]}")
            if ev is not None:
                self.last_event = self.clock()
                self.handle(ev)
            if self.heartbeat_s and self.clock() - self.last_event > self.heartbeat_s * self.cfg.heartbeat_misses:
                raise OSError(
                    f"no event for {self.clock() - self.last_event:.0f} s "
                    f"({self.cfg.heartbeat_misses} heartbeats of {self.heartbeat_s} s)"
                )
            if self.framework_id and self.stream_id and self.heartbeat_s is not None:
                self.tick()
                if (until_idle and self.idle()) or should_stop():
                    return

    def handle(self, ev: dict) -> None:
        t = ev.get("type")
        if t == "SUBSCRIBED":
            self.on_subscribed(ev["subscribed"])
        elif t == "OFFERS":
            self.on_offers(ev["offers"].get("offers", []))
        elif t == "RESCIND":
            oid = ev["rescind"]["offer_id"]["value"]
            self.rescinded.add(oid)
            log.info("offer %s rescinded", oid)
        elif t == "UPDATE":
            self.on_update(ev["update"]["status"])
        elif t == "HEARTBEAT":
            pass
        elif t == "FAILURE":
            log.warning("FAILURE event: %s", json.dumps(ev.get("failure")))
        elif t == "ERROR":
            raise FatalError(f"controller ERROR event: {ev.get('error', {}).get('message')}")
        else:
            log.info("ignoring event %s", t)

    def on_subscribed(self, sub: dict) -> None:
        fid = sub["framework_id"]["value"]
        if self.framework_id and fid != self.framework_id:
            for a in self.store.live_attempts():
                self.store.update_attempt(
                    a["task_id"],
                    state="TASK_UNKNOWN",
                    message=f"framework {self.framework_id} replaced by {fid}",
                )
                self.store.set_experiment(
                    a["experiment_id"],
                    "uncertain",
                    "framework ID changed while attempt was live; verify on the node before retrying",
                )
        self.framework_id = fid
        self.store.set_meta("framework_id", fid)
        self.heartbeat_s = float(sub.get("heartbeat_interval_seconds", 15))
        log.info("subscribed as %s (stream %s, heartbeat %.0f s)", fid, self.stream_id, self.heartbeat_s)
        live = self.store.live_attempts()
        if live:
            self._call(
                {
                    "type": "RECONCILE",
                    "reconcile": {
                        "tasks": [
                            {"task_id": {"value": a["task_id"]}, "node_id": {"value": a["node_id"]}}
                            for a in live
                        ]
                    },
                }
            )
            log.info("reconciling %d attempt(s)", len(live))

    def on_offers(self, offers: list[dict]) -> None:
        assert self.framework_id is not None
        decline = []
        for offer in offers:
            oid = offer["id"]["value"]
            slots = self.cfg.max_concurrent - len(self.store.live_attempts())
            if slots <= 0 or oid in self.rescinded:
                decline.append(oid)
                continue
            candidates = self.store.queued_experiments(limit=slots)
            if not candidates:
                decline.append(oid)
                continue
            remaining_offer = dict(offer, resources=list(offer.get("resources", [])))
            packed: list[tuple] = []
            last_why = ""
            for exp in candidates:
                spec = json.loads(exp["spec"])
                want = build_want(self.cfg, spec)
                why = check_offer(remaining_offer, self.framework_id, self.cfg.host_attribute, want)
                if why:
                    last_why = why
                    continue
                try:
                    validate_preregistration(spec)
                except CalibrationError as e:
                    self.store.set_experiment(exp["id"], "failed", f"calibration gate: {e}")
                    continue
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
                    continue
                carved, leftover = carve_with_remaining(remaining_offer["resources"], want)
                remaining_offer["resources"] = leftover
                packed.append((exp, spec, carved, secret_keys, secret_values))
            if not packed:
                if last_why:
                    log.info("declining offer %s from %s: %s", oid, offer.get("hostname"), last_why)
                decline.append(oid)
                continue
            if self.cfg.host_attribute and offer["node_id"]["value"] != self.node_id:
                log.warning("target host moved to node %s (was %s)", offer["node_id"]["value"], self.node_id)
                self.node_id = offer["node_id"]["value"]
                self.store.set_meta("node_id", self.node_id)
            self.launch_batch(offer, packed)
        if decline:
            self._call(
                {
                    "type": "DECLINE",
                    "decline": {
                        "offer_ids": [{"value": o} for o in decline],
                        "filters": {"refuse_seconds": self.cfg.decline_refuse_s},
                    },
                }
            )

    def launch_batch(self, offer: dict, packed: list[tuple]) -> None:
        t = now_ns()
        wire_tasks: list[dict] = []
        launched_ids: list[str] = []
        for exp, spec, resources, secret_keys, secret_values in packed:
            n = len(self.store.attempts_for(exp["id"])) + 1
            task_id = f"resb-{exp['id']}-a{n}-{uuidlib.uuid4().hex[:8]}"
            base_env = {**self.cfg.default_cache_env, **{k: str(v) for k, v in spec.get("env", {}).items()}}
            wire_env = {**base_env, **secret_values}
            stored_env = {**base_env, **{k: "<redacted>" for k in secret_keys}}

            def _make_task(env_map: dict[str, str]) -> dict:
                command: dict = {"shell": True, "value": wrap(spec["command"], spec.get("uri_sha256"))}
                if spec.get("uris"):
                    command["uris"] = spec["uris"]
                if env_map:
                    command["environment"] = {
                        "variables": [{"name": k, "value": v} for k, v in sorted(env_map.items())]
                    }
                container = build_container(self.cfg, spec)
                return {
                    "name": task_id,
                    "task_id": {"value": task_id},
                    "node_id": offer["node_id"],
                    "principal": self.cfg.principal,
                    "resources": resources,
                    "command": command,
                    "max_completion_time": {"nanoseconds": int(spec["max_completion_s"] * 1e9)},
                    **({"container": container} if container else {}),
                    "labels": {
                        "labels": [
                            {"key": "research-bench.experiment", "value": exp["id"]},
                            {"key": "research-bench.attempt", "value": str(n)},
                            {"key": "research-bench.version", "value": __version__},
                        ]
                    },
                }

            wire_task = _make_task(wire_env)
            stored_task = _make_task(stored_env)
            self.store.add_attempt(
                task_id=task_id,
                experiment_id=exp["id"],
                attempt=n,
                node_id=offer["node_id"]["value"],
                node_url=node_url(offer),
                offer_id=offer["id"]["value"],
                state="LAUNCH_SENT",
                resources=json.dumps(resources),
                task_info=json.dumps(stored_task),
                requested_ns=self.req.first_sent_ns if self.req and self.req.first_sent_ns else t,
                offered_ns=t,
                launch_sent_ns=t,
            )
            self.store.set_experiment(exp["id"], "active")
            wire_tasks.append(wire_task)
            launched_ids.append(task_id)

        self.req = None
        log.info(
            "launching %d task(s) %s on offer %s (%s)",
            len(launched_ids),
            ",".join(launched_ids),
            offer["id"]["value"],
            offer.get("hostname"),
        )
        try:
            self._call(
                {
                    "type": "ACCEPT",
                    "accept": {
                        "offer_ids": [offer["id"]],
                        "operations": [{"type": "LAUNCH", "launch": {"task_infos": wire_tasks}}],
                        "filters": {"refuse_seconds": self.cfg.decline_refuse_s},
                    },
                }
            )
        except CallError as e:
            if 400 <= e.status < 500:
                for task_id in launched_ids:
                    self.store.update_attempt(
                        task_id,
                        state="TASK_DROPPED",
                        reason="ACCEPT_REJECTED",
                        message=str(e),
                        terminal_ns=now_ns(),
                        collected_ns=now_ns(),
                    )
                    self._after_terminal(task_id)
            else:
                raise

    def on_update(self, status: dict) -> None:
        uid = status.get("uuid")
        fresh = self.store.record_update(uid, status)
        if fresh:
            self.apply_status(status)
        else:
            log.info("duplicate update %s for %s (%s): acknowledging only", uid, status["task_id"]["value"], status["state"])
        if uid:
            self._call(
                {
                    "type": "ACKNOWLEDGE",
                    "acknowledge": {
                        "node_id": status["node_id"],
                        "task_id": status["task_id"],
                        "uuid": uid,
                    },
                }
            )

    def apply_status(self, status: dict) -> None:
        task_id = status["task_id"]["value"]
        a = self.store.attempt(task_id)
        if a is None or a["state"] in TERMINAL:
            return
        state = status["state"]
        t = now_ns()
        f = {"state": state, "reason": status.get("reason"), "message": status.get("message")}
        cid = status.get("container_status", {}).get("container_id", {}).get("value")
        if cid and not a["container_id"]:
            f["container_id"] = cid
        eid = status.get("executor_id", {}).get("value")
        if eid and not a["executor_id"]:
            f["executor_id"] = eid
        if state == "TASK_STARTING" and not a["starting_ns"]:
            f["starting_ns"] = t
        if state == "TASK_RUNNING" and not a["running_ns"]:
            f["running_ns"] = t
        if state in TERMINAL:
            f["terminal_ns"] = t
        self.store.update_attempt(task_id, **f)
        log.info("%s -> %s %s", task_id, state, status.get("reason", ""))
        if state in TERMINAL:
            self.kill_sent.pop(task_id, None)
            self._after_terminal(task_id)

    def _after_terminal(self, task_id: str) -> None:
        a = self.store.attempt(task_id)
        assert a is not None
        exp = self.store.experiment(a["experiment_id"])
        assert exp is not None
        never_started = a["reason"] in NEVER_STARTED_REASONS or a["reason"] == "ACCEPT_REJECTED"
        if exp["state"] == "cancel_requested":
            self.store.set_experiment(exp["id"], "cancelled", f"{a['state']} after cancel")
        elif a["state"] == "TASK_FINISHED":
            self.store.set_experiment(exp["id"], "done")
        elif never_started and a["attempt"] <= self.cfg.auto_retry_limit:
            self.store.set_experiment(exp["id"], "queued", f"attempt {a['attempt']} never started ({a['reason']}); requeued")
        elif a["state"] == "TASK_UNKNOWN" or (a["state"] == "TASK_LOST" and a["reason"] == "REASON_RECONCILIATION"):
            self.store.set_experiment(
                exp["id"],
                "uncertain",
                f"{a['state']} on reconciliation; check the node before retry",
            )
        else:
            self.store.set_experiment(exp["id"], "failed", f"{a['state']} {a['reason'] or ''} {a['message'] or ''}".strip())
        self.collect(task_id)

    def tick(self) -> None:
        self._kills()
        for a in self.store.uncollected():
            self.collect(a["task_id"])
        if len(self.store.live_attempts()) >= self.cfg.max_concurrent:
            return
        exp = self._wanted_experiment()
        if exp is None:
            self.req = None
            if not self.suppressed:
                self._call({"type": "SUPPRESS", "suppress": {}})
                self.suppressed = True
            return
        now = self.clock()
        if self.req is None or self.req.exp_id != exp["id"]:
            if self.cfg.host_attribute:
                self._refresh_node_id()
            self._call({"type": "REVIVE", "revive": {}})
            self.suppressed = False
            self.req = _Request(exp["id"], None, now, self.cfg.request_retry_initial_s, now + self.cfg.request_deadline_s)
        if now > self.req.deadline:
            self.store.set_experiment(
                exp["id"],
                "admission_timeout",
                f"no usable offer within {self.cfg.request_deadline_s:.0f} s",
            )
            log.warning("experiment %s: admission timeout", exp["id"])
            self.req = None
            return
        if now >= self.req.next_send:
            spec = json.loads(exp["spec"])
            req_entry: dict = {"resources": build_request_resources(build_want(self.cfg, spec))}
            if self.cfg.host_attribute and self.node_id:
                req_entry["node_id"] = {"value": self.node_id}
            self._call({"type": "REQUEST", "request": {"requests": [req_entry]}})
            if self.req.first_sent_ns is None:
                self.req.first_sent_ns = now_ns()
            self.req.next_send = now + self.req.backoff
            self.req.backoff = min(self.req.backoff * 2, self.cfg.request_retry_max_s)

    def _kills(self) -> None:
        for exp in self.store.open_experiments():
            if exp["state"] != "cancel_requested":
                continue
            for a in self.store.attempts_for(exp["id"]):
                if a["state"] in TERMINAL:
                    continue
                last = self.kill_sent.get(a["task_id"])
                if last is None or self.clock() - last > self.cfg.kill_wait_s:
                    self._call(
                        {
                            "type": "KILL",
                            "kill": {
                                "task_id": {"value": a["task_id"]},
                                "node_id": {"value": a["node_id"]},
                            },
                        }
                    )
                    self.kill_sent[a["task_id"]] = self.clock()
                    if not a["kill_sent_ns"]:
                        self.store.update_attempt(a["task_id"], kill_sent_ns=now_ns())

    def _refresh_node_id(self) -> None:
        assert self.cfg.host_attribute is not None and self.cfg.controller is not None
        attr_key, attr_val = _parse_attr_constraint(self.cfg.host_attribute)
        state = self.client.operator(self.cfg.controller, {"type": "GET_NODES"})
        matches = [
            n["node_info"]["id"]["value"]
            for n in state["get_nodes"].get("nodes", [])
            if n.get("active")
            and any(
                a["name"] == attr_key and a.get("text", {}).get("value") == attr_val
                for a in n["node_info"].get("attributes", [])
            )
        ]
        if len(matches) != 1:
            raise FatalError(f"expected exactly one active node with {attr_key}={attr_val}, found {matches}")
        if matches[0] != self.node_id:
            log.warning("target node ID refreshed: %s -> %s", self.node_id, matches[0])
            self.node_id = matches[0]
            self.store.set_meta("node_id", self.node_id)

    def _wanted_experiment(self):
        return self.store.next_queued()

    def sandbox(self, a) -> str | None:
        if not (a["container_id"] and self.framework_id):
            return None
        executor = a["executor_id"] or json.loads(a["task_info"])["name"]
        return (
            f"{self.cfg.node_work_dir}/nodes/{a['node_id']}/frameworks/{self.framework_id}"
            f"/executors/{executor}/runs/{a['container_id']}"
        )

    def collect(self, task_id: str) -> None:
        a = self.store.attempt(task_id)
        if a is None or a["collected_ns"]:
            return
        exp = self.store.experiment(a["experiment_id"])
        assert exp is not None
        spec = json.loads(exp["spec"])
        out = self.store.dir / "results" / exp["id"] / task_id
        out.mkdir(parents=True, exist_ok=True)
        box = self.sandbox(a)
        files: dict[str, dict] = {}
        if box and a["node_url"]:
            for name in ("stdout", "stderr", *WRAPPER_FILES, *spec.get("collect", [])):
                try:
                    data = self.client.read_file(
                        a["node_url"], f"{box}/{name}", max_bytes=self.cfg.max_collect_bytes
                    )
                except (CallError, CollectTooLargeError, OSError, httpx.HTTPError) as e:
                    files[name] = {"error": str(e)}
                    continue
                dest = out / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)
                files[name] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            for opt_name in OPTIONAL_WRAPPER_FILES:
                try:
                    data = self.client.read_file(
                        a["node_url"], f"{box}/{opt_name}", max_bytes=self.cfg.max_collect_bytes
                    )
                    dest = out / opt_name
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(data)
                    files[opt_name] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                except (CallError, CollectTooLargeError, OSError, httpx.HTTPError):
                    pass

        tl = timeline(a, out)
        gpus = requested_gpus(build_want(self.cfg, spec))
        cmd_dur_ns = tl["node_clock"]["command_duration"]
        gpu_hours = (cmd_dur_ns / 1e9 / 3600.0) * gpus if (cmd_dur_ns is not None and gpus > 0) else 0.0
        manifest = {
            "research_harness": harness_provenance(),
            "backend": "medios",
            "experiment": {k: exp[k] for k in exp.keys() if k != "spec"} | {"spec": spec},
            "attempt": {k: a[k] for k in a.keys() if k not in ("task_info", "resources")}
            | {"task_info": json.loads(a["task_info"]), "resources": json.loads(a["resources"])},
            "framework_id": self.framework_id,
            "sandbox": box,
            "files": files,
            "updates": [dict(u) | {"status": json.loads(u["status"])} for u in self.store.updates_for(task_id)],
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
