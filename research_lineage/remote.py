"""Stdlib HTTPS client and durable publication outbox for hosted research-graph.

Implements full bidirectional read (`get`, cursor-paginated `records` via `list`)
and atomic write (`publish`, `immutable`, `Publisher` outbox) matching the hosted
research-graph protocol.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Iterator
from urllib.parse import urlsplit


def encode(value) -> str:
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))


def digest(value) -> str:
    return hashlib.sha256(encode(value).encode("utf-8")).hexdigest()


class GraphError(RuntimeError):
    def __init__(self, status: int, error: str):
        self.status, self.error = status, error
        super().__init__(f"research-graph HTTP {status}: {error}")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # Never forward a workspace credential to another endpoint.


class Client:
    def __init__(self, endpoint: str, token: str, *, timeout: int = 30, allow_http_local: bool = False):
        url = urlsplit(endpoint)
        is_local_http = allow_http_local and url.scheme == "http" and url.hostname in ("127.0.0.1", "localhost")
        if (url.scheme != "https" and not is_local_http) or not url.hostname or url.username or url.password or url.query or url.fragment:
            raise ValueError("research-graph requires a plain HTTPS endpoint")
        if not isinstance(token, str) or not token.strip() or any(c.isspace() for c in token):
            raise ValueError("a scoped research-graph token is required")
        self.endpoint, self._token, self.timeout = endpoint, token, timeout
        self.credential_id = hashlib.sha256(token.encode("utf-8")).hexdigest()
        self._opener = urllib.request.build_opener(NoRedirect())

    def request(self, operation: str, **args):
        payload = encode(dict(operation=operation, **args)).encode("utf-8")
        if len(payload) > 16 * 1024 * 1024:
            raise ValueError("research-graph request exceeds 16 MiB transport limit")
        req = urllib.request.Request(
            self.endpoint,
            data=payload,
            headers={"Authorization": "Bearer " + self._token, "Content-Type": "application/json"},
        )
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as exc:
            try:
                error = json.load(exc).get("error", "request_failed")
            except (ValueError, AttributeError):
                error = "request_failed"
            raise GraphError(exc.code, error) from None
        except (urllib.error.URLError, TimeoutError):
            raise GraphError(503, "transport_unavailable") from None

    def get(self, key: str, revision: int | None = None) -> dict | None:
        args: dict = {"key": key}
        if revision is not None:
            args["revision"] = revision
        return self.request("get", **args)["record"]

    def records(self, prefix: str = "", limit: int = 100) -> Iterator[dict]:
        """Iterate over shared workspace records matching `prefix` via cursor-paginated `list`."""
        after = None
        while True:
            args: dict = dict(prefix=prefix, limit=limit)
            if after is not None:
                args["after"] = after
            page = self.request("list", **args)
            yield from page["records"]
            after = page.get("next_after")
            if after is None:
                return

    def publish(self, documents: list[dict], idempotency_key: str) -> dict:
        return self.request("publish", documents=documents, idempotency_key=idempotency_key)

    def immutable(self, key: str, value) -> dict:
        """Create once; an existing equal record is reuse, never an overwrite."""
        existing = self.get(key)
        if existing is None:
            try:
                self.publish([dict(key=key, expected_revision=0, value=value)], digest([key, value]))
            except GraphError as exc:
                if exc.status != 409:
                    raise
            existing = self.get(key)
        if existing is None or existing["revision"] != 1 or existing["value"] != value:
            raise GraphError(409, "immutable_record_changed")
        return existing


def atomic(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".graph-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as out:
            out.write(encode(value))
            out.flush()
            os.fsync(out.fileno())
        os.replace(name, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(name):
            os.unlink(name)


class Publisher:
    """One-writer durable outbox bound to endpoint and credential fingerprint."""

    def __init__(self, client: Client, path: Path | str):
        self.client, self.path = client, Path(path)
        self.state = (
            json.loads(self.path.read_text())
            if self.path.exists()
            else {"endpoint": client.endpoint, "credential_id": client.credential_id, "records": {}, "pending": None}
        )
        if self.state["endpoint"] != client.endpoint or self.state.get("credential_id") != client.credential_id:
            raise ValueError("outbox belongs to a different graph endpoint or credential")

    def recover(self):
        pending = self.state["pending"]
        if pending is None:
            return None
        reply = self.client.publish(pending["documents"], pending["idempotency_key"])
        revisions = {r["key"]: r["revision"] for r in reply["records"]}
        for doc in pending["documents"]:
            key = doc["key"]
            if revisions.get(key) != doc["expected_revision"] + 1:
                raise GraphError(502, "invalid_publication_receipt")
            self.state["records"][key] = {"revision": revisions[key], "sha256": digest(doc["value"])}
        self.state["pending"] = None
        self.state["receipt"] = reply["receipt"]
        atomic(self.path, self.state)
        return reply

    def publish(self, values: dict):
        self.recover()
        documents = []
        for key, value in sorted(values.items()):
            old = self.state["records"].get(key)
            if old and old["sha256"] == digest(value):
                remote = self.client.get(key)
                if remote is None or remote["revision"] != old["revision"] or digest(remote["value"]) != old["sha256"]:
                    raise GraphError(409, "remote_record_changed")
                continue
            documents.append(dict(key=key, expected_revision=old["revision"] if old else 0, value=value))
        if documents:
            self.state["pending"] = {"idempotency_key": str(uuid.uuid4()), "documents": documents}
            atomic(self.path, self.state)
            return self.recover()
        return None


def study_documents(exported: dict, repo_slug: str = "study-repo") -> dict[str, dict]:
    sid = exported["study"]["id"]
    prefix = f"{repo_slug}/studies/{sid}"
    docs: dict[str, dict] = {
        f"{prefix}/manifest": {
            "type": "study_projection",
            "format": exported["format"],
            "version": exported["version"],
            "study": exported["study"],
            "edges": exported["edges"],
        }
    }
    for node in exported["nodes"]:
        nid = node["id"].split("/", 1)[-1]
        docs[f"{prefix}/nodes/{nid}"] = node
    if exported["measurements"]:
        docs[f"{prefix}/measurements"] = {"type": "measurements", "rows": exported["measurements"]}
    return docs
