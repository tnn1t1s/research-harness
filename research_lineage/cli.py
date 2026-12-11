"""research-graph command line: read, deduplicate, trace lineage, audit, and sync research graphs.

  research-graph status  STUDY_DIR [--limit 20] [--type TYPE] [--status STATUS] [--json]
  research-graph search  STUDY_DIR QUERY [--include-remote] [--prefix PREFIX] [--json]
  research-graph lineage STUDY_DIR NODE_ID [--json]
  research-graph audit   STUDY_DIR [--all | --since COMMIT | --base REF]
  research-graph check   STUDY_DIR [--check] [--check-runs]
  research-graph export  STUDY_DIR [OUT] [--check-runs]
  research-graph view    STUDY_DIR [--out FILE] [--open]
  research-graph pull    [--prefix PREFIX | --key KEY] [--revision REV] [--endpoint URL] [--json]
  research-graph sync    STUDY_DIR --outbox PATH [--endpoint URL] [--repo-slug SLUG] [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from . import render
from .export import export
from .graph import load
from .view import render as render_view
import webbrowser
from .query import audit_closeout, search_graph, summarize_study, trace_lineage
from .remote import Client, GraphError, Publisher, study_documents
from .schema import TYPES


def _infer_repo_slug(study_dir: Path) -> str:
    try:
        out = subprocess.check_output(
            ["git", "-C", str(study_dir), "rev-parse", "--show-toplevel"],
            stderr=subprocess.DEVNULL,
        ).decode().strip()
        if out:
            return Path(out).name
    except (OSError, subprocess.CalledProcessError):
        pass
    return "study-repo"


def _make_remote_client(endpoint_arg: str | None, token_env: str) -> Client:
    endpoint = endpoint_arg or os.environ.get("RESEARCH_GRAPH_ENDPOINT", "").strip()
    if not endpoint:
        raise SystemExit("FAIL: specify --endpoint or set RESEARCH_GRAPH_ENDPOINT")
    token = os.environ.get(token_env, "").strip()
    allow_local = os.environ.get("RESEARCH_GRAPH_ALLOW_HTTP_LOCAL") == "1"
    try:
        return Client(endpoint, token, allow_http_local=allow_local)
    except ValueError as exc:
        raise SystemExit(f"FAIL: {exc}") from exc


def run_check(study_dir: Path, check_only: bool, check_runs: bool) -> int:
    study, errors = load(study_dir, check_runs=check_runs)
    for e in errors:
        print(e)
    if errors:
        return 1
    counts = {t: sum(m["type"] == t for m in study.nodes.values()) for t in TYPES}
    summary = ", ".join(f"{n} {t}s" for t, n in counts.items())
    readme = study.dir / "README.md"
    if not readme.is_file():
        print(f"ok: {summary} (no README.md)")
        return 0
    old = readme.read_text()
    new = render.splice(
        render.splice(old, "table", render.table(study.nodes)),
        "graph",
        render.graph(study.nodes),
    )
    if new != old:
        if check_only:
            print("README.md generated blocks are stale; run check without --check")
            return 1
        readme.write_text(new)
        print(f"ok: {summary}; README.md regenerated")
    else:
        print(f"ok: {summary}; README.md up to date")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="research-graph",
        description="Read, search, trace lineage, audit, and sync typed empirical research graphs.",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_st = sub.add_parser("status", help="Read graph summary: open/in-flight runs, dead-ends, findings, questions")
    p_st.add_argument("study_dir", type=Path)
    p_st.add_argument("--limit", type=int, default=20)
    p_st.add_argument("--type", choices=sorted(TYPES.keys()), default=None)
    p_st.add_argument("--status", default=None)
    p_st.add_argument("--json", action="store_true")

    p_sr = sub.add_parser("search", help="Search local, linked, and optional hosted graph records to avoid duplicate work")
    p_sr.add_argument("study_dir", type=Path)
    p_sr.add_argument("query")
    p_sr.add_argument("--include-remote", action="store_true", help="Also query hosted research-graph records")
    p_sr.add_argument("--prefix", default="", help="Remote key prefix filter when --include-remote is set")
    p_sr.add_argument("--endpoint", default=None)
    p_sr.add_argument("--token-env", default="RESEARCH_GRAPH_TOKEN")
    p_sr.add_argument("--json", action="store_true")

    p_ln = sub.add_parser("lineage", help="Trace upstream ancestors and downstream descendants of a node")
    p_ln.add_argument("study_dir", type=Path)
    p_ln.add_argument("node_id")
    p_ln.add_argument("--json", action="store_true")

    p_au = sub.add_parser("audit", help="Verify round close-out completeness (anchors, measurements, findings, questions)")
    p_au.add_argument("study_dir", type=Path)
    grp_au = p_au.add_mutually_exclusive_group()
    grp_au.add_argument("--all", action="store_true", help="Audit all nodes in the study (default when no git range given)")
    grp_au.add_argument("--since", default=None, help="Audit nodes changed since commit")
    grp_au.add_argument("--base", default=None, help="Audit nodes changed since branch diverged from base ref")

    p_chk = sub.add_parser("check", help="Validate schemas, edges, measurements, and prediction git ordering")
    p_chk.add_argument("study_dir", type=Path)
    p_chk.add_argument("--check", action="store_true", help="fail if README.md generated blocks are stale")
    p_chk.add_argument("--check-runs", action="store_true", help="also verify run directories exist under [runs].root")

    p_exp = sub.add_parser("export", help="Export study graph and measurements as portable JSON")
    p_exp.add_argument("study_dir", type=Path)
    p_exp.add_argument("out", type=Path, nargs="?")
    p_exp.add_argument("--check-runs", action="store_true")

    p_view = sub.add_parser("view", help="Write a self-contained HTML view of the study graph (no network access)")
    p_view.add_argument("study_dir", type=Path)
    p_view.add_argument(
        "--out",
        type=Path,
        default=None,
        help="HTML file to write (default: <git top level>/preview/<study id>-graph.html; preview/ is gitignored by `research init`)",
    )
    p_view.add_argument("--open", action="store_true", help="Open the written file in the default browser")

    p_pull = sub.add_parser("pull", help="Read shared records from a hosted research-graph workspace")
    grp_pl = p_pull.add_mutually_exclusive_group()
    grp_pl.add_argument("--prefix", default="", help="List records matching key prefix")
    grp_pl.add_argument("--key", default=None, help="Fetch a single exact record key")
    p_pull.add_argument("--revision", type=int, default=None, help="Optional exact revision for --key")
    p_pull.add_argument("--limit", type=int, default=100)
    p_pull.add_argument("--endpoint", default=None)
    p_pull.add_argument("--token-env", default="RESEARCH_GRAPH_TOKEN")
    p_pull.add_argument("--json", action="store_true")

    p_sync = sub.add_parser("sync", help="Atomically publish study graph to a hosted research-graph endpoint")
    p_sync.add_argument("study_dir", type=Path)
    p_sync.add_argument("--outbox", type=Path, required=True, help="Durable local outbox JSON file")
    p_sync.add_argument("--endpoint", default=None, help="HTTPS endpoint (defaults to $RESEARCH_GRAPH_ENDPOINT)")
    p_sync.add_argument("--repo-slug", default=None, help="Repository namespace prefix (defaults to git repo folder name)")
    p_sync.add_argument("--token-env", default="RESEARCH_GRAPH_TOKEN")
    p_sync.add_argument("--dry-run", action="store_true", help="Print key list without network calls")

    args = ap.parse_args(argv)

    if args.cmd == "status":
        info = summarize_study(args.study_dir, limit=args.limit, node_type=args.type, status_filter=args.status)
        if args.json:
            print(json.dumps(info, indent=2))
            return 0
        print(f"Study: {info['study']['id']} — {info['study']['title']}")
        counts_str = ", ".join(f"{v} {k}s" for k, v in sorted(info["counts"].items())) or "empty"
        print(f"Nodes: {counts_str}")
        if info["in_flight_experiments"]:
            print("\nIn-flight experiments (DO NOT DUPLICATE):")
            for x in info["in_flight_experiments"]:
                print(f"  {x['id']:32} [open]      {x['title']}")
        if info["closed_or_refuted_branches"]:
            print("\nRefuted or dead-end branches (DO NOT REPEAT WITHOUT NEW MECHANISM):")
            for x in info["closed_or_refuted_branches"]:
                print(f"  {x['id']:32} [{x['status']}]  {x['result']}")
        if info["current_findings"]:
            print("\nCurrent findings:")
            for x in info["current_findings"]:
                print(f"  {x['id']:32} [{x['kind']}]  {x['result']}")
        if info["open_questions"]:
            print("\nOpen questions:")
            for x in info["open_questions"]:
                print(f"  {x['id']:32} decision: {x['decision']}")
        return 0

    if args.cmd == "search":
        remote_recs = None
        if args.include_remote:
            client = _make_remote_client(args.endpoint, args.token_env)
            remote_recs = list(client.records(prefix=args.prefix))
        res = search_graph(args.study_dir, args.query, remote_records=remote_recs)
        if args.json:
            print(json.dumps(res, indent=2))
            return 0
        loc = res["local_and_linked_matches"]
        rem = res["remote_matches"]
        if not loc and not rem:
            print(f"0 matches for {args.query!r}")
            return 0
        for h in loc:
            warn = f"  !! {h['warning']}" if h["warning"] else ""
            print(f"[{h['source']}] {h['qualified_id']} ({h['type']}, {h['status']}): {h['title']}{warn}")
            print(f"    result: {h['result']}  (matched: {', '.join(h['matched_in'])})")
        for r in rem:
            warn = f"  !! {r['warning']}" if r["warning"] else ""
            print(f"[remote r{r['revision']} by {r.get('author') or 'peer'}] {r['key']} ({r.get('status') or 'record'}){warn}")
            if r.get("result"):
                print(f"    result: {r['result']}")
        return 0

    if args.cmd == "lineage":
        try:
            lin = trace_lineage(args.study_dir, args.node_id)
        except KeyError as exc:
            print(f"FAIL: {exc}", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps(lin, indent=2))
            return 0
        f = lin["focus"]
        print(f"Focus: {f['qualified_id']} ({f['type']}, status={f['status']})")
        print(f"  title : {f['title']}")
        print(f"  result: {f['result']}")
        if lin["upstream_ancestors"]:
            print("\nUpstream ancestors (what this started from):")
            for step in lin["upstream_ancestors"]:
                n = step["node"]
                indent = "  " * step["depth"]
                print(f"{indent}<-({step['relation']})-- {n['qualified_id']} [{n['status']}] {n['result']}")
        if lin["downstream_descendants"]:
            print("\nDownstream descendants (what built on or came out of this):")
            for step in lin["downstream_descendants"]:
                n = step["node"]
                indent = "  " * step["depth"]
                print(f"{indent}--({step['relation']})-> {n['qualified_id']} [{n['status']}] {n['result']}")
        return 0

    if args.cmd == "audit":
        use_all = args.all or (args.since is None and args.base is None)
        n_audited, problems = audit_closeout(
            args.study_dir,
            all_nodes=use_all,
            since=args.since,
            base=args.base or "origin/main",
        )
        for p in problems:
            print(p)
        print(f"AUDIT {'FAIL' if problems else 'PASS'}: {n_audited} nodes audited, {len(problems)} gaps")
        return 1 if problems else 0

    if args.cmd == "check":
        return run_check(args.study_dir, args.check, args.check_runs)

    if args.cmd == "pull":
        client = _make_remote_client(args.endpoint, args.token_env)
        try:
            if args.key is not None:
                rec = client.get(args.key, revision=args.revision)
                if args.json:
                    print(json.dumps(rec, indent=2))
                elif rec is None:
                    print(f"not found: {args.key}")
                    return 1
                else:
                    print(f"{rec['key']} (rev {rec['revision']}, author={rec.get('author')})")
                    print(json.dumps(rec["value"], indent=2))
                return 0
            recs = []
            for r in client.records(prefix=args.prefix, limit=min(args.limit, 1000)):
                recs.append(r)
                if len(recs) >= args.limit:
                    break
            if args.json:
                print(json.dumps(recs, indent=2))
            else:
                if not recs:
                    print("0 remote records")
                for r in recs:
                    val = r.get("value", {})
                    vtype = val.get("type", "doc") if isinstance(val, dict) else "doc"
                    fields = val.get("fields", {}) if isinstance(val, dict) else {}
                    status = fields.get("status", "") if isinstance(fields, dict) else ""
                    res_line = fields.get("result", "") if isinstance(fields, dict) else ""
                    tag = f"{vtype}:{status}".strip(":")
                    print(f"{r['key']:54} r{str(r['revision']):<4} [{tag}] {str(res_line)[:60]}")
            return 0
        except GraphError as exc:
            print(f"FAIL: {exc}", file=sys.stderr)
            return 1

    study, errors = load(args.study_dir, check_runs=getattr(args, "check_runs", False))
    for e in errors:
        print(e, file=sys.stderr)
    if errors:
        return 1

    exported = export(study)
    if args.cmd == "export":
        text = json.dumps(exported, indent=1, sort_keys=True) + "\n"
        if args.out is not None:
            args.out.write_text(text)
        else:
            sys.stdout.write(text)
        return 0

    if args.cmd == "view":
        out = args.out
        if out is None:
            try:
                top = subprocess.check_output(
                    ["git", "-C", str(study.dir), "rev-parse", "--show-toplevel"], stderr=subprocess.DEVNULL
                ).decode().strip()
            except (OSError, subprocess.CalledProcessError):
                print("FAIL: study is not in a git repository; pass --out FILE", file=sys.stderr)
                return 1
            out = Path(top) / "preview" / f"{study.id}-graph.html"
        out = out.resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(render_view(exported))
        print(f"wrote {out}")
        if args.open:
            webbrowser.open(out.as_uri())
        return 0

    slug = args.repo_slug or _infer_repo_slug(study.dir)
    docs = study_documents(exported, repo_slug=slug)
    if args.dry_run:
        for k in sorted(docs):
            print(f"dry-run: {k}")
        return 0

    client = _make_remote_client(args.endpoint, args.token_env)
    try:
        pub = Publisher(client, args.outbox)
        reply = pub.publish(docs)
    except (GraphError, ValueError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    print("up-to-date" if reply is None else f"published {len(reply.get('records', []))} records")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
