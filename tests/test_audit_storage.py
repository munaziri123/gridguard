from __future__ import annotations

import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest

from gridguard.audit import AuditIntegrityError, AuditValidationError
from gridguard.audit_storage import SQLiteAuditLedger


def append_event(
    ledger: SQLiteAuditLedger,
    *,
    event_id: str,
    payload: dict | None = None,
):
    return ledger.append(
        occurred_at=datetime.now(UTC),
        event_type="measurement.received",
        actor_id="test-source",
        correlation_id="test-correlation",
        subject_type="measurement",
        subject_id="measurement-001",
        payload=payload or {"value": 230.0, "unit": "V"},
        event_id=event_id,
    )


def test_event_survives_close_and_reopen(tmp_path):
    database = tmp_path / "audit.db"

    with SQLiteAuditLedger(database) as ledger:
        original = append_event(ledger, event_id="event-1")
        assert ledger.verify() is True

    with SQLiteAuditLedger(database) as reopened:
        assert reopened.verify() is True
        events = reopened.events
        assert len(events) == 1
        assert events[0].event_id == original.event_id
        assert events[0].event_hash == original.event_hash
        assert events[0].payload_json == original.payload_json


def test_appends_preserve_sequence_and_hash_chain(tmp_path):
    with SQLiteAuditLedger(tmp_path / "audit.db") as ledger:
        first = append_event(ledger, event_id="event-1")
        second = append_event(ledger, event_id="event-2")

        assert second.sequence == first.sequence + 1
        assert second.previous_hash == first.event_hash
        assert ledger.verify() is True


def test_duplicate_event_id_is_rejected(tmp_path):
    with SQLiteAuditLedger(tmp_path / "audit.db") as ledger:
        append_event(ledger, event_id="duplicate")

        with pytest.raises(AuditValidationError):
            append_event(ledger, event_id="duplicate")

        assert len(ledger.events) == 1
        assert ledger.verify() is True


def test_concurrent_writers_produce_unique_sequences(tmp_path):
    database = tmp_path / "audit.db"
    worker_count = 4
    events_per_worker = 10
    barrier = threading.Barrier(worker_count)

    def worker(worker_number: int) -> list[str]:
        # Open connections before synchronization so every worker must
        # successfully initialize before any worker starts appending.
        with SQLiteAuditLedger(database, busy_timeout_ms=15_000) as ledger:
            barrier.wait(timeout=30)
            event_ids = []

            for item in range(events_per_worker):
                event_id = f"worker-{worker_number}-event-{item}"
                append_event(ledger, event_id=event_id)
                event_ids.append(event_id)

            return event_ids

    with ThreadPoolExecutor(max_workers=worker_count) as pool:
        futures = [pool.submit(worker, number) for number in range(worker_count)]
        results = [future.result(timeout=90) for future in futures]

    all_event_ids = [event_id for group in results for event_id in group]
    assert len(all_event_ids) == worker_count * events_per_worker
    assert len(set(all_event_ids)) == len(all_event_ids)

    with SQLiteAuditLedger(database) as ledger:
        events = ledger.events
        assert len(events) == worker_count * events_per_worker
        assert [event.sequence for event in events] == list(
            range(1, worker_count * events_per_worker + 1)
        )
        assert ledger.verify() is True


def test_modified_payload_is_detected_on_open(tmp_path):
    database = tmp_path / "audit.db"

    with SQLiteAuditLedger(database) as ledger:
        append_event(ledger, event_id="event-1")

    connection = sqlite3.connect(database)
    try:
        connection.execute(
            "UPDATE audit_events SET payload_json = ? WHERE event_id = ?",
            ('{"unit":"V","value":999}', "event-1"),
        )
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(AuditIntegrityError):
        SQLiteAuditLedger(database)


def test_append_refuses_to_extend_corrupted_chain(tmp_path):
    database = tmp_path / "audit.db"

    with SQLiteAuditLedger(database) as ledger:
        append_event(ledger, event_id="event-1")

        connection = sqlite3.connect(database)
        try:
            connection.execute(
                "UPDATE audit_events SET payload_json = ? WHERE event_id = ?",
                ('{"unit":"V","value":999}', "event-1"),
            )
            connection.commit()
        finally:
            connection.close()

        with pytest.raises(AuditIntegrityError):
            append_event(ledger, event_id="event-2")

        rows = ledger._connection.execute(
            "SELECT event_id FROM audit_events ORDER BY sequence"
        ).fetchall()
        assert [row["event_id"] for row in rows] == ["event-1"]


def test_invalid_busy_timeout_is_rejected(tmp_path):
    with pytest.raises(ValueError):
        SQLiteAuditLedger(tmp_path / "audit.db", busy_timeout_ms=0)

    with pytest.raises(ValueError):
        SQLiteAuditLedger(tmp_path / "audit.db", busy_timeout_ms=True)
