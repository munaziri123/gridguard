"""End-to-end integration tests for the GRIDGUARD processing pipeline.

These tests run the real ingestion boundary, quality policy, correlation engine,
and a durable SQLite audit ledger (with signed external checkpoints) together.
They verify cross-module guarantees that unit tests on single modules cannot:
audit-chain integrity, payload sanitization, determinism, timezone handling,
concurrency, and fail-closed behavior when the audit trust boundary breaks.
"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone

import pytest

from gridguard.audit import InMemoryAuditLedger
from gridguard.audit_checkpoint import (
    CheckpointIntegrityError,
    HMACCheckpointSigner,
    InMemoryCheckpointStore,
)
from gridguard.audit_storage import SQLiteAuditLedger
from gridguard.contracts import (
    AssetReference,
    DataQuality,
    EventRecord,
    EventSeverity,
    MeasurementUnit,
    TrustLevel,
)
from gridguard.ingestion import IngestionStatus, TelemetryIngestionBoundary
from gridguard.pipeline import ProcessingPipeline, ProcessingStatus
from gridguard.quality import MeasurementQualityPolicy, QualityPolicyConfig

NOW = datetime(2026, 10, 30, 12, 0, tzinfo=UTC)
LEDGER_ID = "gridguard-integration"
SIGNING_KEY = b"gridguard-test-key-" + b"x" * 32

# A deliberately distinctive value: if it ever appears in an audit record,
# raw telemetry has leaked into the audit trail.
SENTINEL_VALUE = 987.654321
SENTINEL_TEXT = "987.654321"


class FlakyCheckpointStore(InMemoryCheckpointStore):
    """Checkpoint store whose writes can be made to fail on demand."""

    def __init__(self) -> None:
        super().__init__()
        self.fail_writes = False

    def compare_and_set(self, ledger_id, expected, replacement) -> None:
        if self.fail_writes:
            raise OSError("checkpoint store unavailable")
        super().compare_and_set(ledger_id, expected, replacement)


def checkpoint_options(store: InMemoryCheckpointStore) -> dict:
    return {
        "checkpoint_store": store,
        "checkpoint_signer": HMACCheckpointSigner(SIGNING_KEY),
        "ledger_id": LEDGER_ID,
    }


def make_pipeline(ledger) -> ProcessingPipeline:
    policy = MeasurementQualityPolicy(
        QualityPolicyConfig(
            max_event_age=timedelta(minutes=10),
            max_ingestion_delay=timedelta(minutes=2),
        )
    )
    return ProcessingPipeline(
        ingestion_boundary=TelemetryIngestionBoundary(quality_policy=policy),
        audit_ledger=ledger,
    )


def measurement_payload(
    *,
    measurement_id: str = "measurement-001",
    value: float = SENTINEL_VALUE,
    event_time: datetime | None = None,
    ingested_at: datetime | None = None,
) -> dict:
    return {
        "measurement_id": measurement_id,
        "asset": {
            "asset_id": "transformer-001",
            "asset_type": "transformer",
            "network_id": "network-001",
        },
        "signal_id": "active_power",
        "value": value,
        "unit": MeasurementUnit.MEGAWATT.value,
        "event_time": (event_time or NOW - timedelta(seconds=30)).isoformat(),
        "ingested_at": (ingested_at or NOW).isoformat(),
        "source_id": "scada-source-001",
        "source_sequence": 1,
        "quality": DataQuality.VALID.value,
        "trust": TrustLevel.TRUSTED.value,
    }


def make_event(event_id: str, *, offset_seconds: int = 0, asset_id: str = "transformer-001"):
    return EventRecord(
        event_id=event_id,
        event_type="protection.operation",
        source_id="protection-system-001",
        event_time=NOW + timedelta(seconds=offset_seconds),
        observed_at=NOW,
        severity=EventSeverity.HIGH,
        asset=AssetReference(
            asset_id=asset_id,
            asset_type="transformer",
            network_id="network-001",
        ),
        description="Protection operation detected.",
    )


def payload_of(event) -> dict:
    return json.loads(event.payload_json)


# --------------------------------------------------------------------------
# Durable, checkpointed end-to-end flow
# --------------------------------------------------------------------------


def test_mixed_processing_shares_one_verifiable_checkpointed_chain(tmp_path):
    database = tmp_path / "audit.db"
    store = InMemoryCheckpointStore()

    with SQLiteAuditLedger(database, **checkpoint_options(store)) as ledger:
        pipeline = make_pipeline(ledger)

        accepted = pipeline.process_telemetry(
            measurement_payload(measurement_id="m-001"), received_at=NOW
        )
        rejected = pipeline.process_telemetry({"not": "a measurement"}, received_at=NOW)
        correlated = pipeline.process_events(
            [make_event("ev-001"), make_event("ev-002", offset_seconds=20)],
            completed_at=NOW,
        )

        assert accepted.status is ProcessingStatus.ACCEPTED
        assert rejected.status is ProcessingStatus.REJECTED
        assert correlated.status is ProcessingStatus.CORRELATED

        events = ledger.events
        assert [e.sequence for e in events] == [1, 2, 3]
        assert [e.event_type for e in events] == [
            "telemetry.ingestion.accepted",
            "telemetry.ingestion.rejected",
            "events.correlation.completed",
        ]
        assert ledger.verify() is True

        checkpoint = store.load(LEDGER_ID)
        assert checkpoint is not None
        assert checkpoint.sequence == 3
        assert checkpoint.head_hash == events[-1].event_hash

    # A fresh process opening the same database must accept it unchanged.
    with SQLiteAuditLedger(database, **checkpoint_options(store)) as reopened:
        assert reopened.verify() is True
        assert [e.event_hash for e in reopened.events] == [e.event_hash for e in events]


def test_returned_audit_event_matches_the_persisted_record(tmp_path):
    with SQLiteAuditLedger(tmp_path / "audit.db") as ledger:
        pipeline = make_pipeline(ledger)
        result = pipeline.process_telemetry(measurement_payload(), received_at=NOW)

        assert result.audit_event == ledger.events[0]
        assert result.audit_event.correlation_id == result.correlation_id


def test_failure_audit_record_survives_reopen(tmp_path, monkeypatch):
    database = tmp_path / "audit.db"

    def explode(self, payload, *, received_at):
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr(TelemetryIngestionBoundary, "ingest_mapping", explode)

    with SQLiteAuditLedger(database) as ledger:
        pipeline = make_pipeline(ledger)
        with pytest.raises(RuntimeError, match="secret internal detail"):
            pipeline.process_telemetry(measurement_payload(), received_at=NOW)

    with SQLiteAuditLedger(database) as reopened:
        (record,) = reopened.events
        assert record.event_type == "telemetry.ingestion.failed"
        assert payload_of(record)["error_type"] == "RuntimeError"
        assert "secret internal detail" not in record.payload_json
        assert reopened.verify() is True


# --------------------------------------------------------------------------
# Audit sanitization
# --------------------------------------------------------------------------


def test_raw_measurement_values_never_reach_any_audit_record():
    ledger = InMemoryAuditLedger()
    pipeline = make_pipeline(ledger)

    pipeline.process_telemetry(measurement_payload(), received_at=NOW)
    pipeline.process_telemetry(
        json.dumps(measurement_payload(measurement_id="m-2")), received_at=NOW
    )
    # Stale measurement: accepted with findings, still must not echo the value.
    pipeline.process_telemetry(
        measurement_payload(measurement_id="m-3", event_time=NOW - timedelta(minutes=30)),
        received_at=NOW,
    )

    assert len(ledger.events) == 3
    for record in ledger.events:
        assert SENTINEL_TEXT not in record.payload_json
        assert "987.65" not in record.payload_json


def test_rejected_payload_audit_records_codes_but_not_source_content():
    ledger = InMemoryAuditLedger()
    pipeline = make_pipeline(ledger)

    bad = measurement_payload()
    bad["unit"] = "BOGUS_UNIT_XYZ"

    result = pipeline.process_telemetry(bad, received_at=NOW)

    assert result.status is ProcessingStatus.REJECTED
    (record,) = ledger.events
    payload = payload_of(record)
    assert payload["error_codes"] == ["contract_validation_failed"]
    assert "BOGUS_UNIT_XYZ" not in record.payload_json
    assert SENTINEL_TEXT not in record.payload_json


def test_mapping_and_json_inputs_produce_equivalent_audit_payloads():
    mapping_ledger = InMemoryAuditLedger()
    json_ledger = InMemoryAuditLedger()
    payload = measurement_payload()

    make_pipeline(mapping_ledger).process_telemetry(payload, received_at=NOW)
    make_pipeline(json_ledger).process_telemetry(json.dumps(payload), received_at=NOW)

    from_mapping = payload_of(mapping_ledger.events[0])
    from_json = payload_of(json_ledger.events[0])
    from_mapping.pop("processing_id")
    from_json.pop("processing_id")

    assert from_mapping == from_json


# --------------------------------------------------------------------------
# Timestamps and timezones
# --------------------------------------------------------------------------


def test_non_utc_offsets_are_normalized_to_utc_end_to_end():
    ledger = InMemoryAuditLedger()
    pipeline = make_pipeline(ledger)
    kigali = timezone(timedelta(hours=2))

    payload = measurement_payload(
        event_time=(NOW - timedelta(seconds=30)).astimezone(kigali),
        ingested_at=NOW.astimezone(kigali),
    )
    result = pipeline.process_telemetry(payload, received_at=NOW.astimezone(kigali))

    assert result.status is ProcessingStatus.ACCEPTED
    measurement = result.ingestion.measurement
    assert measurement.event_time.utcoffset() == timedelta(0)
    assert measurement.event_time == NOW - timedelta(seconds=30)
    assert result.ingestion.received_at == NOW
    assert result.ingestion.received_at.utcoffset() == timedelta(0)
    assert result.completed_at.utcoffset() == timedelta(0)
    assert ledger.events[0].occurred_at.utcoffset() == timedelta(0)


def test_naive_payload_timestamp_is_rejected_by_the_contract():
    ledger = InMemoryAuditLedger()
    pipeline = make_pipeline(ledger)

    payload = measurement_payload()
    payload["event_time"] = "2026-10-30T11:59:30"  # no timezone

    result = pipeline.process_telemetry(payload, received_at=NOW)

    assert result.status is ProcessingStatus.REJECTED
    assert result.ingestion.status is IngestionStatus.REJECTED_VALIDATION
    assert result.ingestion.measurement is None
    assert len(ledger.events) == 1


def test_naive_received_at_fails_and_is_audited():
    ledger = InMemoryAuditLedger()
    pipeline = make_pipeline(ledger)

    with pytest.raises(ValueError, match="timezone"):
        pipeline.process_telemetry(measurement_payload(), received_at=datetime(2026, 10, 30, 12))

    (record,) = ledger.events
    assert record.event_type == "telemetry.ingestion.failed"
    assert payload_of(record)["error_type"] == "ValueError"
    assert ledger.verify() is True


# --------------------------------------------------------------------------
# Determinism
# --------------------------------------------------------------------------


def test_event_correlation_is_independent_of_input_order():
    events = [
        make_event("ev-a", offset_seconds=0),
        make_event("ev-b", offset_seconds=30),
        make_event("ev-c", offset_seconds=60),
        make_event("ev-lone", offset_seconds=0, asset_id="transformer-999"),
    ]

    forward_ledger = InMemoryAuditLedger()
    reverse_ledger = InMemoryAuditLedger()
    forward = make_pipeline(forward_ledger).process_events(events, completed_at=NOW)
    reverse = make_pipeline(reverse_ledger).process_events(list(reversed(events)), completed_at=NOW)

    assert forward.correlation == reverse.correlation
    forward_payload = payload_of(forward_ledger.events[0])
    reverse_payload = payload_of(reverse_ledger.events[0])
    forward_payload.pop("processing_id")
    reverse_payload.pop("processing_id")
    assert forward_payload == reverse_payload


def test_event_audit_never_asserts_a_root_cause():
    ledger = InMemoryAuditLedger()
    pipeline = make_pipeline(ledger)

    pipeline.process_events(
        [make_event("ev-1"), make_event("ev-2", offset_seconds=10)],
        completed_at=NOW,
    )

    payload = payload_of(ledger.events[0])
    assert payload["correlated_group_count"] == 1
    assert all(group["root_cause"] is None for group in payload["groups"])


# --------------------------------------------------------------------------
# Concurrency
# --------------------------------------------------------------------------


def test_concurrent_processing_keeps_the_sqlite_chain_valid(tmp_path):
    workers = 4
    per_worker = 10

    with SQLiteAuditLedger(tmp_path / "audit.db", busy_timeout_ms=15_000) as ledger:
        pipeline = make_pipeline(ledger)

        def run(worker: int) -> list[str]:
            statuses = []
            for index in range(per_worker):
                result = pipeline.process_telemetry(
                    measurement_payload(measurement_id=f"m-{worker}-{index}"),
                    received_at=NOW,
                )
                statuses.append(result.status.value)
            return statuses

        with ThreadPoolExecutor(max_workers=workers) as pool:
            outcomes = [status for batch in pool.map(run, range(workers)) for status in batch]

        assert outcomes == ["accepted"] * (workers * per_worker)
        events = ledger.events
        assert [e.sequence for e in events] == list(range(1, workers * per_worker + 1))
        assert len({e.event_id for e in events}) == workers * per_worker
        assert ledger.verify() is True


# --------------------------------------------------------------------------
# Fail-closed behavior at the audit trust boundary
# --------------------------------------------------------------------------


def test_pipeline_fails_closed_when_the_checkpoint_store_goes_down(tmp_path):
    database = tmp_path / "audit.db"
    store = FlakyCheckpointStore()

    with SQLiteAuditLedger(database, **checkpoint_options(store)) as ledger:
        pipeline = make_pipeline(ledger)
        pipeline.process_telemetry(measurement_payload(measurement_id="m-1"), received_at=NOW)

        store.fail_writes = True
        with pytest.raises(CheckpointIntegrityError, match="publishing its trusted checkpoint"):
            pipeline.process_telemetry(measurement_payload(measurement_id="m-2"), received_at=NOW)

        # The store recovers, but the ledger now holds an uncheckpointed event.
        # It must refuse further work instead of silently trusting that event.
        store.fail_writes = False
        with pytest.raises(CheckpointIntegrityError, match="beyond the trusted checkpoint"):
            pipeline.process_telemetry(measurement_payload(measurement_id="m-3"), received_at=NOW)

        assert len(ledger.events) == 2

    with pytest.raises(CheckpointIntegrityError, match="beyond the trusted checkpoint"):
        SQLiteAuditLedger(database, **checkpoint_options(store))