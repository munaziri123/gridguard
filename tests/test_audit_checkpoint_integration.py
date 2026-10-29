import sqlite3
from datetime import UTC, datetime

import pytest

from gridguard.audit import AuditIntegrityError
from gridguard.audit_checkpoint import (
    CheckpointIntegrityError,
    HMACCheckpointSigner,
    InMemoryCheckpointStore,
)
from gridguard.audit_storage import SQLiteAuditLedger


def append_event(ledger, event_id):
    return ledger.append(
        occurred_at=datetime.now(UTC),
        event_type="measurement.received",
        actor_id="test-source",
        correlation_id="test-correlation",
        subject_type="measurement",
        subject_id="measurement-001",
        payload={"value": 230.0, "unit": "V"},
        event_id=event_id,
    )


def setup_checkpointed_ledger(database):
    store = InMemoryCheckpointStore()
    signer = HMACCheckpointSigner(b"gridguard-test-key-" + b"x" * 32)
    options = {
        "checkpoint_store": store,
        "checkpoint_signer": signer,
        "ledger_id": "gridguard-main",
    }
    return store, signer, options


def test_checkpoint_advances_after_successful_append(tmp_path):
    database = tmp_path / "audit.db"
    store, _, options = setup_checkpointed_ledger(database)

    with SQLiteAuditLedger(database, **options) as ledger:
        event = append_event(ledger, "event-1")
        checkpoint = store.load("gridguard-main")

        assert checkpoint is not None
        assert checkpoint.sequence == event.sequence
        assert checkpoint.head_hash == event.event_hash


def test_checkpoint_detects_database_rollback(tmp_path):
    database = tmp_path / "audit.db"
    store, _, options = setup_checkpointed_ledger(database)

    with SQLiteAuditLedger(database, **options) as ledger:
        append_event(ledger, "event-1")
        append_event(ledger, "event-2")

    # Simulate rollback by deleting the latest row while preserving the
    # external checkpoint, which remains at sequence 2.
    connection = sqlite3.connect(database)
    try:
        connection.execute("DELETE FROM audit_events WHERE sequence = 2")
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(CheckpointIntegrityError, match="rollback detected"):
        SQLiteAuditLedger(database, **options)


def test_checkpoint_rejects_uncheckpointed_database_tail(tmp_path):
    database = tmp_path / "audit.db"
    store, _, options = setup_checkpointed_ledger(database)

    with SQLiteAuditLedger(database, **options) as ledger:
        append_event(ledger, "event-1")

    # Simulate an extra row committed without a corresponding trusted
    # checkpoint. Copying a valid row is enough to exercise startup refusal.
    connection = sqlite3.connect(database)
    try:
        row = connection.execute("SELECT * FROM audit_events WHERE sequence = 1").fetchone()
        connection.execute(
            """
            INSERT INTO audit_events (
                sequence, event_id, occurred_at, event_type, actor_id,
                correlation_id, subject_type, subject_id, payload_json,
                previous_hash, event_hash, schema_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                2,
                "event-2",
                row[2],
                row[3],
                row[4],
                row[5],
                row[6],
                row[7],
                row[8],
                row[10],
                row[10],
                row[11],
            ),
        )
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(AuditIntegrityError):
        SQLiteAuditLedger(database, **options)


def test_checkpoint_configuration_requires_signer_and_store(tmp_path):
    with pytest.raises(ValueError, match="configured together"):
        SQLiteAuditLedger(
            tmp_path / "audit.db",
            checkpoint_store=InMemoryCheckpointStore(),
        )


def test_checkpoint_mode_requires_ledger_id(tmp_path):
    with pytest.raises(ValueError, match="ledger_id"):
        SQLiteAuditLedger(
            tmp_path / "audit.db",
            checkpoint_store=InMemoryCheckpointStore(),
            checkpoint_signer=HMACCheckpointSigner(b"gridguard-test-key-" + b"x" * 32),
        )
