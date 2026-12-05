"""Provenance identity and concurrent writes for the utility registry."""

import hashlib
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace

import pytest

from registry.evidence import Evidence, EvidenceStore


CANDIDATE = Evidence("I-1", *("abcdef"[i] * 64 for i in range(6)))


@pytest.mark.parametrize("changes", [
    {"instruction_id": None}, {"instruction_id": " "}, {"policy_sha256": None},
    {"policy_sha256": "a" * 63}, {"policy_sha256": "A" * 64},
])
def test_invalid_provenance(changes):
    with pytest.raises(ValueError):
        replace(CANDIDATE, **changes)


def test_round_trip_and_changed_policy_get_distinct_versions(tmp_path):
    path = tmp_path / "registry.db"
    store = EvidenceStore(path)
    assert store.get("missing") is None
    original = store.add(CANDIDATE)
    updated = replace(CANDIDATE, policy_sha256="f" * 64)
    assert store.add(updated) != original
    assert EvidenceStore(path).get(original) == CANDIDATE
    with pytest.raises(ValueError, match="validated evidence"):
        store.add({})


def test_concurrent_retry_is_idempotent(tmp_path):
    store = EvidenceStore(tmp_path / "registry.db")
    with ThreadPoolExecutor(max_workers=4) as pool:
        identities = list(pool.map(store.add, [CANDIDATE] * 8))
    assert len(set(identities)) == 1
    assert store.get(identities[0]) == CANDIDATE


def test_corrupt_record_does_not_get_replaced(tmp_path):
    path = tmp_path / "registry.db"
    store = EvidenceStore(path)
    identity = store.add(CANDIDATE)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE utility_evidence SET payload = ? WHERE digest = ?", ("invalid", identity))
    with pytest.raises(ValueError, match="conflicts with stored"):
        store.add(CANDIDATE)
    with pytest.raises(ValueError, match="stored evidence digest mismatch"):
        store.get(identity)


def test_unknown_evidence_version_fails_closed(tmp_path):
    path = tmp_path / "registry.db"
    store = EvidenceStore(path)
    payload = json.dumps({"version": 2, "evidence": {}})
    identity = hashlib.sha256(payload.encode()).hexdigest()
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("INSERT INTO utility_evidence VALUES (?, ?)", (identity, payload))
    with pytest.raises(ValueError, match="unsupported evidence version"):
        store.get(identity)
