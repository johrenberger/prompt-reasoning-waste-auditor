"""Signed, context-bound activation of reviewed registry evidence."""

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from registry.evidence import Evidence, EvidenceStore
from registry.policy import Policy


@dataclass(frozen=True)
class Context:
    baseline_sha256: str
    inventory_sha256: str
    policy_sha256: str

    def matches(self, evidence: Evidence) -> bool:
        return self == Context(evidence.baseline_sha256, evidence.inventory_sha256, evidence.policy_sha256)


def _valid_generation(previous_generation):
    if type(previous_generation) is not int or not 0 <= previous_generation < 2**63 - 1:
        raise ValueError("invalid previous registry generation")


def deactivation_payload(instruction_id: str, *, previous_generation: int) -> bytes:
    """Bytes the reviewer signs to return an instruction to baseline."""
    _valid_generation(previous_generation)
    return json.dumps(
        ["utility-registry-deactivation-v1", instruction_id, previous_generation],
        separators=(",", ":"),
    ).encode("utf-8")


def approval_payload(
    evidence_sha256: str, *, previous_generation: int, rollback_to: int | None = None,
) -> bytes:
    """Bytes the independent reviewer signs after validating held-out evidence."""
    _valid_generation(previous_generation)
    if rollback_to is None:
        fields = ["utility-registry-promotion-v1", evidence_sha256, previous_generation]
    else:
        if type(rollback_to) is not int or not 0 < rollback_to < previous_generation:
            raise ValueError("rollback target must precede the current generation")
        fields = ["utility-registry-rollback-v1", evidence_sha256, previous_generation, rollback_to]
    return json.dumps(fields, separators=(",", ":")).encode("utf-8")


class PromotionRegistry:
    """Persist approved decisions using a supervisor-provisioned review key."""

    def __init__(self, path: Path, *, trusted_key: bytes):
        self._key = Ed25519PublicKey.from_public_bytes(trusted_key)
        self._path = path.resolve()
        self._evidence = EvidenceStore(self._path)
        with closing(sqlite3.connect(self._path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "CREATE TABLE IF NOT EXISTS utility_promotion ("
                "instruction_id TEXT NOT NULL, generation INTEGER NOT NULL, "
                "evidence_sha256 TEXT NOT NULL, signature BLOB NOT NULL, rollback_to INTEGER, "
                "PRIMARY KEY (instruction_id, generation))"
            )
            columns = {row[1] for row in db.execute("PRAGMA table_info(utility_promotion)")}
            if "rollback_to" not in columns:
                db.execute("ALTER TABLE utility_promotion ADD COLUMN rollback_to INTEGER")

    @staticmethod
    def _latest(db, instruction_id):
        return db.execute(
            "SELECT generation, evidence_sha256, signature, rollback_to FROM utility_promotion "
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
        return self._append(evidence_sha256, context, previous_generation, signature, rollback_to=None)

    def rollback(
        self, evidence_sha256: str, *, context: Context, previous_generation: int,
        rollback_to: int, signature: bytes,
    ) -> int:
        """Restore a prior approved decision by appending a signed generation."""
        if rollback_to is None:
            raise ValueError("rollback target required")
        return self._append(evidence_sha256, context, previous_generation, signature, rollback_to)

    def deactivate(self, instruction_id: str, *, previous_generation: int, signature: bytes) -> int:
        """Return to baseline with an independently signed, append-only decision."""
        self._key.verify(signature, deactivation_payload(instruction_id, previous_generation=previous_generation))
        with closing(sqlite3.connect(self._path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            generation = self._require_current(db, instruction_id, previous_generation)
            if not generation:
                raise ValueError("instruction has no prior registry decision")
            self._insert(db, instruction_id, generation + 1, "", signature, 0)
        return generation + 1

    def _require_current(self, db, instruction_id, previous_generation):
        latest = self._latest(db, instruction_id)
        generation = latest[0] if latest else 0
        if generation != previous_generation:
            raise ValueError("registry generation changed")
        return generation

    @staticmethod
    def _insert(db, instruction_id, generation, evidence_sha256, signature, rollback_to):
        db.execute(
            "INSERT INTO utility_promotion "
            "(instruction_id, generation, evidence_sha256, signature, rollback_to) VALUES (?, ?, ?, ?, ?)",
            (instruction_id, generation, evidence_sha256, signature, rollback_to),
        )

    def _append(self, evidence_sha256, context, previous_generation, signature, rollback_to):
        self._key.verify(signature, approval_payload(
            evidence_sha256, previous_generation=previous_generation, rollback_to=rollback_to,
        ))
        evidence = self._evidence.get(evidence_sha256)
        if evidence is None or type(context) is not Context or not context.matches(evidence):
            raise ValueError("evidence missing or stale for the current registry context")
        with closing(sqlite3.connect(self._path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            generation = self._require_current(db, evidence.instruction_id, previous_generation)
            if rollback_to is not None:
                historical = db.execute(
                    "SELECT generation, evidence_sha256, signature, rollback_to FROM utility_promotion "
                    "WHERE instruction_id = ? AND generation = ?",
                    (evidence.instruction_id, rollback_to),
                ).fetchone()
                if historical is None or historical[1] != evidence_sha256:
                    raise ValueError("rollback target does not match prior approved evidence")
                self._verify(historical, evidence.instruction_id)
            self._insert(db, evidence.instruction_id, generation + 1, evidence_sha256, signature, rollback_to)
        return generation + 1

    def _verify(self, row, instruction_id):
        generation, identity, signature, rollback_to = row
        if rollback_to == 0:
            if identity != "":
                raise ValueError("invalid stored deactivation")
            self._key.verify(signature, deactivation_payload(instruction_id, previous_generation=generation - 1))
            return None
        self._key.verify(signature, approval_payload(
            identity, previous_generation=generation - 1, rollback_to=rollback_to,
        ))
        return identity

    def active(
        self, instruction_id: str, *, context: Context, policy: Policy,
        model_id: str, task_tags: frozenset[str],
    ) -> Evidence | None:
        """Read approved evidence when its current policy allows this run."""
        if type(context) is not Context:
            raise ValueError("current registry context required")
        if type(policy) is not Policy or policy.sha256 != context.policy_sha256:
            return None
        if not policy.allows(model_id, task_tags):
            return None
        with closing(sqlite3.connect(self._path)) as db:
            row = self._latest(db, instruction_id)
        if row is None:
            return None
        identity = self._verify(row, instruction_id)
        if identity is None:
            return None
        evidence = self._evidence.get(identity)
        if evidence is None or evidence.instruction_id != instruction_id:
            raise ValueError("stored promotion does not bind to its evidence")
        return evidence if context.matches(evidence) else None
