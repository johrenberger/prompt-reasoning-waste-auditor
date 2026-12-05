"""Independent promotion authority, freshness, and atomic decisions."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from registry.evidence import Evidence, EvidenceStore
from registry.policy import Policy
from registry.promotion import Context, PromotionRegistry, approval_payload, deactivation_payload


POLICY = Policy(("model-v1",), ("reviewed",))
EVIDENCE = replace(Evidence("I-1", *("abcdef"[i] * 64 for i in range(6))), policy_sha256=POLICY.sha256)
CONTEXT = Context(EVIDENCE.baseline_sha256, EVIDENCE.inventory_sha256, EVIDENCE.policy_sha256)


@pytest.fixture
def registry(tmp_path):
    path = tmp_path / "registry.db"
    signer = Ed25519PrivateKey.generate()
    store = EvidenceStore(path)
    registry = PromotionRegistry(path, trusted_key=signer.public_key().public_bytes_raw())
    return path, signer, store, registry


def sign(signer, identity, generation=0, *, rollback_to=None):
    return signer.sign(approval_payload(identity, previous_generation=generation, rollback_to=rollback_to))


def active(registry, instruction_id, *, context=CONTEXT, **changes):
    options = dict(policy=POLICY, model_id="model-v1", task_tags=frozenset({"reviewed"}))
    return registry.active(instruction_id, context=context, **(options | changes))


def test_only_authorized_evidence_becomes_active_after_restart(registry):
    path, signer, store, promotions = registry
    identity = store.add(EVIDENCE)
    assert active(promotions, "I-1", context=CONTEXT) is None
    assert promotions.generation("I-1") == 0
    for signature in (b"", sign(Ed25519PrivateKey.generate(), identity)):
        with pytest.raises(InvalidSignature):
            promotions.promote(identity, context=CONTEXT, previous_generation=0, signature=signature)
    verified = sign(signer, identity)
    assert promotions.promote(identity, context=CONTEXT, previous_generation=0, signature=verified) == 1
    reopened = PromotionRegistry(path, trusted_key=signer.public_key().public_bytes_raw())
    assert reopened.generation("I-1") == 1
    assert active(reopened, "I-1", context=CONTEXT) == EVIDENCE
    for field in ("baseline_sha256", "inventory_sha256", "policy_sha256"):
        stale = replace(CONTEXT, **{field: "0" * 64})
        assert active(reopened, "I-1", context=stale) is None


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
        active(promotions, EVIDENCE.instruction_id, context=None)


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
        active(promotions, "unexpected", context=CONTEXT)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE utility_promotion SET signature = ?", (b"invalid",))
    with pytest.raises(InvalidSignature):
        active(promotions, "unexpected", context=CONTEXT)


@pytest.mark.parametrize("generation", [True, -1, 2**63 - 1])
def test_invalid_generation(generation):
    with pytest.raises(ValueError, match="invalid previous registry generation"):
        approval_payload("0" * 64, previous_generation=generation)


@pytest.mark.parametrize("models,tags", [
    ((), ()), (["model-v1"], ()), (("model-v1",), ("",)),
    (("model-v1", "model-v1"), ()), (("model-v1",), ("tag", "tag")),
])
def test_policy_validation(models, tags):
    with pytest.raises(ValueError):
        Policy(models, tags)


def test_policy_conditions_are_canonical_and_fail_closed(registry):
    _, signer, store, promotions = registry
    ordered = Policy(("m2", "m1"), ("b", "a"))
    assert ordered.sha256 == Policy(("m1", "m2"), ("a", "b")).sha256
    identity = store.add(EVIDENCE)
    promotions.promote(identity, context=CONTEXT, previous_generation=0, signature=sign(signer, identity))
    for changes in (
        {"policy": None}, {"policy": Policy(("model-v1",))},
        {"model_id": None}, {"model_id": "other"}, {"task_tags": ["reviewed"]},
        {"task_tags": frozenset()}, {"task_tags": frozenset({"reviewed", True})},
    ):
        assert active(promotions, EVIDENCE.instruction_id, **changes) is None
    assert active(promotions, EVIDENCE.instruction_id, task_tags=frozenset({"reviewed", "extra"})) == EVIDENCE


def test_signed_rollback_restores_history_only_under_current_context(registry):
    path, signer, store, promotions = registry
    first = store.add(EVIDENCE)
    updated = replace(EVIDENCE, candidate_sha256="0" * 64)
    second = store.add(updated)
    for generation, identity in enumerate((first, second)):
        promotions.promote(identity, context=CONTEXT, previous_generation=generation,
                           signature=sign(signer, identity, generation))
    assert active(promotions, "I-1") == updated

    with pytest.raises(InvalidSignature):
        promotions.rollback(first, context=CONTEXT, previous_generation=2, rollback_to=1,
                            signature=sign(signer, first, 2))
    with pytest.raises(ValueError, match="does not match prior approved evidence"):
        promotions.rollback(second, context=CONTEXT, previous_generation=2, rollback_to=1,
                            signature=sign(signer, second, 2, rollback_to=1))
    signature = sign(signer, first, 2, rollback_to=1)
    with pytest.raises(ValueError, match="missing or stale"):
        promotions.rollback(first, context=replace(CONTEXT, inventory_sha256="0" * 64),
                            previous_generation=2, rollback_to=1, signature=signature)
    assert promotions.rollback(first, context=CONTEXT, previous_generation=2, rollback_to=1,
                               signature=signature) == 3
    with pytest.raises(ValueError, match="registry generation changed"):
        promotions.rollback(first, context=CONTEXT, previous_generation=2, rollback_to=1, signature=signature)
    reopened = PromotionRegistry(path, trusted_key=signer.public_key().public_bytes_raw())
    assert active(reopened, "I-1") == EVIDENCE
    assert reopened.generation("I-1") == 3


@pytest.mark.parametrize("target", [True, 0, 2])
def test_invalid_rollback_target(target):
    with pytest.raises(ValueError, match="rollback target must precede"):
        approval_payload("0" * 64, previous_generation=2, rollback_to=target)


def test_missing_rollback_target(registry):
    _, _, _, promotions = registry
    with pytest.raises(ValueError, match="rollback target required"):
        promotions.rollback("0" * 64, context=CONTEXT, previous_generation=2, rollback_to=None, signature=b"")


def test_legacy_registry_migrates_in_place(tmp_path):
    path = tmp_path / "legacy.db"
    signer = Ed25519PrivateKey.generate()
    identity = EvidenceStore(path).add(EVIDENCE)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE utility_promotion (instruction_id TEXT NOT NULL, generation INTEGER NOT NULL, "
                   "evidence_sha256 TEXT NOT NULL, signature BLOB NOT NULL, PRIMARY KEY (instruction_id, generation))")
        db.execute("INSERT INTO utility_promotion VALUES (?, ?, ?, ?)", ("I-1", 1, identity, sign(signer, identity)))
    reopened = PromotionRegistry(path, trusted_key=signer.public_key().public_bytes_raw())
    assert active(reopened, "I-1") == EVIDENCE


def test_signed_deactivation_of_first_approval_persists_baseline(registry):
    path, signer, store, promotions = registry
    identity = store.add(EVIDENCE)
    empty_signature = signer.sign(deactivation_payload("I-1", previous_generation=0))
    with pytest.raises(ValueError, match="no prior registry decision"):
        promotions.deactivate("I-1", previous_generation=0, signature=empty_signature)

    promotions.promote(identity, context=CONTEXT, previous_generation=0, signature=sign(signer, identity))
    with pytest.raises(InvalidSignature):
        promotions.deactivate("I-1", previous_generation=1, signature=sign(signer, identity, 1))
    signature = signer.sign(deactivation_payload("I-1", previous_generation=1))
    assert promotions.deactivate("I-1", previous_generation=1, signature=signature) == 2
    reopened = PromotionRegistry(path, trusted_key=signer.public_key().public_bytes_raw())
    assert active(reopened, "I-1") is None
    assert reopened.generation("I-1") == 2
    assert store.get(identity) == EVIDENCE
    with pytest.raises(ValueError, match="registry generation changed"):
        reopened.deactivate("I-1", previous_generation=1, signature=signature)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE utility_promotion SET evidence_sha256 = ? WHERE generation = 2", (identity,))
    with pytest.raises(ValueError, match="invalid stored deactivation"):
        active(reopened, "I-1")
