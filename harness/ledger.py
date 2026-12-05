"""Durable, append-only attempt reservations and cost receipts."""

import json
import re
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


@dataclass(frozen=True)
class Evaluation:
    verified_success: bool
    critical_violation: bool

    def __post_init__(self):
        if type(self.verified_success) is not bool or type(self.critical_violation) is not bool:
            raise ValueError("evaluation flags must be boolean")


@dataclass(frozen=True)
class Assessment:
    status: str
    evaluation: Evaluation | None = None

    def __post_init__(self):
        if self.status == "evaluated":
            if type(self.evaluation) is not Evaluation:
                raise ValueError("evaluated assessment requires evaluation flags")
        elif self.status not in ("provider_failed", "over_ceiling", "evaluation_failed") or self.evaluation is not None:
            raise ValueError("invalid assessment status or flags")


class AttemptLedger:
    """Record attempts in a database in a supervisor-controlled directory.

    The caller must reserve before dispatch and reconcile pending attempts
    against authoritative final costs. Opening or resuming a ledger grants
    no authority to dispatch.
    """

    def __init__(
        self, path: Path, attempts: tuple[Attempt, ...], *, budget: Budget,
        manifest_sha256: str | None = None,
    ):
        if manifest_sha256 is not None and (
            type(manifest_sha256) is not str or not re.fullmatch("[0-9a-f]{64}", manifest_sha256)
        ):
            raise ValueError("invalid execution manifest digest")
        self._manifest_sha256 = manifest_sha256
        self._reserved_cost_micros = preflight(attempts, budget=budget)
        self._path = path.resolve()
        self._attempts = attempts
        self._ordinals = {attempt: ordinal for ordinal, attempt in enumerate(attempts)}
        manifest_parts = [asdict(budget), [asdict(attempt) for attempt in attempts]]
        if manifest_sha256 is not None:
            manifest_parts.append(manifest_sha256)
        manifest = json.dumps(manifest_parts)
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
            db.execute(
                "CREATE TABLE IF NOT EXISTS assessment "
                "(ordinal INTEGER PRIMARY KEY REFERENCES receipt, payload TEXT NOT NULL)"
            )
            db.execute("INSERT OR IGNORE INTO plan VALUES (1, ?)", (manifest,))
            if db.execute("SELECT manifest FROM plan WHERE id = 1").fetchone() != (manifest,):
                raise ValueError("ledger belongs to a different plan or budget")

    @property
    def reserved_cost_micros(self):
        return self._reserved_cost_micros

    @property
    def run_ids(self):
        return frozenset(attempt.run_id for attempt in self._attempts)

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

    def reserve_next(self, *, manifest_sha256: str | None = None):
        """Reserve the next attempt once, including its entire preflight cap."""
        if manifest_sha256 != self._manifest_sha256:
            raise ValueError("reservation does not match the frozen execution manifest")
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


    def record_assessment(self, receipt: Receipt, assessment: Assessment):
        """Append an assessment for a recorded final cost. Identical retries are safe."""
        ordinal = self._ordinals.get(receipt.attempt)
        payload = json.dumps(asdict(assessment))
        with self._transaction() as db:
            cost = db.execute("SELECT cost FROM receipt WHERE ordinal = ?", (ordinal,)).fetchone()
            if cost != (str(receipt.cost_micros),):
                raise ValueError("assessment requires a matching final cost receipt")
            if receipt.over_ceiling != (assessment.status == "over_ceiling"):
                raise ValueError("assessment must reflect any cost ceiling breach")
            db.execute("INSERT OR IGNORE INTO assessment VALUES (?, ?)", (ordinal, payload))
            prior = db.execute("SELECT payload FROM assessment WHERE ordinal = ?", (ordinal,)).fetchone()
            if prior != (payload,):
                raise ValueError("attempt assessment is already recorded")

    def assessments(self):
        """Return recorded assessments in plan order. Missing entries are unresolved."""
        with self._transaction() as db:
            entries = []
            for ordinal, cost, payload in db.execute(
                "SELECT ordinal, cost, payload FROM assessment JOIN receipt USING (ordinal) ORDER BY ordinal"
            ):
                value = json.loads(payload)
                flags = value["evaluation"]
                evaluation = Evaluation(**flags) if flags is not None else None
                entries.append((Receipt(self._attempts[ordinal], int(cost)), Assessment(value["status"], evaluation)))
            return tuple(entries)
