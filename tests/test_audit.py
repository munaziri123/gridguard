from dataclasses import replace
from datetime import UTC, datetime

import pytest

from gridguard.audit import (
    AuditIntegrityError,
    AuditValidationError,
    InMemoryAuditLedger,
    canonical_payload,
)

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def append(ledger: InMemoryAuditLedger, **overrides):
    values = {
        "occurred_at": NOW,
        "event_type": "measurement.accepted",
        "actor_id": "ingestion-service",
        "correlation_id": "request-123",
        "subject_type": "measurement",
        "subject_id": "meter-1",
        "payload": {"value": 12.5, "unit": "kV", "quality": "valid"},
    }
    values.update(overrides)
    return ledger.append(**values)


def test_canonical_payload_ignores_mapping_key_order():
    assert canonical_payload({"b": 2, "a": 1}) == canonical_payload({"a": 1, "b": 2})


def test_append_creates_valid_genesis_and_second_link():
    ledger = InMemoryAuditLedger()
    first = append(ledger)
    second = append(ledger, event_id="event-2")
    assert first.sequence == 1
    assert second.sequence == 2
    assert second.previous_hash == first.event_hash
    assert ledger.verify() is True


def test_payload_is_snapshotted_at_append_time():
    ledger = InMemoryAuditLedger()
    payload = {"value": 10}
    event = append(ledger, payload=payload)
    payload["value"] = 99
    assert '"value":10' in event.payload_json
    assert ledger.verify()


@pytest.mark.parametrize(
    "payload", [{"x": float("nan")}, {"x": float("inf")}, {1: "bad key"}, {"x": object()}]
)
def test_nonportable_payload_values_are_rejected(payload):
    with pytest.raises(AuditValidationError):
        canonical_payload(payload)


def test_oversized_payload_is_rejected():
    with pytest.raises(AuditValidationError, match="limit"):
        canonical_payload({"data": "x" * 70_000})


def test_naive_timestamp_is_rejected():
    ledger = InMemoryAuditLedger()
    with pytest.raises(AuditValidationError, match="timezone-aware"):
        append(ledger, occurred_at=datetime(2026, 1, 1))


def test_bad_identifier_is_rejected():
    with pytest.raises(AuditValidationError, match="actor_id"):
        append(InMemoryAuditLedger(), actor_id="bad actor")


def test_event_snapshot_does_not_allow_list_mutation():
    ledger = InMemoryAuditLedger()
    append(ledger)
    snapshot = ledger.events
    assert isinstance(snapshot, tuple)
    assert len(snapshot) == 1


def test_tampered_event_is_detected():
    ledger = InMemoryAuditLedger()
    append(ledger)
    ledger._events[0] = replace(ledger._events[0], payload_json='{"value":999}')
    with pytest.raises(AuditIntegrityError):
        ledger.verify()


def test_tampered_link_is_detected():
    ledger = InMemoryAuditLedger()
    append(ledger)
    append(ledger, event_id="event-2")
    ledger._events[1] = replace(ledger._events[1], previous_hash="f" * 64)
    with pytest.raises(AuditIntegrityError):
        ledger.verify()


def test_empty_ledger_verifies():
    assert InMemoryAuditLedger().verify() is True
