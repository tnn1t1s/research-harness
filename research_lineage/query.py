"""Query, deduplicate, trace lineage, and audit close-out invariants on research graphs."""

from __future__ import annotations

import subprocess
from collections import deque
from pathlib import Path

from . import graph
from .schema import EDGES, NOT_RECORDED

GRADED = {"supported", "refuted", "inconclusive", "dead-end"}


def load_with_linked(study_dir: Path) -> tuple[graph.Study, dict[str, graph.Study], list[str]]:
    """Load the primary study plus any cross-linked studies declared in `[links]`."""
    study, errors = graph.load(study_dir, check_runs=False)
    linked: dict[str, graph.Study] = {}
    for sid, lpath in sorted(study.links.items()):
        if lpath.is_dir() and (lpath / graph.STUDY_FILE).is_file():
            other, _ = graph.load(lpath, check_runs=False)
            linked[sid] = other
    return study, linked, errors


def summarize_study(
    study_dir: Path,
    *,
    limit: int = 25,
    node_type: str | None = None,
    status_filter: str | None = None,
) -> dict:
    """Return a structured briefing of the graph for pre-round reading and deduplication."""
    study, linked, errors = load_with_linked(study_dir)
    schema_errors = [e for e in errors if "not found under" not in e]

    items = []
    for nid, meta in study.nodes.items():
        if node_type and meta.get("type") != node_type:
            continue
        if status_filter and meta.get("status") != status_filter:
            continue
        items.append(
            {
                "id": nid,
                "type": meta.get("type", ""),
                "date": str(meta.get("date", "")),
                "status": meta.get("status", ""),
                "title": meta.get("title", ""),
                "result": meta.get("result", ""),
                "kind": meta.get("kind"),
                "scope": meta.get("scope"),
                "decision": meta.get("decision"),
                "prediction": meta.get("prediction"),
                "edges": {e: list(meta.get(e, [])) for e in EDGES if meta.get(e)},
            }
        )
    items.sort(key=lambda x: (x["date"], x["id"]), reverse=True)

    counts_by_type: dict[str, int] = {}
    for m in study.nodes.values():
        t = m.get("type", "unknown")
        counts_by_type[t] = counts_by_type.get(t, 0) + 1

    in_flight = [x for x in items if x["type"] == "experiment" and x["status"] == "open"]
    do_not_repeat = [x for x in items if x["type"] == "experiment" and x["status"] in ("refuted", "dead-end")]
    open_questions = [x for x in items if x["type"] == "question" and x["status"] == "open"]
    current_findings = [x for x in items if x["type"] == "finding" and x["status"] == "current"]

    return {
        "study": {"id": study.id, "title": study.title},
        "linked_studies": sorted(linked.keys()),
        "counts": counts_by_type,
        "schema_errors": schema_errors,
        "in_flight_experiments": in_flight,
        "closed_or_refuted_branches": do_not_repeat,
        "open_questions": open_questions,
        "current_findings": current_findings,
        "recent_nodes": items[:limit],
    }


def search_graph(
    study_dir: Path,
    query: str,
    *,
    remote_records: list[dict] | None = None,
) -> dict:
    """Case-insensitive multi-term search across local, linked cross-study, and remote records."""
    terms = [t.lower() for t in query.split() if t.strip()]
    if not terms:
        raise ValueError("search query must be non-empty")

    study, linked, _ = load_with_linked(study_dir)
    all_studies = [(study.id, study, True), *((sid, s, False) for sid, s in sorted(linked.items()))]

    matches = []
    for sid, st, is_primary in all_studies:
        for nid, meta in sorted(st.nodes.items()):
            body = st.bodies.get(nid, "")
            haystack_fields = {
                "id": nid,
                "title": str(meta.get("title", "")),
                "result": str(meta.get("result", "")),
                "question": str(meta.get("question", "")),
                "prediction": str(meta.get("prediction", "")),
                "scope": str(meta.get("scope", "")),
                "decision": str(meta.get("decision", "")),
                "body": body,
            }
            combined = "\n".join(haystack_fields.values()).lower()
            if all(term in combined for term in terms):
                hit_in = [k for k, v in haystack_fields.items() if any(term in v.lower() for term in terms)]
                status = str(meta.get("status", ""))
                warning = None
                if status in ("dead-end", "refuted", "rejected"):
                    warning = f"DO NOT DUPLICATE BLINDLY: prior {meta.get('type')} is {status}"
                elif meta.get("type") == "experiment" and status == "open":
                    warning = "IN FLIGHT: experiment is already open/running"
                matches.append(
                    {
                        "source": "local" if is_primary else f"linked:{sid}",
                        "qualified_id": nid if is_primary else f"{sid}/{nid}",
                        "type": meta.get("type"),
                        "status": status,
                        "date": meta.get("date"),
                        "title": meta.get("title"),
                        "result": meta.get("result"),
                        "matched_in": hit_in,
                        "warning": warning,
                    }
                )

    remote_matches = []
    for rec in remote_records or []:
        key = str(rec.get("key", ""))
        val = rec.get("value", {})
        text_blob = f"{key}\n{val}".lower()
        if all(term in text_blob for term in terms):
            fields = val.get("fields", {}) if isinstance(val, dict) else {}
            status = str(fields.get("status") or (val.get("status") if isinstance(val, dict) else "") or "")
            warning = None
            if status in ("dead-end", "refuted", "rejected"):
                warning = f"REMOTE CLOSED BRANCH ({status})"
            elif status == "open" and (isinstance(val, dict) and val.get("type") == "experiment"):
                warning = "REMOTE IN-FLIGHT EXPERIMENT"
            remote_matches.append(
                {
                    "source": "remote",
                    "key": key,
                    "revision": rec.get("revision"),
                    "author": rec.get("author"),
                    "type": val.get("type") if isinstance(val, dict) else None,
                    "status": status,
                    "title": fields.get("title") if isinstance(fields, dict) else None,
                    "result": fields.get("result") if isinstance(fields, dict) else None,
                    "warning": warning,
                }
            )

    return {
        "query": query,
        "local_and_linked_matches": matches,
        "remote_matches": remote_matches,
    }


def trace_lineage(study_dir: Path, target_id: str) -> dict:
    """Trace full upstream ancestors and downstream descendants of `target_id` across all typed edges."""
    study, linked, _ = load_with_linked(study_dir)

    def _qual(sid: str, nid: str) -> str:
        if "/" in nid:
            part_s, part_n = nid.split("/", 1)
            return f"{part_s}/{part_n}"
        return f"{sid}/{nid}"

    all_nodes: dict[str, dict] = {}
    for sid, st in [(study.id, study), *sorted(linked.items())]:
        for nid, meta in st.nodes.items():
            qid = f"{sid}/{nid}"
            all_nodes[qid] = {
                "qualified_id": qid,
                "id": nid,
                "study": sid,
                "type": meta.get("type"),
                "status": meta.get("status"),
                "date": meta.get("date"),
                "title": meta.get("title"),
                "result": meta.get("result"),
                "prediction": meta.get("prediction"),
                "scope": meta.get("scope"),
                "runs": meta.get("runs"),
                "measurements_count": len(st.measurements.get(nid, [])),
            }

    # Resolve target_id (allow bare `E-foo` in primary study or qualified `study/E-foo`)
    focus = target_id if "/" in target_id else f"{study.id}/{target_id}"
    if focus not in all_nodes:
        raise KeyError(f"node {target_id!r} not found in study {study.id!r} or linked studies")

    # Build directed adjacency lists representing epistemic flow:
    # When B `builds_on` A or B `motivated_by` A -> A is upstream of B (`A -> B`).
    # When E `supports` F, E `refutes` F, E `raises` Q -> E is upstream of F/Q (`E -> F/Q`).
    # When B `supersedes` A -> A is older upstream history replaced by B (`A -> B`).
    # When A_art `describes` X -> X is upstream of artifact A_art (`X -> A_art`).
    upstream_of: dict[str, list[tuple[str, str]]] = {k: [] for k in all_nodes}
    downstream_of: dict[str, list[tuple[str, str]]] = {k: [] for k in all_nodes}

    def _link(older_q: str, newer_q: str, label: str) -> None:
        if older_q in all_nodes and newer_q in all_nodes:
            downstream_of[older_q].append((label, newer_q))
            upstream_of[newer_q].append((label, older_q))

    for sid, st in [(study.id, study), *sorted(linked.items())]:
        for nid, meta in st.nodes.items():
            src_q = f"{sid}/{nid}"
            for edge in ("builds_on", "motivated_by", "supersedes"):
                for tgt in meta.get(edge, []):
                    tgt_q = _qual(sid, tgt)
                    _link(tgt_q, src_q, edge)
            for edge in ("supports", "refutes", "raises"):
                for tgt in meta.get(edge, []):
                    tgt_q = _qual(sid, tgt)
                    _link(src_q, tgt_q, edge)
            for tgt in meta.get("describes", []):
                tgt_q = _qual(sid, tgt)
                _link(tgt_q, src_q, "describes")

    def _bfs(adj: dict[str, list[tuple[str, str]]]) -> list[dict]:
        seen = {focus}
        q: deque[tuple[str, int]] = deque([(focus, 0)])
        walked = []
        while q:
            curr, depth = q.popleft()
            for rel, nxt in adj.get(curr, []):
                walked.append(
                    {
                        "depth": depth + 1,
                        "from": curr,
                        "relation": rel,
                        "node": all_nodes[nxt],
                    }
                )
                if nxt not in seen:
                    seen.add(nxt)
                    q.append((nxt, depth + 1))
        return walked

    return {
        "focus": all_nodes[focus],
        "upstream_ancestors": _bfs(upstream_of),
        "downstream_descendants": _bfs(downstream_of),
    }


def _changed_nodes(rdir: Path, git_range: str) -> set[str]:
    top = subprocess.run(
        ["git", "-C", str(rdir), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    out: set[str] = set()
    for args in (
        ["diff", "--name-only", git_range],
        ["diff", "--name-only", "HEAD"],
        ["ls-files", "--others", "--exclude-standard"],
    ):
        r = subprocess.run(["git", "-C", top, *args], capture_output=True, text=True)
        if r.returncode != 0:
            continue
        for line in r.stdout.splitlines():
            p = (Path(top) / line).resolve()
            if p.parent == (rdir / "nodes").resolve() and p.suffix == ".md":
                out.add(p.stem)
    return out


def _waivers(path: Path) -> set[str]:
    text = path.read_text()
    head = text.split("\n---\n", 1)[0]
    return {w for w in ("no new finding", "no new question") if f"# closeout: {w}" in head}


def audit_closeout(
    study_dir: Path,
    *,
    all_nodes: bool = True,
    since: str | None = None,
    base: str = "origin/main",
) -> tuple[int, list[str]]:
    """Mechanical round close-out audit ensuring every graded experiment leaves complete lineage."""
    rdir = study_dir.resolve()
    study, errors = graph.load(rdir, check_runs=False)
    if all_nodes:
        scope = set(study.nodes)
    else:
        rng = f"{since}..HEAD" if since else f"{base}...HEAD"
        scope = _changed_nodes(rdir, rng)

    problems: list[str] = []
    for e in errors:
        nid = e.split(":", 1)[0].removesuffix(".md").removeprefix("measurements/").removesuffix(".tsv")
        if "not found under" in e:
            continue
        if nid in scope or not any(n in e for n in study.nodes):
            problems.append(f"schema    {e}")

    nodes = study.nodes
    cited_by: dict[str, list[str]] = {}
    for nid, m in nodes.items():
        for q in m.get("motivated_by", []):
            cited_by.setdefault(q, []).append(nid)

    for nid in sorted(scope):
        m = nodes.get(nid)
        if m is None:
            continue
        t = m.get("type")
        path = rdir / "nodes" / f"{nid}.md"
        if t == "experiment":
            if not (m.get("builds_on") or m.get("motivated_by")):
                problems.append(f"anchor    {nid}: no builds_on or motivated_by; state what prior node it starts from")
            if m.get("status") in GRADED:
                w = _waivers(path)
                if nid not in study.measurements and m.get("runs") != [NOT_RECORDED]:
                    problems.append(f"measure   {nid}: graded but missing measurements/{nid}.tsv")
                if not (m.get("supports") or m.get("refutes")) and "no new finding" not in w:
                    problems.append(
                        f"finding   {nid}: graded with no supports/refutes edge to an F- node "
                        "and no '# closeout: no new finding - <reason>' front-matter comment"
                    )
                if not m.get("raises") and "no new question" not in w:
                    problems.append(
                        f"question  {nid}: graded with no raises edge to a Q- node "
                        "and no '# closeout: no new question - <reason>' front-matter comment"
                    )
                for q in m.get("motivated_by", []):
                    if (
                        q.startswith("Q-")
                        and q in nodes
                        and nid not in study.bodies.get(q, "")
                        and nid not in str(nodes[q].get("result", ""))
                    ):
                        problems.append(
                            f"q-update  {q}: motivated {nid}, which is graded, "
                            f"but {q}'s body and result do not cite {nid}"
                        )
        if (
            t == "question"
            and m.get("status") == "answered"
            and not cited_by.get(nid)
            and not any(nid in n.get("raises", []) for n in nodes.values())
        ):
            problems.append(f"q-orphan  {nid}: answered but no experiment raises it or is motivated by it")

    return len(scope), problems
