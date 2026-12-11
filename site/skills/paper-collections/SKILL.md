---
name: paper-collections
description: Build and verify hallucination-free local paper collections, BibTeX bibliographies, checksummed primary artifacts (PDF, XML, weights), and published numerical target claims using research-papers. Use whenever searching literature, adding citations, or extracting target numbers from a paper to reproduce.
---

# Paper Collections & Verified Citations

Never generate BibTeX entries, DOIs, or published benchmark numbers from model memory. Every paper in a study workspace enters through `research papers`, which verifies metadata against CrossRef, arXiv, and Semantic Scholar, writes deterministic BibTeX, hashes staged primary files, and tracks target claims.

## Directory Layout

```text
papers/
├── catalog.json          # Machine-readable registry of verified papers, file hashes, and target claims
├── references.bib        # Deterministically generated BibTeX (never hand-edited)
├── README.md
└── <paper-id>/
    ├── paper.json        # Per-paper record
    ├── article.pdf       # Optional cached open-access PDF or JATS XML (SHA-256 + MD5 checked)
    └── weights.bin       # Optional small reference artifact or metadata manifest
```

## Core Workflow

### 1. Initialize the collection

```sh
research papers init --dir papers
```

### 2. Search candidate literature

```sh
research papers search "automated camera trap insect detection deep learning" --limit 5
```

### 3. Add a verified paper (with optional primary files)

By DOI (queries CrossRef + DOI BibTeX content negotiation + Semantic Scholar):

```sh
research papers add --doi 10.1371/journal.pstr.0000051 --id bjerge2023-floral
```

By arXiv ID (queries arXiv Atom API + Semantic Scholar):

```sh
research papers add --arxiv 2407.28005 --id mahfoud2026-hier
```

To stage and checksum primary files alongside the paper (such as an open-access JATS XML file, supplementary CSV, or checkpoint):

```sh
research papers add \
  --doi 10.1371/journal.pstr.0000051 \
  --id bjerge2023-floral \
  --file article_xml=/path/to/article.xml \
  --sha256 article_xml=<expected-64-hex>
```

For synthetic or internal reference baselines (e.g., offline tutorials), pass `--from-json manifest.json` containing `title`, `authors`, `year`, `identifiers`, and `bibtex`.

### 4. Record exact published target claims before writing code

Read the primary PDF, XML, or published table and record each numerical target you intend to reproduce:

```sh
research papers claim bjerge2023-floral \
  --claim-id table2-model10-map50 \
  --metric map50 \
  --unit ratio \
  --value 0.944 \
  --tolerance 0.010 \
  --source "Table 2, Model 10 validation row" \
  --description "9-species validation mAP@0.5 at authors' NMS IoU"
```

### 5. Verify collection integrity

Before committing `papers/` or compiling a report, run:

```sh
research papers verify --dir papers
```

`verify` fails closed if any file is missing, any SHA-256 or MD5 checksum drifted, any entry lacks verified identifiers, or `references.bib` contains `[CITATION NEEDED]` or `PLACEHOLDER_` tokens.
