"""Portable export: one JSON document per study, ready for archiving or hosted research-graph sync."""

from __future__ import annotations

from .schema import EDGES, FORMAT_VERSION


def qualify(study, ref: str) -> str:
    return ref if "/" in ref else f"{study.id}/{ref}"


def export(study) -> dict:
    nodes, edges = [], []
    for nid in sorted(study.nodes):
        meta = study.nodes[nid]
        fields = {k: v for k, v in meta.items() if k not in EDGES and k not in ("id", "type")}
        nodes.append({"id": qualify(study, nid), "type": meta["type"], "fields": fields, "body": study.bodies[nid]})
        for e in EDGES:
            for tgt in meta.get(e, []):
                edges.append({"from": qualify(study, nid), "edge": e, "to": qualify(study, tgt)})
    measurements = [
        {"experiment": qualify(study, nid), **row}
        for nid in sorted(study.measurements)
        for row in study.measurements[nid]
    ]
    study_meta = {"id": study.id, "title": study.title}
    if study.primary_metric:
        study_meta["primary_metric"] = study.primary_metric
    if study.primary_unit:
        study_meta["primary_unit"] = study.primary_unit
    return {
        "format": "research-harness-graph",
        "version": FORMAT_VERSION,
        "study": study_meta,
        "nodes": nodes,
        "edges": edges,
        "measurements": measurements,
    }
