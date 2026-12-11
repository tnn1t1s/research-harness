"""Generated README blocks: node index tables and Mermaid lineage graph."""

from __future__ import annotations

from .schema import EDGES


def cell(s: str) -> str:
    return s.replace("|", "\\|")


def table(nodes: dict) -> str:
    rows = []
    for t, head in (
        ("experiment", "Experiments"),
        ("finding", "Findings"),
        ("question", "Questions"),
        ("artifact", "Artifacts"),
    ):
        items = sorted((m for m in nodes.values() if m["type"] == t), key=lambda m: (m["date"], m["id"]))
        if t == "artifact" and not items:
            continue
        rows.append(f"### {head} ({len(items)})\n")
        if t == "experiment":
            rows.append("| id | date | status | runs | result |")
            rows.append("|---|---|---|---|---|")
            for m in items:
                rows.append(
                    f"| [{m['id']}](nodes/{m['id']}.md) | {m['date']} | {m['status']} | "
                    f"{', '.join(m['runs'])} | {cell(m['result'])} |"
                )
        elif t == "artifact":
            rows.append("| id | kind | status | describes | result |")
            rows.append("|---|---|---|---|---|")
            for m in items:
                rows.append(
                    f"| [{m['id']}](nodes/{m['id']}.md) | {m['kind']} | {m['status']} | "
                    f"{', '.join(m['describes'])} | {cell(m['result'])} |"
                )
        else:
            col = "kind" if t == "finding" else "decision"
            rows.append(f"| id | status | {col} | result |")
            rows.append("|---|---|---|---|")
            for m in items:
                rows.append(
                    f"| [{m['id']}](nodes/{m['id']}.md) | {m['status']} | "
                    f"{cell(m[col])} | {cell(m['result'])} |"
                )
        rows.append("")
    return "\n".join(rows).rstrip() + "\n"


def graph(nodes: dict) -> str:
    ids = sorted(nodes)
    alias = {nid: f"n{i}" for i, nid in enumerate(ids)}
    external = sorted({t for nid in ids for e in EDGES for t in nodes[nid].get(e, []) if t not in alias})
    alias.update({ref: f"x{i}" for i, ref in enumerate(external)})
    out = ["```mermaid", "graph LR"]
    for nid in ids:
        m = nodes[nid]
        shape = {
            "experiment": ("[", "]"),
            "finding": ("([", "])"),
            "question": ("{{", "}}"),
            "artifact": ("[/", "/]"),
        }[m["type"]]
        out.append(f'  {alias[nid]}{shape[0]}"{nid}"{shape[1]}:::{m["status"].replace("-", "_")}')
    for ref in external:
        out.append(f'  {alias[ref]}["{ref}"]:::external')
    for nid in ids:
        for edge in EDGES:
            for tgt in nodes[nid].get(edge, []):
                out.append(f"  {alias[nid]} -->|{edge}| {alias[tgt]}")
    out += [
        "  classDef supported fill:#d4edda,stroke:#2e7d32",
        "  classDef current fill:#d4edda,stroke:#2e7d32",
        "  classDef refuted fill:#f8d7da,stroke:#c62828",
        "  classDef dead_end fill:#e0e0e0,stroke:#616161",
        "  classDef superseded fill:#e0e0e0,stroke:#616161",
        "  classDef rejected fill:#e0e0e0,stroke:#616161",
        "  classDef inconclusive fill:#fff3cd,stroke:#f9a825",
        "  classDef open fill:#cfe2ff,stroke:#1565c0",
        "  classDef answered fill:#d4edda,stroke:#2e7d32",
        "  classDef parked fill:#e0e0e0,stroke:#616161",
    ]
    if external:
        out.append("  classDef external fill:#ffffff,stroke:#616161,stroke-dasharray:4 3")
    out.append("```")
    return "\n".join(out) + "\n"


def splice(text: str, name: str, body: str) -> str:
    begin, end = f"<!-- BEGIN GENERATED {name} -->\n", f"<!-- END GENERATED {name} -->"
    i, j = text.find(begin), text.find(end)
    if i < 0 or j < 0:
        raise SystemExit(f"README.md: missing GENERATED {name} markers")
    return text[: i + len(begin)] + body + text[j:]
