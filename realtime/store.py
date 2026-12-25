"""Everything the service was told and decided, in one SQLite file.

A message is written here before it changes the running totals. After a restart
the totals are rebuilt by going through the messages again.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

SCHEMA = """
create table if not exists about (start_id text not null);
create table if not exists messages (
    seq integer primary key,
    kind text not null check (kind in ('payment', 'outcome', 'fraud')),
    txn_id text not null,
    body text not null,       -- the message as received
    decision text,            -- the four columns below are for payments only
    score real,
    result text,              -- the answer that was sent
    inputs text,              -- the 25 inputs, so other limits or rules can be tried later
    unique (kind, txn_id)
);
"""


class Store:
    def __init__(self, path: Path | str, start_id: str) -> None:
        self._db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        # Safe if the program stops. A power cut could lose the last few messages.
        self._db.execute("pragma journal_mode = wal")
        self._db.execute("pragma synchronous = normal")
        self._db.executescript(SCHEMA)
        known = self._db.execute("select start_id from about").fetchone()
        if known is None:
            self._db.execute("insert into about values (?)", [start_id])
        elif known[0] != start_id:
            raise ValueError(f"{path} belongs to other starting totals; serve with --fresh to start again")

    def find(self, kind: str, txn_id: str) -> tuple[str, dict | None] | None:
        """The body, and the answer if it was a payment."""
        found = self._db.execute(
            "select body, result from messages where kind = ? and txn_id = ?", [kind, txn_id]).fetchone()
        return found and (found[0], json.loads(found[1]) if found[1] else None)

    def add(self, kind: str, txn_id: str, body: str, result: dict | None = None,
            inputs: dict | None = None) -> None:
        r = result or {}
        self._db.execute(
            "insert into messages (kind, txn_id, body, decision, score, result, inputs) values (?,?,?,?,?,?,?)",
            [kind, txn_id, body, r.get("decision"), r.get("score"),
             json.dumps(result) if result else None, json.dumps(inputs) if inputs else None])

    def history(self):
        """Every message in the order it was handled."""
        yield from self._db.execute("select kind, txn_id, body from messages order by seq")

    def close(self) -> None:
        self._db.close()
