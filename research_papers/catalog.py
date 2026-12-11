"""Manage a hallucination-free local paper collection and bibliography.

Every paper entry in `papers/catalog.json` carries:
- A primary registry identifier (`doi`, `arxiv`, or explicit `local_manifest` for synthetic/internal baselines)
- `verified_sources` listing the registries checked
- Verified BibTeX (fetched from CrossRef / arXiv, never recalled from model memory)
- Local cached primary files (PDF, JATS XML, model checkpoints, dataset tables) with SHA-256 and MD5 checksums
- Structured `claims_target` rows for preregistered reproduction targets
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

CATALOG_VERSION = 1
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
USER_AGENT = "research-harness/0.1 (+https://github.com/tnn1t1s/research-harness)"


class PaperError(ValueError):
    pass


def _http_get(url: str, accept: str = "application/json", timeout: int = 20) -> bytes:
    req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        raise PaperError(f"HTTP {exc.code} fetching {url}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise PaperError(f"network error fetching {url}: {exc}") from exc


def file_hashes(path: Path) -> dict[str, str | int]:
    h256 = hashlib.sha256()
    hmd5 = hashlib.md5()
    total = 0
    with path.open("rb") as f:
        while chunk := f.read(65536):
            h256.update(chunk)
            hmd5.update(chunk)
            total += len(chunk)
    return {"bytes": total, "sha256": h256.hexdigest(), "md5": hmd5.hexdigest()}


def make_slug(authors: list[str], year: int | str | None, title: str) -> str:
    surname = "paper"
    if authors:
        first = authors[0].strip()
        parts = [p for p in re.split(r"[\s,]+", first) if p]
        surname = parts[0].lower() if "," in first else parts[-1].lower()
        surname = re.sub(r"[^a-z0-9]", "", surname) or "paper"
    yr = str(year or "nd")
    words = [re.sub(r"[^a-z0-9]", "", w.lower()) for w in title.split()]
    stop = {"a", "an", "the", "of", "for", "in", "on", "with", "and", "to", "from", "using", "via", "by"}
    kw = next((w for w in words if w and w not in stop and len(w) > 2), "work")
    slug = f"{surname}{yr}-{kw}"[:48]
    return slug


def normalize_doi(doi: str) -> str:
    d = doi.strip()
    for prefix in ("https://doi.org/", "http://doi.org/", "https://dx.doi.org/", "doi:"):
        if d.lower().startswith(prefix):
            d = d[len(prefix):]
    if not d or "/" not in d:
        raise PaperError(f"invalid DOI: {doi!r}")
    return d


def normalize_arxiv(arxiv_id: str) -> str:
    a = arxiv_id.strip()
    for prefix in ("https://arxiv.org/abs/", "https://arxiv.org/pdf/", "arxiv:"):
        if a.lower().startswith(prefix):
            a = a[len(prefix):]
    if a.endswith(".pdf"):
        a = a[:-4]
    a = re.sub(r"v\d+$", "", a)
    if not a:
        raise PaperError(f"invalid arXiv ID: {arxiv_id!r}")
    return a


def fetch_crossref(doi: str) -> dict:
    clean = normalize_doi(doi)
    quoted = urllib.parse.quote(clean, safe="")
    raw = _http_get(f"https://api.crossref.org/works/{quoted}")
    msg = json.loads(raw).get("message", {})
    title_list = msg.get("title") or []
    title = " ".join(str(title_list[0]).split()) if title_list else ""
    authors = []
    for a in msg.get("author") or []:
        given = a.get("given", "").strip()
        family = a.get("family", "").strip()
        if family and given:
            authors.append(f"{family}, {given}")
        elif family or given:
            authors.append(family or given)
    year = None
    for k in ("published-print", "published-online", "issued", "created"):
        parts = (msg.get(k) or {}).get("date-parts") or []
        if parts and parts[0]:
            year = int(parts[0][0])
            break
    containers = msg.get("container-title") or []
    venue = str(containers[0]).strip() if containers else msg.get("publisher", "")
    bib_bytes = _http_get(f"https://doi.org/{quoted}", accept="application/x-bibtex; charset=utf-8")
    bibtex = bib_bytes.decode("utf-8", errors="replace").strip()
    return {
        "title": title,
        "authors": authors,
        "year": year,
        "venue": venue,
        "identifiers": {"doi": clean},
        "verified_sources": ["crossref"],
        "bibtex": bibtex,
    }


def fetch_arxiv(arxiv_id: str) -> dict:
    clean = normalize_arxiv(arxiv_id)
    xml_bytes = _http_get(
        f"https://export.arxiv.org/api/query?id_list={urllib.parse.quote(clean)}",
        accept="application/atom+xml",
    )
    ns = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
    root = ET.fromstring(xml_bytes)
    entry = root.find("atom:entry", ns)
    if entry is None or entry.findtext("atom:title", default="", namespaces=ns).strip() == "Error":
        raise PaperError(f"arXiv entry not found for {clean!r}")
    title = " ".join(entry.findtext("atom:title", default="", namespaces=ns).split())
    if not title:
        raise PaperError(f"arXiv entry {clean!r} has empty title")
    authors = [
        " ".join(a.findtext("atom:name", default="", namespaces=ns).split())
        for a in entry.findall("atom:author", ns)
    ]
    authors = [a for a in authors if a]
    published = entry.findtext("atom:published", default="", namespaces=ns)
    year = int(published[:4]) if len(published) >= 4 and published[:4].isdigit() else None
    prim = entry.find("arxiv:primary_category", ns)
    primary_class = prim.attrib.get("term", "cs.LG") if prim is not None else "cs.LG"
    doi_el = entry.findtext("arxiv:doi", default="", namespaces=ns).strip()
    slug = make_slug(authors, year, title)
    bib_key = slug.replace("-", "_")
    author_bib = " and ".join(authors) if authors else "Unknown"
    bibtex = (
        f"@misc{{{bib_key},\n"
        f"  title = {{{title}}},\n"
        f"  author = {{{author_bib}}},\n"
        f"  year = {{{year or ''}}},\n"
        f"  eprint = {{{clean}}},\n"
        f"  archivePrefix = {{arXiv}},\n"
        f"  primaryClass = {{{primary_class}}},\n"
        f"  url = {{https://arxiv.org/abs/{clean}}}\n"
        f"}}"
    )
    ids = {"arxiv": clean}
    if doi_el:
        ids["doi"] = doi_el
    return {
        "title": title,
        "authors": authors,
        "year": year,
        "venue": f"arXiv ({primary_class})",
        "identifiers": ids,
        "verified_sources": ["arxiv"],
        "bibtex": bibtex,
    }


def check_semantic_scholar(identifier: str) -> dict | None:
    """Secondary confirmation via Semantic Scholar Graph API (best-effort)."""
    quoted = urllib.parse.quote(identifier, safe=":")
    url = f"https://api.semanticscholar.org/graph/v1/paper/{quoted}?fields=paperId,title,year,externalIds,venue,citationCount"
    try:
        raw = _http_get(url, timeout=10)
        return json.loads(raw)
    except PaperError:
        return None


def search_papers(query: str, limit: int = 5) -> list[dict]:
    """Search CrossRef and Semantic Scholar for candidate papers."""
    q = urllib.parse.quote(query)
    out: list[dict] = []
    try:
        raw = _http_get(
            f"https://api.semanticscholar.org/graph/v1/paper/search?query={q}&limit={int(limit)}&fields=paperId,title,authors,year,venue,externalIds,citationCount",
            timeout=15,
        )
        for item in json.loads(raw).get("data") or []:
            ext = item.get("externalIds") or {}
            out.append(
                {
                    "title": item.get("title", ""),
                    "authors": [a.get("name", "") for a in (item.get("authors") or [])],
                    "year": item.get("year"),
                    "venue": item.get("venue") or "",
                    "doi": ext.get("DOI"),
                    "arxiv": ext.get("ArXiv"),
                    "citations": item.get("citationCount", 0),
                    "source": "semantic_scholar",
                }
            )
        if out:
            return out
    except PaperError:
        pass

    raw = _http_get(f"https://api.crossref.org/works?query={q}&rows={int(limit)}", timeout=15)
    for item in (json.loads(raw).get("message") or {}).get("items") or []:
        titles = item.get("title") or [""]
        authors = [
            f"{a.get('family', '')}, {a.get('given', '')}".strip(", ")
            for a in (item.get("author") or [])
        ]
        parts = ((item.get("issued") or {}).get("date-parts") or [[None]])[0]
        containers = item.get("container-title") or [""]
        out.append(
            {
                "title": titles[0],
                "authors": authors,
                "year": parts[0],
                "venue": containers[0],
                "doi": item.get("DOI"),
                "arxiv": None,
                "citations": item.get("is-referenced-by-count", 0),
                "source": "crossref",
            }
        )
    return out


def rewrite_bibtex_key(bibtex: str, desired_key: str) -> tuple[str, str]:
    m = re.match(r"^(@[A-Za-z]+\s*\{\s*)([^,\s]+)(\s*,)", bibtex.strip())
    if not m:
        raise PaperError("BibTeX entry has invalid header")
    key = desired_key.replace("-", "_")
    updated = f"{m.group(1)}{key}{m.group(3)}{bibtex.strip()[m.end():]}"
    return key, updated


def init_collection(papers_dir: Path) -> Path:
    papers_dir = papers_dir.resolve()
    papers_dir.mkdir(parents=True, exist_ok=True)
    cat_path = papers_dir / "catalog.json"
    if not cat_path.exists():
        cat_path.write_text(json.dumps({"version": CATALOG_VERSION, "papers": []}, indent=2) + "\n")
    bib_path = papers_dir / "references.bib"
    if not bib_path.exists():
        bib_path.write_text("% Generated by research-papers from catalog.json. Do not hand-edit.\n")
    readme = papers_dir / "README.md"
    if not readme.exists():
        readme.write_text(
            "# Paper Collection\n\n"
            "Verified source papers, primary artifacts, and reproduction target claims managed by `research-papers`.\n"
            "Every entry in `catalog.json` and `references.bib` is fetched programmatically and checksummed.\n"
        )
    return cat_path


def load_catalog(papers_dir: Path) -> dict:
    cat_path = papers_dir.resolve() / "catalog.json"
    if not cat_path.is_file():
        raise PaperError(f"no paper catalog at {cat_path}; run 'research-papers init' first")
    data = json.loads(cat_path.read_text())
    if data.get("version") != CATALOG_VERSION or not isinstance(data.get("papers"), list):
        raise PaperError(f"{cat_path}: invalid catalog schema")
    return data


def save_catalog(papers_dir: Path, catalog: dict) -> None:
    papers_dir = papers_dir.resolve()
    catalog["papers"] = sorted(catalog["papers"], key=lambda p: p["id"])
    (papers_dir / "catalog.json").write_text(json.dumps(catalog, indent=2, sort_keys=False) + "\n")
    bib_blocks = ["% Generated by research-papers from catalog.json. Do not hand-edit."]
    for p in catalog["papers"]:
        if p.get("bibtex"):
            bib_blocks.append(p["bibtex"].strip())
    (papers_dir / "references.bib").write_text("\n\n".join(bib_blocks) + "\n")


def stage_artifact(
    paper_dir: Path,
    label: str,
    source: str,
    expected_sha256: str | None = None,
    expected_md5: str | None = None,
) -> dict:
    if not SLUG_RE.match(label):
        raise PaperError(f"invalid artifact label {label!r}")
    paper_dir.mkdir(parents=True, exist_ok=True)
    if source.startswith(("http://", "https://")):
        parsed = urllib.parse.urlsplit(source)
        ext = Path(parsed.path).suffix or ".bin"
        dest_name = label if Path(label).suffix else f"{label}{ext}"
        dest = paper_dir / dest_name
        data = _http_get(source, accept="*/*", timeout=60)
        dest.write_bytes(data)
        origin = source
    else:
        src_path = Path(source).expanduser().resolve()
        if not src_path.is_file():
            raise PaperError(f"artifact file not found: {source}")
        ext = src_path.suffix
        dest_name = label if Path(label).suffix else f"{label}{ext}"
        dest = paper_dir / dest_name
        if src_path != dest.resolve():
            shutil.copy2(src_path, dest)
        origin = src_path.name

    hashes = file_hashes(dest)
    if expected_sha256 and hashes["sha256"] != expected_sha256.lower():
        dest.unlink(missing_ok=True)
        raise PaperError(
            f"SHA-256 mismatch for {label}: expected {expected_sha256.lower()}, got {hashes['sha256']}"
        )
    if expected_md5 and hashes["md5"] != expected_md5.lower():
        dest.unlink(missing_ok=True)
        raise PaperError(f"MD5 mismatch for {label}: expected {expected_md5.lower()}, got {hashes['md5']}")
    return {
        "label": label,
        "path": f"{paper_dir.name}/{dest.name}",
        "bytes": hashes["bytes"],
        "sha256": hashes["sha256"],
        "md5": hashes["md5"],
        "source": origin,
    }


def add_paper(
    papers_dir: Path,
    *,
    doi: str | None = None,
    arxiv_id: str | None = None,
    manifest: dict | None = None,
    paper_id: str | None = None,
    artifacts: dict[str, str] | None = None,
    expected_sha256: dict[str, str] | None = None,
    expected_md5: dict[str, str] | None = None,
) -> dict:
    papers_dir = papers_dir.resolve()
    init_collection(papers_dir)
    catalog = load_catalog(papers_dir)

    if manifest is not None:
        meta = dict(manifest)
        for req in ("title", "authors", "year", "bibtex"):
            if not meta.get(req):
                raise PaperError(f"manifest missing required field {req!r}")
        meta.setdefault("identifiers", {})
        if not meta["identifiers"]:
            raise PaperError("manifest requires at least one identifier (doi, arxiv, or local_id)")
        meta.setdefault("verified_sources", ["local_manifest"])
        meta.setdefault("venue", "")
    elif doi:
        meta = fetch_crossref(doi)
        s2 = check_semantic_scholar(f"DOI:{meta['identifiers']['doi']}")
        if s2 and s2.get("paperId"):
            meta["identifiers"]["s2_paper_id"] = s2["paperId"]
            meta["verified_sources"].append("semantic_scholar")
    elif arxiv_id:
        meta = fetch_arxiv(arxiv_id)
        s2 = check_semantic_scholar(f"ARXIV:{meta['identifiers']['arxiv']}")
        if s2 and s2.get("paperId"):
            meta["identifiers"]["s2_paper_id"] = s2["paperId"]
            meta["verified_sources"].append("semantic_scholar")
    else:
        raise PaperError("specify --doi, --arxiv, or --from-json")

    pid = paper_id or meta.get("id") or make_slug(meta["authors"], meta["year"], meta["title"])
    if not SLUG_RE.match(pid):
        raise PaperError(f"paper id {pid!r} must match {SLUG_RE.pattern}")

    bib_key, bibtex = rewrite_bibtex_key(meta["bibtex"], pid)
    pdir = papers_dir / pid
    pdir.mkdir(parents=True, exist_ok=True)

    existing = next((p for p in catalog["papers"] if p["id"] == pid), None)
    staged_files: list[dict] = list(existing.get("files", [])) if existing else []
    claims_target: list[dict] = list(meta.get("claims_target") or (existing.get("claims_target", []) if existing else []))

    for label, src in sorted((artifacts or {}).items()):
        entry = stage_artifact(
            pdir,
            label,
            src,
            expected_sha256=(expected_sha256 or {}).get(label),
            expected_md5=(expected_md5 or {}).get(label),
        )
        staged_files = [f for f in staged_files if f["label"] != label] + [entry]

    record = {
        "id": pid,
        "title": meta["title"],
        "authors": list(meta["authors"]),
        "year": int(meta["year"]) if meta.get("year") is not None else None,
        "venue": meta.get("venue", ""),
        "identifiers": meta["identifiers"],
        "verified_sources": sorted(set(meta["verified_sources"])),
        "bibtex_key": bib_key,
        "bibtex": bibtex,
        "added_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "files": sorted(staged_files, key=lambda f: f["label"]),
        "claims_target": claims_target,
    }
    (pdir / "paper.json").write_text(json.dumps(record, indent=2) + "\n")
    catalog["papers"] = [p for p in catalog["papers"] if p["id"] != pid] + [record]
    save_catalog(papers_dir, catalog)
    return record


def add_target_claim(
    papers_dir: Path,
    paper_id: str,
    *,
    claim_id: str,
    metric: str,
    unit: str,
    published_value: float,
    tolerance: float | None = None,
    source_location: str = "",
    description: str = "",
) -> dict:
    if not math.isfinite(published_value):
        raise PaperError("published_value must be finite")
    if tolerance is not None and (not math.isfinite(tolerance) or tolerance < 0):
        raise PaperError("tolerance must be non-negative and finite")
    catalog = load_catalog(papers_dir)
    paper = next((p for p in catalog["papers"] if p["id"] == paper_id), None)
    if paper is None:
        raise PaperError(f"paper {paper_id!r} not found in catalog")
    claim = {
        "claim_id": claim_id,
        "metric": metric,
        "unit": unit,
        "published_value": float(published_value),
        "tolerance": float(tolerance) if tolerance is not None else None,
        "source_location": source_location,
        "description": description,
    }
    claims = [c for c in paper.get("claims_target", []) if c["claim_id"] != claim_id] + [claim]
    paper["claims_target"] = sorted(claims, key=lambda c: c["claim_id"])
    (papers_dir.resolve() / paper_id / "paper.json").write_text(json.dumps(paper, indent=2) + "\n")
    save_catalog(papers_dir, catalog)
    return claim


def verify_collection(papers_dir: Path) -> list[str]:
    papers_dir = papers_dir.resolve()
    errors: list[str] = []
    try:
        catalog = load_catalog(papers_dir)
    except PaperError as exc:
        return [str(exc)]

    seen_ids: set[str] = set()
    for p in catalog["papers"]:
        pid = p.get("id", "<missing>")
        if pid in seen_ids:
            errors.append(f"{pid}: duplicate paper id in catalog.json")
        seen_ids.add(pid)
        if not p.get("identifiers"):
            errors.append(f"{pid}: missing primary identifiers")
        if not p.get("verified_sources"):
            errors.append(f"{pid}: missing verified_sources")
        bib = p.get("bibtex", "")
        if not bib or "PLACEHOLDER_" in bib or "CITATION NEEDED" in bib:
            errors.append(f"{pid}: unverified or placeholder BibTeX")
        pjson = papers_dir / pid / "paper.json"
        if not pjson.is_file():
            errors.append(f"{pid}: missing {pid}/paper.json")
        for f in p.get("files", []):
            fpath = papers_dir / f["path"]
            if not fpath.is_file():
                errors.append(f"{pid}: missing staged file {f['path']}")
                continue
            actual = file_hashes(fpath)
            if actual["sha256"] != f.get("sha256"):
                errors.append(f"{pid}: SHA-256 mismatch on {f['path']} (expected {f.get('sha256')}, got {actual['sha256']})")
            if f.get("md5") and actual["md5"] != f.get("md5"):
                errors.append(f"{pid}: MD5 mismatch on {f['path']}")
        for c in p.get("claims_target", []):
            val = c.get("published_value")
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
                errors.append(f"{pid}: claim {c.get('claim_id')} has non-finite published_value")

    bib_path = papers_dir / "references.bib"
    if not bib_path.is_file():
        errors.append("missing references.bib")
    else:
        btxt = bib_path.read_text()
        if "PLACEHOLDER_" in btxt or "[CITATION NEEDED]" in btxt:
            errors.append("references.bib contains unverified citation placeholders")
    return errors
