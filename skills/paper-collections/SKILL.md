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
research papers search "ridge regression diabetes computer age statistical inference" --limit 5
```

### 3. Add a verified paper (with optional primary files)

By DOI (queries CrossRef + DOI BibTeX content negotiation + Semantic Scholar):

```sh
research papers add --doi 10.1017/CBO9781316576533 --id efron2016-casi
```

By arXiv ID (queries arXiv Atom API + Semantic Scholar):

```sh
research papers add --arxiv 1512.03385 --id he2016-resnet
```

To stage and checksum primary files alongside the paper (such as an open-access PDF, supplementary CSV, or checkpoint):

```sh
research papers add \
  --doi 10.1017/CBO9781316576533 \
  --id efron2016-casi \
  --file data_csv=/path/to/diabetes.csv \
  --sha256 data_csv=<expected-64-hex>
```

For synthetic or internal reference baselines (e.g., offline tutorials), pass `--from-json manifest.json` containing `title`, `authors`, `year`, `identifiers`, and `bibtex`.

### 4. Record exact published target claims before writing code

Read the primary PDF, XML, or published table and record each numerical target you intend to reproduce:

```sh
research papers claim efron2016-casi \
  --claim-id t73-b01-glu \
  --metric beta_hat_0.1 \
  --unit coefficient \
  --value 86.7 \
  --tolerance 0.05 \
  --source "Table 7.3 (p.100), row glu, column beta-hat(0.1)" \
  --description "Ridge coefficient at lambda=0.1 on unit-norm scaled glu"
```

### 5. Verify collection integrity

Before committing `papers/` or compiling a report, run:

```sh
research papers verify --dir papers
```

`verify` fails closed if any file is missing, any SHA-256 or MD5 checksum drifted, any entry lacks verified identifiers, or `references.bib` contains `[CITATION NEEDED]` or `PLACEHOLDER_` tokens.
