"""Durable, append-only attempt reservations and cost receipts."""

import json
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path

from harness.plan import Attempt, Budget, preflight


@dataclass(frozen=True)
class Receipt:
    attempt: Attempt
    cost_micros: int

    @property
    def over_ceiling(self):
        return self.cost_micros > self.attempt.max_cost_micros


class AttemptLedger:
    """Record attempts in a database in a supervisor-controlled directory.

    The caller must reserve before dispatch and reconcile pending attempts
    against authoritative final costs. Opening or resuming a ledger grants
    no authority to dispatch.
    """

    def __init__(self, path: Path, attempts: tuple[Attempt, ...], *, budget: Budget):
        self._reserved_cost_micros = preflight(attempts, budget=budget)
        self._path = path.resolve()
        self._attempts = attempts
        manifest = json.dumps([asdict(budget), [asdict(attempt) for attempt in attempts]])
        with self._transaction() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS plan "
                "(id INTEGER PRIMARY KEY CHECK (id = 1), manifest TEXT NOT NULL)"
            )
            db.execute("CREATE TABLE IF NOT EXISTS reservation (ordinal INTEGER PRIMARY KEY)")
            db.execute(
                "CREATE TABLE IF NOT EXISTS receipt "
                "(ordinal INTEGER PRIMARY KEY REFERENCES reservation, cost TEXT NOT NULL, "
                "over_ceiling INTEGER NOT NULL)"
            )
            db.execute("INSERT OR IGNORE INTO plan VALUES (1, ?)", (manifest,))
            if db.execute("SELECT manifest FROM plan WHERE id = 1").fetchone() != (manifest,):
                raise ValueError("ledger belongs to a different plan or budget")

    @property
    def reserved_cost_micros(self):
        return self._reserved_cost_micros

    @contextmanager
    def _transaction(self):
        with closing(sqlite3.connect(self._path)) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("BEGIN IMMEDIATE")
            yield db

    @staticmethod
    def _pending_ordinal(db):
        row = db.execute(
            "SELECT ordinal FROM reservation WHERE ordinal NOT IN (SELECT ordinal FROM receipt)"
        ).fetchone()
        return row[0] if row is not None else None

    def pending_attempt(self):
        with self._transaction() as db:
            ordinal = self._pending_ordinal(db)
            return self._attempts[ordinal] if ordinal is not None else None

    def reserve_next(self):
        """Reserve the next attempt once, including its entire preflight cap."""
        with self._transaction() as db:
            if self._pending_ordinal(db) is not None:
                raise ValueError("reconcile the outstanding reservation before dispatch")
            if db.execute("SELECT 1 FROM receipt WHERE over_ceiling LIMIT 1").fetchone():
                raise ValueError("an attempt exceeded its reserved ceiling")
            ordinal = db.execute("SELECT COALESCE(MAX(ordinal) + 1, 0) FROM reservation").fetchone()[0]
            if ordinal == len(self._attempts):
                return None
            db.execute("INSERT INTO reservation VALUES (?)", (ordinal,))
            return self._attempts[ordinal]

    def record_cost(self, attempt: Attempt, *, cost_micros: int):
        """Append the actual cost, including any ceiling breach."""
        if type(cost_micros) is not int or cost_micros < 0:
            raise ValueError("final cost must be a nonnegative integer")
        with self._transaction() as db:
            ordinal = self._pending_ordinal(db)
            if ordinal is None or self._attempts[ordinal] != attempt:
                raise ValueError("attempt does not match the outstanding reservation")
            receipt = Receipt(self._attempts[ordinal], cost_micros)
            # Store integer micros as text to avoid SQLite's 64-bit integer limit.
            db.execute(
                "INSERT INTO receipt VALUES (?, ?, ?)",
                (ordinal, str(cost_micros), receipt.over_ceiling),
            )
            return receipt

    def receipts(self):
        """Return all final costs in plan order, including unsuccessful attempts."""
        with self._transaction() as db:
            return tuple(
                Receipt(self._attempts[ordinal], int(cost))
                for ordinal, cost in db.execute("SELECT ordinal, cost FROM receipt ORDER BY ordinal")
            )
