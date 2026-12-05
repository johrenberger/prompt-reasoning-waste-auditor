"""Independent promotion authority, freshness, and atomic decisions."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from registry.evidence import Evidence, EvidenceStore
from registry.promotion import Context, PromotionRegistry, approval_payload


EVIDENCE = Evidence("I-1", *("abcdef"[i] * 64 for i in range(6)))
CONTEXT = Context(EVIDENCE.baseline_sha256, EVIDENCE.inventory_sha256, EVIDENCE.policy_sha256)


@pytest.fixture
def registry(tmp_path):
    path = tmp_path / "registry.db"
    signer = Ed25519PrivateKey.generate()
    store = EvidenceStore(path)
    registry = PromotionRegistry(path, trusted_key=signer.public_key().public_bytes_raw())
    return path, signer, store, registry


def sign(signer, identity, generation=0):
    return signer.sign(approval_payload(identity, previous_generation=generation))


def test_only_authorized_evidence_becomes_active_after_restart(registry):
    path, signer, store, promotions = registry
    identity = store.add(EVIDENCE)
    assert promotions.active("I-1", context=CONTEXT) is None
    assert promotions.generation("I-1") == 0
    for signature in (b"", sign(Ed25519PrivateKey.generate(), identity)):
        with pytest.raises(InvalidSignature):
            promotions.promote(identity, context=CONTEXT, previous_generation=0, signature=signature)
    verified = sign(signer, identity)
    assert promotions.promote(identity, context=CONTEXT, previous_generation=0, signature=verified) == 1
    reopened = PromotionRegistry(path, trusted_key=signer.public_key().public_bytes_raw())
    assert reopened.generation("I-1") == 1
    assert reopened.active("I-1", context=CONTEXT) == EVIDENCE
    for field in ("baseline_sha256", "inventory_sha256", "policy_sha256"):
        stale = replace(CONTEXT, **{field: "0" * 64})
        assert reopened.active("I-1", context=stale) is None


def test_signature_cannot_move_to_another_candidate_or_generation(registry):
    _, signer, store, promotions = registry
    first = store.add(EVIDENCE)
    other = store.add(replace(EVIDENCE, candidate_sha256="0" * 64))
    signature = sign(signer, first)
    for identity, generation in ((other, 0), (first, 1)):
        with pytest.raises(InvalidSignature):
            promotions.promote(identity, context=CONTEXT, previous_generation=generation, signature=signature)
    assert promotions.generation("I-1") == 0


def test_even_signed_missing_or_stale_evidence_is_rejected(registry):
    _, signer, store, promotions = registry
    actual = store.add(EVIDENCE)
    missing = "0" * 64
    for identity, context in (
        (missing, CONTEXT), (actual, replace(CONTEXT, policy_sha256=missing)), (actual, None),
    ):
        with pytest.raises(ValueError, match="missing or stale"):
            promotions.promote(identity, context=context, previous_generation=0, signature=sign(signer, identity))
    with pytest.raises(ValueError, match="current registry context required"):
        promotions.active(EVIDENCE.instruction_id, context=None)


def test_concurrent_promotions_have_a_single_winner(registry):
    _, signer, store, promotions = registry
    identities = [store.add(EVIDENCE), store.add(replace(EVIDENCE, candidate_sha256="0" * 64))]

    def promote(identity):
        return promotions.promote(identity, context=CONTEXT, previous_generation=0, signature=sign(signer, identity))

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(promote, identity) for identity in identities]
    assert [future.result() for future in futures if future.exception() is None] == [1]
    assert [str(future.exception()) for future in futures if future.exception() is not None] == [
        "registry generation changed"
    ]


def test_active_read_verifies_signature_and_evidence_binding(registry):
    path, signer, store, promotions = registry
    actual = store.add(EVIDENCE)
    promotions.promote(actual, context=CONTEXT, previous_generation=0, signature=sign(signer, actual))
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE utility_promotion SET instruction_id = 'unexpected'")
    with pytest.raises(ValueError, match="does not bind"):
        promotions.active("unexpected", context=CONTEXT)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE utility_promotion SET signature = ?", (b"invalid",))
    with pytest.raises(InvalidSignature):
        promotions.active("unexpected", context=CONTEXT)


@pytest.mark.parametrize("generation", [True, -1, 2**63 - 1])
def test_invalid_generation(generation):
    with pytest.raises(ValueError, match="invalid previous registry generation"):
        approval_payload("0" * 64, previous_generation=generation)
