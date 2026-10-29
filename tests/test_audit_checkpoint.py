from dataclasses import replace

import pytest

from gridguard.audit_checkpoint import (
    CheckpointConfigurationError,
    CheckpointIntegrityError,
    HMACCheckpointSigner,
    InMemoryCheckpointStore,
    create_checkpoint,
    verify_checkpoint,
)


@pytest.fixture
def signer():
    return HMACCheckpointSigner(b"test-key-" + b"x" * 32)


def test_checkpoint_signature_verifies(signer):
    checkpoint = create_checkpoint(
        ledger_id="gridguard-main",
        sequence=3,
        head_hash="a" * 64,
        signer=signer,
    )

    assert verify_checkpoint(
        checkpoint,
        expected_ledger_id="gridguard-main",
        signer=signer,
    )


def test_modified_sequence_is_detected(signer):
    checkpoint = create_checkpoint(
        ledger_id="gridguard-main",
        sequence=3,
        head_hash="a" * 64,
        signer=signer,
    )
    altered = replace(checkpoint, sequence=2)

    with pytest.raises(CheckpointIntegrityError):
        verify_checkpoint(
            altered,
            expected_ledger_id="gridguard-main",
            signer=signer,
        )


def test_modified_hash_is_detected(signer):
    checkpoint = create_checkpoint(
        ledger_id="gridguard-main",
        sequence=3,
        head_hash="a" * 64,
        signer=signer,
    )
    altered = replace(checkpoint, head_hash="b" * 64)

    with pytest.raises(CheckpointIntegrityError):
        verify_checkpoint(
            altered,
            expected_ledger_id="gridguard-main",
            signer=signer,
        )


def test_checkpoint_cannot_be_used_for_another_ledger(signer):
    checkpoint = create_checkpoint(
        ledger_id="gridguard-main",
        sequence=3,
        head_hash="a" * 64,
        signer=signer,
    )

    with pytest.raises(CheckpointIntegrityError):
        verify_checkpoint(
            checkpoint,
            expected_ledger_id="gridguard-other",
            signer=signer,
        )


def test_short_hmac_key_is_rejected():
    with pytest.raises(CheckpointConfigurationError):
        HMACCheckpointSigner(b"too-short")


def test_checkpoint_store_rejects_stale_compare_and_set(signer):
    store = InMemoryCheckpointStore()
    first = create_checkpoint(
        ledger_id="gridguard-main",
        sequence=0,
        head_hash="0" * 64,
        signer=signer,
    )
    store.compare_and_set("gridguard-main", None, first)

    second = create_checkpoint(
        ledger_id="gridguard-main",
        sequence=1,
        head_hash="a" * 64,
        signer=signer,
    )

    with pytest.raises(CheckpointIntegrityError):
        store.compare_and_set("gridguard-main", None, second)

    assert store.load("gridguard-main") == first


def test_checkpoint_rejects_invalid_sequence(signer):
    with pytest.raises(CheckpointIntegrityError):
        create_checkpoint(
            ledger_id="gridguard-main",
            sequence=-1,
            head_hash="a" * 64,
            signer=signer,
        )


def test_checkpoint_rejects_wrong_signature(signer):
    checkpoint = create_checkpoint(
        ledger_id="gridguard-main",
        sequence=3,
        head_hash="a" * 64,
        signer=signer,
    )
    other_signer = HMACCheckpointSigner(b"other-key-" + b"y" * 32)

    with pytest.raises(CheckpointIntegrityError):
        verify_checkpoint(
            checkpoint,
            expected_ledger_id="gridguard-main",
            signer=other_signer,
        )
