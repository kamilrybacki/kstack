"""One durable document per run, serialized writers and single-use actions."""

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from .package import decode, encode, require


class Store:
    def __init__(self, path):
        self.path = Path(path)

    def start(self, state):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, doc BLOB NOT NULL)"
            )
            db.execute("INSERT INTO runs VALUES (?,?)", (state["id"], encode(state)))

    @staticmethod
    def _read(db, run):
        row = db.execute("SELECT doc FROM runs WHERE id=?", (run,)).fetchone()
        require(row, "unknown run")
        return decode(row[0])

    def get(self, run):
        with closing(
            sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)
        ) as db:
            return self._read(db, run)

    @contextmanager
    def change(self, run):
        require(self.path.is_file(), "missing ledger")
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            state = self._read(db, run)
            yield state
            db.execute("UPDATE runs SET doc=? WHERE id=?", (encode(state), run))
