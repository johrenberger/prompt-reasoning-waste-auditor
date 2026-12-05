"""Signed, context-bound activation of reviewed registry evidence."""

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from registry.evidence import Evidence, EvidenceStore


@dataclass(frozen=True)
class Context:
    baseline_sha256: str
    inventory_sha256: str
    policy_sha256: str

    def matches(self, evidence: Evidence) -> bool:
        return self == Context(evidence.baseline_sha256, evidence.inventory_sha256, evidence.policy_sha256)


def approval_payload(evidence_sha256: str, *, previous_generation: int) -> bytes:
    """Bytes the independent reviewer signs after validating held-out evidence."""
    if type(previous_generation) is not int or not 0 <= previous_generation < 2**63 - 1:
        raise ValueError("invalid previous registry generation")
    return json.dumps(
        ["utility-registry-promotion-v1", evidence_sha256, previous_generation],
        separators=(",", ":"),
    ).encode("utf-8")


class PromotionRegistry:
    """Persist approved decisions using a supervisor-provisioned review key."""

    def __init__(self, path: Path, *, trusted_key: bytes):
        self._key = Ed25519PublicKey.from_public_bytes(trusted_key)
        self._path = path.resolve()
        self._evidence = EvidenceStore(self._path)
        with closing(sqlite3.connect(self._path)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS utility_promotion ("
                "instruction_id TEXT NOT NULL, generation INTEGER NOT NULL, "
                "evidence_sha256 TEXT NOT NULL, signature BLOB NOT NULL, "
                "PRIMARY KEY (instruction_id, generation))"
            )

    @staticmethod
    def _latest(db, instruction_id):
        return db.execute(
            "SELECT generation, evidence_sha256, signature FROM utility_promotion "
            "WHERE instruction_id = ? ORDER BY generation DESC LIMIT 1",
            (instruction_id,),
        ).fetchone()

    def generation(self, instruction_id: str) -> int:
        with closing(sqlite3.connect(self._path)) as db:
            row = self._latest(db, instruction_id)
        return row[0] if row else 0

    def promote(
        self, evidence_sha256: str, *, context: Context, previous_generation: int, signature: bytes,
    ) -> int:
        """Append exactly one signed decision if the current generation matches."""
        self._key.verify(signature, approval_payload(evidence_sha256, previous_generation=previous_generation))
        evidence = self._evidence.get(evidence_sha256)
        if evidence is None or type(context) is not Context or not context.matches(evidence):
            raise ValueError("evidence missing or stale for the current registry context")
        with closing(sqlite3.connect(self._path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            latest = self._latest(db, evidence.instruction_id)
            generation = latest[0] if latest else 0
            if generation != previous_generation:
                raise ValueError("registry generation changed")
            db.execute(
                "INSERT INTO utility_promotion VALUES (?, ?, ?, ?)",
                (evidence.instruction_id, generation + 1, evidence_sha256, signature),
            )
        return generation + 1

    def active(self, instruction_id: str, *, context: Context) -> Evidence | None:
        """Read the latest independently approved evidence for the current context."""
        if type(context) is not Context:
            raise ValueError("current registry context required")
        with closing(sqlite3.connect(self._path)) as db:
            row = self._latest(db, instruction_id)
        if row is None:
            return None
        generation, identity, signature = row
        self._key.verify(signature, approval_payload(identity, previous_generation=generation - 1))
        evidence = self._evidence.get(identity)
        if evidence is None or evidence.instruction_id != instruction_id:
            raise ValueError("stored promotion does not bind to its evidence")
        return evidence if context.matches(evidence) else None
