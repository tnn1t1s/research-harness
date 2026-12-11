"""HTTP transport for Medios: SUBSCRIBE stream and one-shot scheduler/operator calls."""

from __future__ import annotations

import base64
import json
import logging
import queue
import threading

import httpx

from .recordio import Decoder

log = logging.getLogger(__name__)

CONNECT_TIMEOUT_S = 10.0
CALL_TIMEOUT_S = 30.0


class CallError(RuntimeError):
    def __init__(self, call_type: str, status: int, body: str):
        super().__init__(f"{call_type} -> HTTP {status}: {body[:500]}")
        self.status = status


class CollectTooLargeError(RuntimeError):
    pass


class Stream:
    """A SUBSCRIBE connection. Events land on `events`; a ('closed', reason) tuple marks stream end."""

    def __init__(self, controller: str, subscribe: dict, max_record_bytes: int):
        self.events: queue.Queue = queue.Queue()
        self.stream_id: str | None = None
        self._ready = threading.Event()
        self._client = httpx.Client(timeout=httpx.Timeout(CONNECT_TIMEOUT_S, read=None))
        self._closed = False
        self._thread = threading.Thread(
            target=self._run, args=(controller, subscribe, max_record_bytes), daemon=True
        )
        self._thread.start()

    def wait_open(self, timeout: float) -> None:
        if not self._ready.wait(timeout):
            raise TimeoutError("SUBSCRIBE did not return headers")

    def _run(self, controller: str, subscribe: dict, max_record_bytes: int) -> None:
        reason = "eof"
        try:
            with self._client.stream(
                "POST",
                f"{controller}/api/v1/scheduler",
                json=subscribe,
                headers={"Accept": "application/json"},
            ) as r:
                if r.status_code != 200:
                    reason = f"HTTP {r.status_code}: {r.read()[:500]!r}"
                    return
                self.stream_id = r.headers.get("Medios-Stream-Id")
                if not self.stream_id:
                    reason = "SUBSCRIBE response has no Medios-Stream-Id header"
                    return
                self._ready.set()
                dec = Decoder(max_record_bytes)
                for chunk in r.iter_raw():
                    for rec in dec.feed(chunk):
                        self.events.put(json.loads(rec))
        except Exception as e:
            reason = f"{type(e).__name__}: {e}"
        finally:
            self._ready.set()
            if not self._closed:
                self.events.put(("closed", reason))

    def close(self) -> None:
        self._closed = True
        self._client.close()


class Client:
    def __init__(self, controller: str):
        self.controller = controller
        self._http = httpx.Client(timeout=httpx.Timeout(CALL_TIMEOUT_S, connect=CONNECT_TIMEOUT_S))

    def call(self, body: dict, stream_id: str) -> None:
        r = self._http.post(
            f"{self.controller}/api/v1/scheduler",
            json=body,
            headers={"Medios-Stream-Id": stream_id, "Accept": "application/json"},
        )
        if r.status_code not in (200, 202):
            raise CallError(body["type"], r.status_code, r.text)

    def operator(self, base: str, body: dict) -> dict:
        r = self._http.post(f"{base}/api/v1", json=body, headers={"Accept": "application/json"})
        if r.status_code != 200:
            raise CallError(body["type"], r.status_code, r.text)
        return r.json()

    def read_file(
        self,
        node_url: str,
        path: str,
        chunk: int = 65536,
        max_bytes: int | None = None,
    ) -> bytes:
        out = bytearray()
        while True:
            resp = self.operator(
                node_url,
                {"type": "READ_FILE", "read_file": {"path": path, "offset": len(out), "length": chunk}},
            )
            rf = resp["read_file"]
            total_size = int(rf["size"])
            if max_bytes is not None and total_size > max_bytes:
                raise CollectTooLargeError(
                    f"{path}: size {total_size} bytes exceeds max_collect_bytes ({max_bytes}); "
                    "write bulk checkpoints/predictions to a bind-mounted or object-storage artifact volume"
                )
            data = base64.b64decode(rf.get("data", ""))
            out += data
            if max_bytes is not None and len(out) > max_bytes:
                raise CollectTooLargeError(
                    f"{path}: read {len(out)} bytes exceeds max_collect_bytes ({max_bytes})"
                )
            if not data or len(out) >= total_size:
                return bytes(out)
