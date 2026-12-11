"""CLI for verified paper collections (`research-papers`).

  research-papers init [--dir papers]
  research-papers search QUERY [--limit 5]
  research-papers add (--doi DOI | --arxiv ID | --from-json FILE) [--id SLUG] [--file LABEL=SRC ...]
  research-papers claim PAPER_ID --claim-id ID --metric M --unit U --value V [--tolerance T] [--source LOC]
  research-papers list [--dir papers] [--json]
  research-papers verify [--dir papers]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .catalog import (
    PaperError,
    add_paper,
    add_target_claim,
    init_collection,
    load_catalog,
    search_papers,
    verify_collection,
)


def _parse_kv(items: list[str] | None, flag: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in items or []:
        if "=" not in item:
            raise SystemExit(f"{flag}: expected LABEL=VALUE, got {item!r}")
        k, v = item.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="research-papers", description="Manage verified paper collections and target claims.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="Initialize a local papers/ collection")
    p_init.add_argument("--dir", type=Path, default=Path("papers"))

    p_search = sub.add_parser("search", help="Search Semantic Scholar and CrossRef")
    p_search.add_argument("query")
    p_search.add_argument("--limit", type=int, default=5)
    p_search.add_argument("--json", action="store_true")

    p_add = sub.add_parser("add", help="Fetch, verify, and add a paper to the collection")
    grp = p_add.add_mutually_exclusive_group(required=True)
    grp.add_argument("--doi", help="Paper DOI (verified via CrossRef + Semantic Scholar)")
    grp.add_argument("--arxiv", help="arXiv identifier (verified via arXiv Atom API + Semantic Scholar)")
    grp.add_argument("--from-json", type=Path, help="Add from an explicit verified JSON manifest")
    p_add.add_argument("--id", help="Explicit paper slug (defaults to <author><year>-<keyword>)")
    p_add.add_argument("--file", action="append", help="Stage primary artifact LABEL=PATH_OR_URL (repeatable)")
    p_add.add_argument("--sha256", action="append", help="Expected SHA-256 LABEL=HEX for staged file")
    p_add.add_argument("--md5", action="append", help="Expected MD5 LABEL=HEX for staged file")
    p_add.add_argument("--dir", type=Path, default=Path("papers"))

    p_claim = sub.add_parser("claim", help="Record a published numerical target claim from a collected paper")
    p_claim.add_argument("paper_id")
    p_claim.add_argument("--claim-id", required=True)
    p_claim.add_argument("--metric", required=True)
    p_claim.add_argument("--unit", required=True)
    p_claim.add_argument("--value", type=float, required=True)
    p_claim.add_argument("--tolerance", type=float, default=None)
    p_claim.add_argument("--source", default="", help="Table/Figure/Section in the paper (e.g. 'Table 2, row 3')")
    p_claim.add_argument("--description", default="")
    p_claim.add_argument("--dir", type=Path, default=Path("papers"))

    p_list = sub.add_parser("list", help="List collected papers, cached artifacts, and target claims")
    p_list.add_argument("--dir", type=Path, default=Path("papers"))
    p_list.add_argument("--json", action="store_true")

    p_ver = sub.add_parser("verify", help="Verify checksums, identifiers, and BibTeX integrity")
    p_ver.add_argument("--dir", type=Path, default=Path("papers"))

    args = ap.parse_args(argv)
    try:
        if args.cmd == "init":
            cat = init_collection(args.dir)
            print(f"initialized paper collection at {cat.parent}")
            return 0

        if args.cmd == "search":
            hits = search_papers(args.query, limit=args.limit)
            if args.json:
                print(json.dumps(hits, indent=2))
            else:
                for i, h in enumerate(hits, 1):
                    ident = f"DOI:{h['doi']}" if h.get("doi") else (f"arXiv:{h['arxiv']}" if h.get("arxiv") else "no-id")
                    authors = ", ".join(h["authors"][:3]) + (" et al." if len(h["authors"]) > 3 else "")
                    print(f"[{i}] {h['title']} ({h.get('year') or 'n.d.'})")
                    print(f"    {authors} | {h.get('venue') or 'preprint'} | {ident} | citations={h.get('citations', 0)}")
            return 0

        if args.cmd == "add":
            manifest = json.loads(args.from_json.read_text()) if args.from_json else None
            rec = add_paper(
                args.dir,
                doi=args.doi,
                arxiv_id=args.arxiv,
                manifest=manifest,
                paper_id=args.id,
                artifacts=_parse_kv(args.file, "--file"),
                expected_sha256=_parse_kv(args.sha256, "--sha256"),
                expected_md5=_parse_kv(args.md5, "--md5"),
            )
            print(
                f"added {rec['id']} (bib={rec['bibtex_key']}, sources={','.join(rec['verified_sources'])}, "
                f"files={len(rec['files'])}, claims={len(rec['claims_target'])})"
            )
            return 0

        if args.cmd == "claim":
            c = add_target_claim(
                args.dir,
                args.paper_id,
                claim_id=args.claim_id,
                metric=args.metric,
                unit=args.unit,
                published_value=args.value,
                tolerance=args.tolerance,
                source_location=args.source,
                description=args.description,
            )
            print(f"recorded claim {args.paper_id}:{c['claim_id']} ({c['metric']}={c['published_value']} {c['unit']})")
            return 0

        if args.cmd == "list":
            cat = load_catalog(args.dir)
            if args.json:
                print(json.dumps(cat, indent=2))
            else:
                if not cat["papers"]:
                    print("no papers collected yet")
                for p in cat["papers"]:
                    ids = ", ".join(f"{k}:{v}" for k, v in p["identifiers"].items())
                    print(f"{p['id']:28} {str(p.get('year') or ''):6} files={len(p['files'])} claims={len(p['claims_target'])}  {p['title'][:64]}")
                    print(f"    [{ids}] verified={','.join(p['verified_sources'])}")
            return 0

        if args.cmd == "verify":
            errors = verify_collection(args.dir)
            for e in errors:
                print(f"FAIL: {e}", file=sys.stderr)
            if errors:
                return 1
            cat = load_catalog(args.dir)
            n_files = sum(len(p.get("files", [])) for p in cat["papers"])
            n_claims = sum(len(p.get("claims_target", [])) for p in cat["papers"])
            print(f"ok: {len(cat['papers'])} verified papers, {n_files} checksummed files, {n_claims} target claims")
            return 0
    except PaperError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
