"""Metadata-aware Medios resource matching, carving, and REQUEST building."""

from __future__ import annotations

import json
from dataclasses import dataclass

LabelTuple = tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class ResourceRequest:
    name: str
    amount: float
    metadata: LabelTuple = ()


def normalize_metadata(raw) -> LabelTuple:
    if not raw:
        return ()
    if isinstance(raw, tuple):
        return tuple(sorted((str(k), str(v)) for k, v in raw))
    if isinstance(raw, dict):
        if "labels" in raw and isinstance(raw["labels"], list):
            pairs = []
            for item in raw["labels"]:
                if not isinstance(item, dict) or "key" not in item:
                    raise ValueError(f"invalid Medios metadata label entry: {item!r}")
                pairs.append((str(item["key"]), str(item.get("value", ""))))
            return tuple(sorted(pairs))
        return tuple(sorted((str(k), str(v)) for k, v in raw.items()))
    raise ValueError(f"unsupported metadata format: {raw!r}")


def to_medios_metadata(labels: LabelTuple) -> dict:
    return {"labels": [{"key": k, "value": v} for k, v in labels]}


def format_request(req: ResourceRequest) -> str:
    if not req.metadata:
        return f"{req.name}={req.amount:g}"
    meta = ",".join(f"{k}={v}" for k, v in req.metadata)
    return f"{req.name}[{meta}]={req.amount:g}"


def available_scalar(resources: list[dict], name: str, metadata: LabelTuple = ()) -> float:
    total = 0.0
    for r in resources:
        if r.get("name") != name or r.get("type") != "SCALAR":
            continue
        if normalize_metadata(r.get("metadata")) != metadata:
            continue
        total += float(r.get("scalar", {}).get("value", 0.0))
    return total


def carve_with_remaining(
    offer_resources: list[dict], requests: list[ResourceRequest]
) -> tuple[list[dict], list[dict]]:
    remaining = [
        float(r.get("scalar", {}).get("value", 0.0)) if r.get("type") == "SCALAR" else 0.0
        for r in offer_resources
    ]
    out: list[dict] = []
    for req in requests:
        left = float(req.amount)
        if left <= 0:
            continue
        for idx, r in enumerate(offer_resources):
            if left <= 1e-9:
                break
            if r.get("name") != req.name or r.get("type") != "SCALAR":
                continue
            if normalize_metadata(r.get("metadata")) != req.metadata:
                continue
            avail = remaining[idx]
            take = min(left, avail)
            if take <= 0:
                continue
            carved = json.loads(json.dumps(r))
            carved["scalar"] = {"value": take}
            out.append(carved)
            remaining[idx] = avail - take
            left -= take
        if left > 1e-9:
            raise ValueError(f"offer lacks {left:g} of {format_request(req)}")

    leftover: list[dict] = []
    for idx, r in enumerate(offer_resources):
        if r.get("type") == "SCALAR":
            if remaining[idx] > 1e-9:
                rem = json.loads(json.dumps(r))
                rem["scalar"] = {"value": remaining[idx]}
                leftover.append(rem)
        else:
            leftover.append(json.loads(json.dumps(r)))
    return out, leftover


def carve(offer_resources: list[dict], requests: list[ResourceRequest]) -> list[dict]:
    carved, _ = carve_with_remaining(offer_resources, requests)
    return carved


def build_request_resources(requests: list[ResourceRequest]) -> list[dict]:
    out: list[dict] = []
    for req in requests:
        entry: dict = {
            "name": req.name,
            "type": "SCALAR",
            "scalar": {"value": float(req.amount)},
        }
        if req.metadata:
            entry["metadata"] = to_medios_metadata(req.metadata)
        out.append(entry)
    return out


def requested_gpus(requests: list[ResourceRequest]) -> float:
    return sum(r.amount for r in requests if r.name == "gpus")
