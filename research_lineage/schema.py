"""Core domain-neutral vocabulary shared by every study's research graph."""

from __future__ import annotations

FORMAT_VERSION = 1
NOT_RECORDED = "not recorded"

TYPES = {
    "experiment": {
        "prefix": "E-",
        "required": ["id", "type", "title", "date", "status", "question", "runs", "result"],
        "status": {"supported", "refuted", "inconclusive", "dead-end", "open"},
    },
    "finding": {
        "prefix": "F-",
        "required": ["id", "type", "title", "date", "status", "kind", "scope", "result"],
        "status": {"current", "superseded", "rejected"},
    },
    "question": {
        "prefix": "Q-",
        "required": ["id", "type", "title", "date", "status", "decision", "result"],
        "status": {"open", "answered", "parked"},
    },
    "artifact": {
        "prefix": "A-",
        "required": ["id", "type", "title", "date", "status", "kind", "describes", "result"],
        "status": {"current", "superseded"},
    },
}

ARTIFACT_KINDS = {
    "candidate": ["## Design", "## Results"],
    "analysis": [],
    "report": [],
}

KINDS = {"invariant", "observation", "hypothesis", "heuristic", "parameter", "default"}

EDGES = {
    "builds_on": ({"experiment", "finding"}, {"experiment", "finding"}),
    "motivated_by": ({"experiment", "question"}, {"question", "finding", "experiment"}),
    "supports": ({"experiment"}, {"finding"}),
    "refutes": ({"experiment"}, {"finding"}),
    "supersedes": ({"experiment", "finding", "artifact"}, {"experiment", "finding", "artifact"}),
    "raises": ({"experiment", "finding"}, {"question"}),
    "describes": ({"artifact"}, {"experiment", "finding", "question"}),
}

ATTRIBUTION = [
    "idea_source",
    "idea_author_model",
    "idea_author_reasoning",
    "idea_attribution_source",
    "search_model",
    "exploration_model",
    "exploration_reasoning",
    "exploration_authorization",
]

PREDICTION = ["prediction"]
ARTIFACT_FILES = ["files"]
CORE_LISTS = {"runs", "files"} | set(EDGES)

# Domain-neutral 8-column measurement table:
# suite      benchmark or reference suite ID
# dataset    split, stratum, or sub-task
# tier       compute or method tier (e.g. published_reference, reproduced, zero_shot, fine_tuned)
# metric     metric identifier (e.g. mse, log_loss, accuracy, map50, gpu_hours)
# value      finite float (negative values allowed)
# unit       explicit unit (e.g. ratio, nats, ms, gpu_hours, usd)
# condition  model/parameter/hardware configuration summary
# run        run ID listed in the experiment's `runs:` field
MEASUREMENT_COLUMNS = ["suite", "dataset", "tier", "metric", "value", "unit", "condition", "run"]

STUDY_ID_RE = r"^[a-z][a-z0-9-]{0,31}$"
