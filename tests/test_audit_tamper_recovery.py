"""Tamper-detection and recovery-boundary tests for the SQLite audit ledger.

These tests pin down exactly what the audit design does and does not protect:

* Any edit or deletion inside the chain is detected on verification.
* With a signed external checkpoint, rollback, truncation, forged checkpoints,
  and uncheckpointed tails are refused at startup.
* WITHOUT a checkpoint, truncating the tail of the chain is NOT detectable.
  That limitation is intentional documentation of the security boundary.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

import pytest

from gridguard.audit import AuditIntegrityError
from gridguard.audit_checkpoint import (
    AuditCheckpoint,
    CheckpointIntegrityError,
    HMACCheckpointSigner,
    InMemoryCheckpointStore,
    create_checkpoint,
)
from gridguard.audit_storage import SQLiteAuditLedger

LEDGER_ID = "gridguard-tamper"
SIGNER = HMACCheckpointSigner(b"gridguard-test-key-" + b"x" * 32)
OCCURRED_AT = datetime(2026, 10, 30, 12, 0, tzinfo=UTC)


class FlakyCheckpointStore(InMemoryCheckpointStore):
    def __init__(self) -> None:
        super().__init__()
        self.fail_writes = False

    def compare_and_set(self, ledger_id, expected, replacement) -> None:
        if self.fail_writes:
            raise OSError("checkpoint store unavailable")
        super().compare_and_set(ledger_id, expected, replacement)


def options(store: InMemoryCheckpointStore, ledger_id: str = LEDGER_ID) -> dict:
    return {
        "checkpoint_store": store,
        "checkpoint_signer": SIGNER,
        "ledger_id": ledger_id,
    }


def append(ledger: SQLiteAuditLedger, event_id: str):
    return ledger.append(
        occurred_at=OCCURRED_AT,
        event_type="telemetry.ingestion.accepted",
        actor_id="gridguard-pipeline",
        correlation_id="run-tamper-test",
        subject_type="measurement",
        subject_id="measurement-001",
        payload={"status": "accepted"},
        event_id=event_id,
    )


def build_chain(database, count: int, store: InMemoryCheckpointStore | None = None):
    kwargs = options(store) if store is not None else {}
    with SQLiteAuditLedger(database, **kwargs) as ledger:
        return [append(ledger, f"event-{index}") for index in range(1, count + 1)]


def run_sql(database, statement: str, parameters: tuple = ()) -> None:
    connection = sqlite3.connect(database)
    try:
        connection.execute(statement, parameters)
        connection.commit()
    finally:
        connection.close()


# --------------------------------------------------------------------------
# Tampering inside the chain (detected even without checkpoints)
# --------------------------------------------------------------------------


def test_editing_a_stored_payload_is_detected(tmp_path):
    database = tmp_path / "audit.db"
    build_chain(database, 3)

    run_sql(
        database,
        "UPDATE audit_events SET payload_json = ? WHERE sequence = 2",
        ('{"status":"rewritten"}',),
    )

    with pytest.raises(AuditIntegrityError, match="hash mismatch at event 2"):
        SQLiteAuditLedger(database)


def test_deleting_a_middle_event_is_detected(tmp_path):
    database = tmp_path / "audit.db"
    build_chain(database, 3)

    run_sql(database, "DELETE FROM audit_events WHERE sequence = 2")

    with pytest.raises(AuditIntegrityError, match="link/sequence failure"):
        SQLiteAuditLedger(database)


def test_rewriting_an_event_hash_breaks_the_following_link(tmp_path):
    database = tmp_path / "audit.db"
    build_chain(database, 3)

    run_sql(
        database,
        "UPDATE audit_events SET event_hash = ? WHERE sequence = 1",
        ("f" * 64,),
    )

    with pytest.raises(AuditIntegrityError):
        SQLiteAuditLedger(database)


# --------------------------------------------------------------------------
# Documented limitation: no checkpoint means no tail-truncation detection
# --------------------------------------------------------------------------


def test_tail_truncation_is_not_detectable_without_a_checkpoint(tmp_path):
    """Intentional documentation of a security boundary, not desired behavior.

    A hash chain alone cannot prove that its newest events still exist. This is
    why production use must configure an independently protected checkpoint.
    """
    database = tmp_path / "audit.db"
    build_chain(database, 3)

    run_sql(database, "DELETE FROM audit_events WHERE sequence = 3")

    with SQLiteAuditLedger(database) as ledger:
        assert len(ledger.events) == 2
        assert ledger.verify() is True


def test_tail_truncation_is_detected_with_a_checkpoint(tmp_path):
    database = tmp_path / "audit.db"
    store = InMemoryCheckpointStore()
    build_chain(database, 3, store)

    run_sql(database, "DELETE FROM audit_events WHERE sequence = 3")

    with pytest.raises(CheckpointIntegrityError, match="rollback detected"):
        SQLiteAuditLedger(database, **options(store))


# --------------------------------------------------------------------------
# Checkpoint trust boundary
# --------------------------------------------------------------------------


def test_valid_uncheckpointed_tail_is_refused_not_promoted(tmp_path):
    """A correctly hashed extra event must still be refused at startup.

    The older test for this scenario inserts a row with a broken hash, so it is
    stopped by chain verification and never reaches the checkpoint logic.
    Here the extra event is genuine and chain-valid, so only the checkpoint
    check can reject it.
    """
    database = tmp_path / "audit.db"
    store = InMemoryCheckpointStore()
    build_chain(database, 1, store)

    # Append a fully valid event 2 through a ledger that has no checkpoint
    # configured, simulating an attacker or operator who bypassed the store.
    with SQLiteAuditLedger(database) as unguarded:
        append(unguarded, "event-2")
        assert unguarded.verify() is True

    with pytest.raises(CheckpointIntegrityError, match="beyond the trusted checkpoint"):
        SQLiteAuditLedger(database, **options(store))

    # The refusal must not have advanced the trusted checkpoint.
    checkpoint = store.load(LEDGER_ID)
    assert checkpoint is not None
    assert checkpoint.sequence == 1


def test_forged_checkpoint_signature_is_rejected(tmp_path):
    database = tmp_path / "audit.db"
    store = InMemoryCheckpointStore()
    events = build_chain(database, 2, store)

    current = store.load(LEDGER_ID)
    forged = AuditCheckpoint(
        ledger_id=LEDGER_ID,
        sequence=events[-1].sequence,
        head_hash=events[-1].event_hash,
        signature="0" * 64,
    )
    store.compare_and_set(LEDGER_ID, current, forged)

    with pytest.raises(CheckpointIntegrityError, match="signature"):
        SQLiteAuditLedger(database, **options(store))


def test_checkpoint_head_conflicting_with_database_is_rejected(tmp_path):
    database = tmp_path / "audit.db"
    store = InMemoryCheckpointStore()
    events = build_chain(database, 2, store)

    current = store.load(LEDGER_ID)
    conflicting = create_checkpoint(
        ledger_id=LEDGER_ID,
        sequence=events[-1].sequence,
        head_hash="a" * 64,
        signer=SIGNER,
    )
    store.compare_and_set(LEDGER_ID, current, conflicting)

    with pytest.raises(CheckpointIntegrityError, match="conflicts with the trusted checkpoint"):
        SQLiteAuditLedger(database, **options(store))


def test_non_empty_ledger_without_any_checkpoint_is_refused(tmp_path):
    database = tmp_path / "audit.db"
    build_chain(database, 2)  # created without checkpoints

    with pytest.raises(CheckpointIntegrityError, match="No trusted checkpoint exists"):
        SQLiteAuditLedger(database, **options(InMemoryCheckpointStore()))


def test_checkpoint_is_scoped_to_its_ledger_id(tmp_path):
    database = tmp_path / "audit.db"
    store = InMemoryCheckpointStore()
    build_chain(database, 2, store)

    # The same database presented under a different ledger identity has no
    # trusted checkpoint, so it must be refused.
    with pytest.raises(CheckpointIntegrityError, match="No trusted checkpoint exists"):
        SQLiteAuditLedger(database, **options(store, ledger_id="some-other-ledger"))


# --------------------------------------------------------------------------
# Fail-closed behavior when the checkpoint store fails mid-operation
# --------------------------------------------------------------------------


def test_checkpoint_publish_failure_fails_closed_and_blocks_further_appends(tmp_path):
    database = tmp_path / "audit.db"
    store = FlakyCheckpointStore()

    with SQLiteAuditLedger(database, **options(store)) as ledger:
        append(ledger, "event-1")

        store.fail_writes = True
        with pytest.raises(CheckpointIntegrityError, match="publishing its trusted checkpoint"):
            append(ledger, "event-2")

        # The event row was committed, but the caller was told the append failed.
        assert len(ledger.events) == 2

        # Even after the store recovers, the ledger refuses to extend an
        # uncheckpointed tail. Recovery must be explicit and authorized.
        store.fail_writes = False
        with pytest.raises(CheckpointIntegrityError, match="beyond the trusted checkpoint"):
            append(ledger, "event-3")

        assert len(ledger.events) == 2

    with pytest.raises(CheckpointIntegrityError, match="beyond the trusted checkpoint"):
        SQLiteAuditLedger(database, **options(store))