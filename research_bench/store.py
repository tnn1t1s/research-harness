"""Durable execution state in SQLite (WAL mode)."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS experiments (
    id TEXT PRIMARY KEY,
    seq INTEGER NOT NULL,
    spec TEXT NOT NULL,
    state TEXT NOT NULL,
    created_ns INTEGER NOT NULL,
    finished_ns INTEGER,
    note TEXT
);
CREATE TABLE IF NOT EXISTS attempts (
    task_id TEXT PRIMARY KEY,
    experiment_id TEXT NOT NULL REFERENCES experiments(id),
    attempt INTEGER NOT NULL,
    node_id TEXT NOT NULL,
    node_url TEXT,
    offer_id TEXT NOT NULL,
    state TEXT NOT NULL,
    reason TEXT,
    message TEXT,
    container_id TEXT,
    executor_id TEXT,
    resources TEXT NOT NULL,
    task_info TEXT NOT NULL,
    requested_ns INTEGER NOT NULL,
    offered_ns INTEGER NOT NULL,
    launch_sent_ns INTEGER NOT NULL,
    starting_ns INTEGER,
    running_ns INTEGER,
    terminal_ns INTEGER,
    kill_sent_ns INTEGER,
    collected_ns INTEGER,
    result_dir TEXT
);
CREATE TABLE IF NOT EXISTS updates (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    uuid TEXT,
    task_id TEXT NOT NULL,
    state TEXT NOT NULL,
    received_ns INTEGER NOT NULL,
    status TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS updates_uuid ON updates(uuid) WHERE uuid IS NOT NULL;
"""

TERMINAL = frozenset(
    {
        "TASK_FINISHED",
        "TASK_FAILED",
        "TASK_KILLED",
        "TASK_ERROR",
        "TASK_LOST",
        "TASK_DROPPED",
        "TASK_GONE",
        "TASK_GONE_BY_OPERATOR",
        "TASK_UNKNOWN",
    }
)
OPEN_EXPERIMENT = ("queued", "active", "cancel_requested")


def now_ns() -> int:
    return time.time_ns()


class Store:
    def __init__(self, state_dir: Path):
        state_dir.mkdir(parents=True, exist_ok=True)
        self.dir = state_dir
        self.db = sqlite3.connect(state_dir / "state.db", isolation_level=None, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)

    def get_meta(self, key: str) -> str | None:
        row = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else None

    def set_meta(self, key: str, value: str) -> None:
        self.db.execute(
            "INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )

    def del_meta(self, key: str) -> None:
        self.db.execute("DELETE FROM meta WHERE key=?", (key,))

    def add_experiment(self, exp_id: str, spec: dict) -> None:
        seq = self.db.execute("SELECT COALESCE(MAX(seq),0)+1 FROM experiments").fetchone()[0]
        self.db.execute(
            "INSERT INTO experiments(id,seq,spec,state,created_ns) VALUES(?,?,?,?,?)",
            (exp_id, seq, json.dumps(spec), "queued", now_ns()),
        )

    def experiment(self, exp_id: str) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM experiments WHERE id=?", (exp_id,)).fetchone()

    def experiments(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM experiments ORDER BY seq").fetchall()

    def next_queued(self) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM experiments WHERE state='queued' ORDER BY seq LIMIT 1").fetchone()

    def queued_experiments(self, limit: int | None = None) -> list[sqlite3.Row]:
        if limit is None:
            return self.db.execute("SELECT * FROM experiments WHERE state='queued' ORDER BY seq").fetchall()
        return self.db.execute(
            "SELECT * FROM experiments WHERE state='queued' ORDER BY seq LIMIT ?", (limit,)
        ).fetchall()

    def open_experiments(self) -> list[sqlite3.Row]:
        q = "SELECT * FROM experiments WHERE state IN (%s) ORDER BY seq" % ",".join("?" * len(OPEN_EXPERIMENT))
        return self.db.execute(q, OPEN_EXPERIMENT).fetchall()

    def set_experiment(self, exp_id: str, state: str, note: str | None = None) -> None:
        finished = now_ns() if state not in OPEN_EXPERIMENT else None
        self.db.execute(
            "UPDATE experiments SET state=?, note=COALESCE(?,note), finished_ns=COALESCE(?,finished_ns) WHERE id=?",
            (state, note, finished, exp_id),
        )

    def request_cancel(self, exp_id: str) -> str:
        row = self.experiment(exp_id)
        if row is None:
            raise KeyError(exp_id)
        if row["state"] == "queued":
            self.set_experiment(exp_id, "cancelled", "cancelled before launch")
        elif row["state"] == "active":
            self.db.execute("UPDATE experiments SET state='cancel_requested' WHERE id=?", (exp_id,))
        return row["state"]

    def add_attempt(self, **a) -> None:
        cols = ",".join(a)
        self.db.execute(f"INSERT INTO attempts({cols}) VALUES({','.join('?' * len(a))})", tuple(a.values()))

    def attempt(self, task_id: str) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM attempts WHERE task_id=?", (task_id,)).fetchone()

    def attempts_for(self, exp_id: str) -> list[sqlite3.Row]:
        return self.db.execute(
            "SELECT * FROM attempts WHERE experiment_id=? ORDER BY attempt", (exp_id,)
        ).fetchall()

    def live_attempts(self) -> list[sqlite3.Row]:
        q = "SELECT * FROM attempts WHERE state NOT IN (%s)" % ",".join("?" * len(TERMINAL))
        return self.db.execute(q, tuple(TERMINAL)).fetchall()

    def uncollected(self) -> list[sqlite3.Row]:
        q = "SELECT * FROM attempts WHERE collected_ns IS NULL AND state IN (%s)" % ",".join("?" * len(TERMINAL))
        return self.db.execute(q, tuple(TERMINAL)).fetchall()

    def update_attempt(self, task_id: str, **fields) -> None:
        sets = ",".join(f"{k}=?" for k in fields)
        self.db.execute(f"UPDATE attempts SET {sets} WHERE task_id=?", (*fields.values(), task_id))

    def record_update(self, uuid: str | None, status: dict) -> bool:
        try:
            self.db.execute(
                "INSERT INTO updates(uuid,task_id,state,received_ns,status) VALUES(?,?,?,?,?)",
                (uuid, status["task_id"]["value"], status["state"], now_ns(), json.dumps(status)),
            )
        except sqlite3.IntegrityError:
            return False
        return True

    def updates_for(self, task_id: str) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM updates WHERE task_id=? ORDER BY seq", (task_id,)).fetchall()
