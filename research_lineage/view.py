"""Self-contained HTML view of one study's research graph.

The page has no external requests: layout is computed here, edges are inline
SVG, and node details are embedded JSON shown by a few lines of script. It opens
from disk in any browser.
"""

from __future__ import annotations

import html
import json

from .schema import EDGES

# Default: columns read left to right in the order work usually flows
# (question -> experiment -> finding -> artifact).
COLUMNS = ("question", "experiment", "finding", "artifact")
CARD_W, CARD_H = 260, 92  # px; fits a two-line title at the page's font size
COL_GAP, ROW_GAP, PAD = 90, 28, 24  # px

STATUS_COLORS = {
    "supported": ("#d4edda", "#2e7d32"),
    "current": ("#d4edda", "#2e7d32"),
    "answered": ("#d4edda", "#2e7d32"),
    "refuted": ("#f8d7da", "#c62828"),
    "inconclusive": ("#fff3cd", "#f9a825"),
    "open": ("#cfe2ff", "#1565c0"),
}
MUTED = ("#eeeeee", "#616161")


def _columns(nodes: list[dict]) -> list[str]:
    return [t for t in COLUMNS if any(n["type"] == t for n in nodes)] or [COLUMNS[0]]


def _layout(nodes: list[dict]) -> dict[str, tuple[int, int]]:
    pos: dict[str, tuple[int, int]] = {}
    for c, t in enumerate(_columns(nodes)):
        items = sorted((n for n in nodes if n["type"] == t), key=lambda n: (n["fields"].get("date", ""), n["id"]))
        for r, n in enumerate(items):
            pos[n["id"]] = (PAD + c * (CARD_W + COL_GAP), PAD + 28 + r * (CARD_H + ROW_GAP))
    return pos


def _edge_path(a: tuple[int, int], b: tuple[int, int]) -> str:
    ax, ay = a
    bx, by = b
    if ax == bx:  # same column: loop out to the right
        x1, y1, x2, y2 = ax + CARD_W, ay + CARD_H / 2, bx + CARD_W, by + CARD_H / 2
        return f"M{x1},{y1} C{x1 + 60},{y1} {x2 + 60},{y2} {x2},{y2}"
    if ax < bx:
        x1, x2 = ax + CARD_W, bx
    else:
        x1, x2 = ax, bx + CARD_W
    y1, y2 = ay + CARD_H / 2, by + CARD_H / 2
    mx = (x1 + x2) / 2
    return f"M{x1},{y1} C{mx},{y1} {mx},{y2} {x2},{y2}"


def render(exported: dict) -> str:
    nodes = exported["nodes"]
    pos = _layout(nodes)
    by_id = {n["id"]: n for n in nodes}
    cols_used = _columns(nodes)
    width = PAD * 2 + len(cols_used) * CARD_W + (len(cols_used) - 1) * COL_GAP + 60
    rows = max([sum(n["type"] == t for n in nodes) for t in COLUMNS] + [1])
    height = PAD * 2 + 28 + rows * (CARD_H + ROW_GAP)

    svg = []
    for e in exported["edges"]:
        if e["from"] not in pos or e["to"] not in pos:
            continue
        a, b = pos[e["from"]], pos[e["to"]]
        d = _edge_path(a, b)
        lx = (a[0] + b[0]) / 2 + CARD_W / 2
        ly = (a[1] + b[1]) / 2 + CARD_H / 2 - 6
        svg.append(f'<path d="{d}" class="edge" marker-end="url(#arrow)"/>')
        svg.append(f'<text x="{lx}" y="{ly}" class="elabel">{html.escape(e["edge"])}</text>')

    heads = []
    for c, t in enumerate(cols_used):
        heads.append(f'<div class="colhead" style="left:{PAD + c * (CARD_W + COL_GAP)}px;top:{PAD}px">{t}s</div>')

    cards = []
    for n in nodes:
        if n["id"] not in pos:
            continue
        x, y = pos[n["id"]]
        f = n["fields"]
        fill, stroke = STATUS_COLORS.get(f.get("status", ""), MUTED)
        short = n["id"].split("/", 1)[-1]
        cards.append(
            f'<button class="card" data-id="{html.escape(n["id"])}" '
            f'style="left:{x}px;top:{y}px;width:{CARD_W}px;height:{CARD_H}px;background:{fill};border-color:{stroke}">'
            f'<span class="cid">{html.escape(short)} · {html.escape(f.get("status", ""))}</span>'
            f'<span class="ctitle">{html.escape(f.get("title", ""))}</span></button>'
        )

    details = {}
    for n in nodes:
        f = n["fields"]
        details[n["id"]] = {
            "id": n["id"],
            "type": n["type"],
            "fields": f,
            "body": n.get("body", ""),
            "edges_out": [e for e in exported["edges"] if e["from"] == n["id"]],
            "edges_in": [e for e in exported["edges"] if e["to"] == n["id"]],
            "measurements": [m for m in exported["measurements"] if m["experiment"] == n["id"]],
        }
    data = json.dumps(details).replace("</", "<\\/")
    study = exported["study"]
    title = html.escape(f'{study.get("title") or study["id"]}: research graph')
    first = next((n["id"] for t in ("experiment", "finding", "question", "artifact") for n in nodes if n["type"] == t), "")

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>{title}</title>
<style>
body{{font:14px/1.4 -apple-system,system-ui,sans-serif;margin:0;color:#1d1d1f;display:flex;height:100vh}}
#graph{{flex:1;overflow:auto;position:relative;border-right:1px solid #ddd}}
#canvas{{position:relative;width:{width}px;height:{height}px}}
svg{{position:absolute;left:0;top:0}}
.edge{{fill:none;stroke:#888;stroke-width:1.5}}
.elabel{{font-size:11px;fill:#555;text-anchor:middle}}
.colhead{{position:absolute;font-weight:600;text-transform:capitalize;color:#555}}
.card{{position:absolute;box-sizing:border-box;border:2px solid;border-radius:8px;padding:8px 10px;text-align:left;cursor:pointer;font:inherit;display:flex;flex-direction:column;gap:4px;overflow:hidden}}
.card.sel{{outline:3px solid #1d1d1f}}
.cid{{font:12px ui-monospace,monospace;color:#333}}
.ctitle{{font-size:13px;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}}
#side{{width:380px;flex:none;overflow:auto;padding:16px 20px;box-sizing:border-box}}
#side h2{{font-size:16px;margin:0 0 4px}}
#side dt{{font-weight:600;margin-top:8px}}
#side dd{{margin:2px 0 0}}
#side pre{{white-space:pre-wrap;background:#f6f6f6;padding:8px;border-radius:6px;font-size:12px}}
table{{border-collapse:collapse;font-size:12px;margin-top:4px}}
td,th{{border:1px solid #ddd;padding:2px 6px;text-align:left}}
header{{padding:12px 16px 0;font-weight:600}}
</style></head><body>
<div id="graph"><header>{title}</header><div id="canvas">
<svg width="{width}" height="{height}"><defs><marker id="arrow" viewBox="0 0 10 10" refX="10" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0L10,5L0,10z" fill="#888"/></marker></defs>{''.join(svg)}</svg>
{''.join(heads)}{''.join(cards)}
</div></div>
<div id="side"></div>
<script>
const D={data};
const esc=s=>String(s).replace(/[&<>"]/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}})[c]);
function show(id){{
  const n=D[id]; if(!n) return;
  document.querySelectorAll('.card').forEach(c=>c.classList.toggle('sel',c.dataset.id===id));
  const f=n.fields; let h=`<h2>${{esc(id)}}</h2><div>${{esc(n.type)}} · ${{esc(f.status||'')}}</div><dl>`;
  for(const [k,v] of Object.entries(f)) h+=`<dt>${{esc(k)}}</dt><dd>${{esc(Array.isArray(v)?v.join(', '):v)}}</dd>`;
  h+='</dl>';
  const link=(e,k)=>`<li>${{esc(e.edge)}} <a href="#" data-go="${{esc(e[k])}}">${{esc(e[k])}}</a></li>`;
  if(n.edges_out.length) h+='<dt>links to</dt><ul>'+n.edges_out.map(e=>link(e,'to')).join('')+'</ul>';
  if(n.edges_in.length) h+='<dt>linked from</dt><ul>'+n.edges_in.map(e=>link(e,'from')).join('')+'</ul>';
  if(n.measurements.length){{
    const cols=['tier','metric','value','unit','condition','run'];
    h+='<dt>measurements</dt><table><tr>'+cols.map(c=>`<th>${{c}}</th>`).join('')+'</tr>'+
      n.measurements.map(m=>'<tr>'+cols.map(c=>`<td>${{esc(m[c])}}</td>`).join('')+'</tr>').join('')+'</table>';
  }}
  if(n.body.trim()) h+=`<dt>notes</dt><pre>${{esc(n.body.trim())}}</pre>`;
  document.getElementById('side').innerHTML=h;
}}
document.addEventListener('click',ev=>{{
  const c=ev.target.closest('.card'); if(c) show(c.dataset.id);
  const a=ev.target.closest('[data-go]'); if(a){{ev.preventDefault(); show(a.dataset.go);}}
}});
show({json.dumps(first)});
</script></body></html>
"""
