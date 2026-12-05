"""Versioned, content-addressed evidence references for the utility registry."""

import hashlib
import json
import re
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class Evidence:
    """Record provenance for a candidate without granting promotion authority."""

    instruction_id: str
    baseline_sha256: str
    inventory_sha256: str
    candidate_sha256: str
    policy_sha256: str
    discovery_sha256: str
    confirmation_sha256: str

    def __post_init__(self):
        if type(self.instruction_id) is not str or not self.instruction_id.strip():
            raise ValueError("instruction ID is required")
        for name, value in asdict(self).items():
            if name.endswith("_sha256") and (
                type(value) is not str or not re.fullmatch("[0-9a-f]{64}", value)
            ):
                raise ValueError(f"{name} must be lowercase SHA-256 hex")


def _encode(evidence: Evidence) -> str:
    return json.dumps({"version": 1, "evidence": asdict(evidence)}, sort_keys=True, separators=(",", ":"))


def _digest(payload: str) -> str:
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class EvidenceStore:
    """Append and read evidence in a supervisor-controlled SQLite database."""

    def __init__(self, path: Path):
        self._path = path.resolve()
        with closing(sqlite3.connect(self._path)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS utility_evidence "
                "(digest TEXT PRIMARY KEY, payload TEXT NOT NULL)"
            )

    def add(self, evidence: Evidence) -> str:
        """Record one candidate atomically and return its content identity."""
        if type(evidence) is not Evidence:
            raise ValueError("validated evidence record required")
        payload = _encode(evidence)
        identity = _digest(payload)
        with closing(sqlite3.connect(self._path)) as db, db:
            db.execute(
                "INSERT INTO utility_evidence VALUES (?, ?) ON CONFLICT(digest) DO NOTHING",
                (identity, payload),
            )
            stored = db.execute("SELECT payload FROM utility_evidence WHERE digest = ?", (identity,)).fetchone()
            if stored != (payload,):
                raise ValueError("evidence identity conflicts with stored payload")
        return identity

    def get(self, identity: str) -> Evidence | None:
        """Return a verified stored reference, or None when it is absent."""
        with closing(sqlite3.connect(self._path)) as db:
            row = db.execute("SELECT payload FROM utility_evidence WHERE digest = ?", (identity,)).fetchone()
        if row is None:
            return None
        payload, = row
        if _digest(payload) != identity:
            raise ValueError("stored evidence digest mismatch")
        record = json.loads(payload)
        if record["version"] != 1:
            raise ValueError("unsupported evidence version")
        return Evidence(**record["evidence"])
