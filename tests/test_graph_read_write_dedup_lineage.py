"""Tests for reading/writing research graphs: anti-duplication search, lineage, close-out audit, and hosted sync/pull."""

from __future__ import annotations

import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from examples_loader import ARTIFACT_CACHE, load_walkthrough_module
from research_lineage import cli as graph_cli
from research_lineage.query import audit_closeout, search_graph, summarize_study, trace_lineage
from research_lineage.remote import GraphError


class _InMemoryGraphServer:
    """Minimal implementation of the hosted research-graph HTTP protocol (publish, get, list)."""

    def __init__(self) -> None:
        self.records: dict[str, dict] = {}
        self.receipts: dict[str, dict] = {}
        self.lock = threading.Lock()

        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_POST(self) -> None:  # noqa: N802
                auth = self.headers.get("Authorization", "")
                if not auth.startswith("Bearer ") or len(auth.split(" ", 1)[1]) < 8:
                    self._reply(401, {"error": "unauthorized"})
                    return
                length = int(self.headers.get("Content-Length", "0"))
                cmd = json.loads(self.rfile.read(length).decode("utf-8"))
                op = cmd.get("operation")
                with outer.lock:
                    if op == "get":
                        rec = outer.records.get(cmd["key"])
                        self._reply(200, {"record": rec})
                        return
                    if op == "list":
                        prefix = cmd.get("prefix", "")
                        after = cmd.get("after")
                        limit = int(cmd.get("limit", 100))
                        keys = sorted(k for k in outer.records if k.startswith(prefix) and (after is None or k > after))
                        page_keys = keys[:limit]
                        next_after = page_keys[-1] if len(keys) > limit else None
                        self._reply(200, {"records": [outer.records[k] for k in page_keys], "next_after": next_after})
                        return
                    if op == "publish":
                        idem = cmd["idempotency_key"]
                        if idem in outer.receipts:
                            self._reply(200, outer.receipts[idem])
                            return
                        docs = cmd["documents"]
                        for d in docs:
                            cur = outer.records.get(d["key"])
                            cur_rev = cur["revision"] if cur else 0
                            if cur_rev != d["expected_revision"]:
                                self._reply(409, {"error": "revision_conflict", "key": d["key"]})
                                return
                        written = []
                        for d in docs:
                            new_rev = d["expected_revision"] + 1
                            rec = {
                                "key": d["key"],
                                "revision": new_rev,
                                "author": "peer-agent",
                                "value": d["value"],
                            }
                            outer.records[d["key"]] = rec
                            written.append({"key": d["key"], "revision": new_rev})
                        resp = {"receipt": f"rcpt-{idem}", "records": written}
                        outer.receipts[idem] = resp
                        self._reply(200, resp)
                        return
                    self._reply(400, {"error": "invalid_operation"})

            def _reply(self, code: int, body: dict) -> None:
                raw = json.dumps(body).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}/research-graph"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def test_deduplication_search_lineage_and_audit_gaps(tmp_path: Path) -> None:
    mod = load_walkthrough_module()
    ws = tmp_path / "lineage-ws"
    mod.run_walkthrough(ws, artifact_cache=ARTIFACT_CACHE)
    res_dir = ws / "studies" / "01-ridge-repro" / "research"

    # 1. Trace upstream and downstream lineage from E-table73-repro
    lin = trace_lineage(res_dir, "E-table73-repro")
    assert lin["focus"]["id"] == "E-table73-repro"
    assert [a["node"]["id"] for a in lin["upstream_ancestors"]] == ["Q-table73-reproduces"]
    # The report artifact describes both the experiment and the finding, so it appears downstream of each.
    assert {d["node"]["id"] for d in lin["downstream_descendants"]} == {"F-table73-repro", "A-ridge-repro-report"}

    # Trace downstream from Q-table73-reproduces through E- to F- (and the report)
    q_lin = trace_lineage(res_dir, "Q-table73-reproduces")
    desc_ids = [d["node"]["id"] for d in q_lin["downstream_descendants"]]
    assert desc_ids[0] == "E-table73-repro"
    assert set(desc_ids) == {"E-table73-repro", "F-table73-repro", "A-ridge-repro-report"}

    # 2. Add a dead-end branch and an open in-flight branch, verify status & search warn against duplicate work
    dead_e = res_dir / "nodes" / "E-negative-lambda-divergence.md"
    dead_e.write_text(
        "---\n"
        "id: E-negative-lambda-divergence\n"
        "type: experiment\n"
        "title: Test negative regularization penalty lambda=-0.5 under collinearity\n"
        "date: 2026-12-11\n"
        "status: dead-end\n"
        "builds_on: [F-table73-repro]\n"
        "# closeout: no new finding - negative penalty destabilizes near-singular Gram matrix\n"
        "# closeout: no new question - branch closed\n"
        "question: Does negative lambda reduce bias without exploding variance?\n"
        "runs: [not recorded]\n"
        "result: Dead-end — Gram matrix near-cancellation inflates parameter variance 40x.\n"
        "---\n\nClosed branch.\n"
    )
    open_e = res_dir / "nodes" / "E-adaptive-gcv-lambda.md"
    open_e.write_text(
        "---\n"
        "id: E-adaptive-gcv-lambda\n"
        "type: experiment\n"
        "title: Generalized cross-validation (GCV) selection of lambda on the diabetes data\n"
        "date: 2026-12-11\n"
        "status: open\n"
        "builds_on: [F-table73-repro]\n"
        "question: Does GCV match fixed lambda=2.0 within 10% MSE?\n"
        "prediction: GCV MSE ratio <= 0.08\n"
        "runs: [exp-gcv-1]\n"
        "result: not yet run\n"
        "---\n\nIn flight.\n"
    )

    st = summarize_study(res_dir)
    assert [x["id"] for x in st["in_flight_experiments"]] == ["E-adaptive-gcv-lambda"]
    assert [x["id"] for x in st["closed_or_refuted_branches"]] == ["E-negative-lambda-divergence"]

    hit_dead = search_graph(res_dir, "negative penalty")
    assert len(hit_dead["local_and_linked_matches"]) == 1
    assert "DO NOT DUPLICATE BLINDLY" in (hit_dead["local_and_linked_matches"][0]["warning"] or "")

    hit_open = search_graph(res_dir, "GCV lambda")
    assert len(hit_open["local_and_linked_matches"]) == 1
    assert "IN FLIGHT" in (hit_open["local_and_linked_matches"][0]["warning"] or "")

    # Audit passes cleanly when waivers and anchors are present
    _, probs = audit_closeout(res_dir, all_nodes=True)
    assert probs == []

    # 3. Verify audit catches an unanchored, unlinked graded experiment
    sloppy_e = res_dir / "nodes" / "E-unanchored-sloppy.md"
    sloppy_e.write_text(
        "---\n"
        "id: E-unanchored-sloppy\n"
        "type: experiment\n"
        "title: Unlinked graded experiment missing anchor, finding, and question\n"
        "date: 2026-12-11\n"
        "status: refuted\n"
        "question: Sloppy test?\n"
        "runs: [not recorded]\n"
        "result: Refuted.\n"
        "---\n\nMissing links.\n"
    )
    _, probs2 = audit_closeout(res_dir, all_nodes=True)
    kinds = {p.split()[0] for p in probs2}
    assert {"anchor", "finding", "question"} <= kinds


def test_bidirectional_hosted_graph_sync_pull_search_and_conflict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = load_walkthrough_module()
    ws = tmp_path / "remote-ws"
    mod.run_walkthrough(ws, artifact_cache=ARTIFACT_CACHE)
    res_dir = ws / "studies" / "01-ridge-repro" / "research"

    srv = _InMemoryGraphServer()
    try:
        monkeypatch.setenv("RESEARCH_GRAPH_ENDPOINT", srv.url)
        monkeypatch.setenv("RESEARCH_GRAPH_TOKEN", "test-workspace-scoped-bearer-token-12345")
        monkeypatch.setenv("RESEARCH_GRAPH_ALLOW_HTTP_LOCAL", "1")

        outbox = tmp_path / "outbox.json"
        # 1. Write local study graph to hosted service
        assert graph_cli.main(["sync", str(res_dir), "--outbox", str(outbox), "--repo-slug", "amc-study"]) == 0
        # Idempotent second sync is a no-op ("up-to-date")
        assert graph_cli.main(["sync", str(res_dir), "--outbox", str(outbox), "--repo-slug", "amc-study"]) == 0

        # 2. Simulate a teammate/peer agent publishing an in-flight experiment on another machine
        peer_outbox = tmp_path / "peer-outbox.json"
        from research_lineage.remote import Client, Publisher

        peer_client = Client(srv.url, "peer-workspace-scoped-bearer-token-67890", allow_http_local=True)
        Publisher(peer_client, peer_outbox).publish(
            {
                "amc-study/studies/peer-s2/nodes/E-peer-sahi-tiling": {
                    "id": "peer-s2/E-peer-sahi-tiling",
                    "type": "experiment",
                    "fields": {
                        "status": "open",
                        "title": "Peer agent running 640x640 SAHI overlap sweep on L4",
                        "result": "not yet run",
                    },
                    "body": "Currently running on node S4.",
                }
            }
        )

        # 3. Read all workspace records via `research-graph pull`
        capsys.readouterr()
        assert graph_cli.main(["pull", "--prefix", "amc-study/", "--json"]) == 0
        pulled = json.loads(capsys.readouterr().out)
        keys = {r["key"] for r in pulled}
        assert "amc-study/studies/ridge-repro/nodes/F-table73-repro" in keys
        assert "amc-study/studies/peer-s2/nodes/E-peer-sahi-tiling" in keys

        # 4. Anti-duplication search with `--include-remote` catches the peer's in-flight run!
        capsys.readouterr()
        assert graph_cli.main(["search", str(res_dir), "SAHI overlap", "--include-remote", "--json"]) == 0
        sr = json.loads(capsys.readouterr().out)
        assert len(sr["remote_matches"]) == 1
        assert sr["remote_matches"][0]["warning"] == "REMOTE IN-FLIGHT EXPERIMENT"

        # 5. Simulate a conflicting remote edit on a shared record -> sync must fail closed with 409
        srv.records["amc-study/studies/ridge-repro/manifest"]["revision"] = 99
        assert graph_cli.main(["sync", str(res_dir), "--outbox", str(outbox), "--repo-slug", "amc-study"]) == 1
    finally:
        srv.close()
