from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from gridguard.audit import InMemoryAuditLedger
from gridguard.contracts import (
    AssetReference,
    DataQuality,
    EventRecord,
    EventSeverity,
    MeasurementUnit,
    TrustLevel,
)
from gridguard.correlation import CorrelationConfig
from gridguard.ingestion import (
    IngestionResult,
    IngestionStatus,
    TelemetryIngestionBoundary,
)
from gridguard.pipeline import ProcessingPipeline, ProcessingStatus
from gridguard.quality import MeasurementQualityPolicy, QualityPolicyConfig

NOW = datetime(2026, 10, 30, 12, 0, tzinfo=UTC)


def make_pipeline(ledger=None):
    policy = MeasurementQualityPolicy(
        QualityPolicyConfig(
            max_event_age=timedelta(minutes=10),
            max_ingestion_delay=timedelta(minutes=2),
        )
    )

    boundary = TelemetryIngestionBoundary(quality_policy=policy)

    return ProcessingPipeline(
        ingestion_boundary=boundary,
        correlation_config=CorrelationConfig(),
        audit_ledger=ledger if ledger is not None else InMemoryAuditLedger(),
    )


def measurement_payload(
    *,
    measurement_id="measurement-001",
    value=125.5,
    event_time=None,
    ingested_at=None,
):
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
        "event_time": (
            event_time if event_time is not None else NOW - timedelta(seconds=30)
        ).isoformat(),
        "ingested_at": (ingested_at if ingested_at is not None else NOW).isoformat(),
        "source_id": "scada-source-001",
        "source_sequence": 1,
        "quality": DataQuality.VALID.value,
        "trust": TrustLevel.TRUSTED.value,
    }


def make_event(
    event_id,
    *,
    event_time=None,
    asset_id="transformer-001",
):
    return EventRecord(
        event_id=event_id,
        event_type="protection.operation",
        source_id="protection-system-001",
        event_time=(event_time if event_time is not None else NOW),
        observed_at=NOW,
        severity=EventSeverity.HIGH,
        asset=AssetReference(
            asset_id=asset_id,
            asset_type="transformer",
            network_id="network-001",
        ),
        description="Protection operation detected.",
    )


def test_process_telemetry_mapping_is_accepted_and_audited():
    ledger = InMemoryAuditLedger()
    pipeline = make_pipeline(ledger=ledger)

    result = pipeline.process_telemetry(
        measurement_payload(),
        correlation_id="correlation-001",
        received_at=NOW,
    )

    assert result.status == ProcessingStatus.ACCEPTED
    assert result.ingestion.measurement is not None
    assert result.ingestion.assessment is not None
    assert result.correlation_id == "correlation-001"

    assert len(ledger.events) == 1
    assert ledger.verify()

    audit_payload = ledger.events[0].payload_json
    assert "125.5" not in audit_payload


def test_process_telemetry_json_is_accepted():
    pipeline = make_pipeline()

    payload = json.dumps(measurement_payload())

    result = pipeline.process_telemetry(
        payload,
        correlation_id="json-correlation-001",
        received_at=NOW,
    )

    assert result.status == ProcessingStatus.ACCEPTED
    assert result.ingestion.measurement is not None
    assert result.correlation_id == "json-correlation-001"


def test_process_telemetry_with_quality_findings_is_degraded():
    pipeline = make_pipeline()

    payload = measurement_payload(
        event_time=NOW - timedelta(minutes=9),
    )

    result = pipeline.process_telemetry(
        payload,
        correlation_id="degraded-correlation-001",
        received_at=NOW,
    )

    assert result.status in (
        ProcessingStatus.ACCEPTED,
        ProcessingStatus.ACCEPTED_WITH_FINDINGS,
    )
    assert result.ingestion.assessment is not None


def test_invalid_telemetry_payload_is_rejected_and_audited():
    ledger = InMemoryAuditLedger()
    pipeline = make_pipeline(ledger=ledger)

    result = pipeline.process_telemetry(
        {"invalid": "payload"},
        correlation_id="invalid-payload-001",
        received_at=NOW,
    )

    assert result.status == ProcessingStatus.REJECTED
    assert not result.ingestion.accepted
    assert len(ledger.events) == 1
    assert ledger.verify()


def test_processing_does_not_report_success_when_audit_append_fails():
    class FailingLedger:
        def append(self, **kwargs):
            raise OSError("audit storage unavailable")

    pipeline = make_pipeline(ledger=FailingLedger())

    with pytest.raises(OSError, match="audit storage unavailable"):
        pipeline.process_telemetry(
            measurement_payload(),
            correlation_id="audit-unavailable-001",
            received_at=NOW,
        )


def test_process_events_correlates_and_audits_events():
    ledger = InMemoryAuditLedger()
    pipeline = make_pipeline(ledger=ledger)

    events = [
        make_event("event-001", event_time=NOW),
        make_event(
            "event-002",
            event_time=NOW + timedelta(seconds=30),
        ),
    ]

    result = pipeline.process_events(
        events,
        correlation_id="event-correlation-001",
        completed_at=NOW,
    )

    assert result.correlation_id == "event-correlation-001"
    assert result.correlation.input_event_count == 2
    assert len(result.correlation.groups) == 1
    assert len(ledger.events) == 1
    assert ledger.verify()


def test_process_events_handles_ungrouped_events():
    pipeline = make_pipeline()

    events = [
        make_event("event-001", event_time=NOW),
        make_event(
            "event-002",
            event_time=NOW + timedelta(hours=1),
            asset_id="transformer-002",
        ),
    ]

    result = pipeline.process_events(
        events,
        correlation_id="ungrouped-events-001",
        completed_at=NOW,
    )

    assert result.correlation.input_event_count == 2
    assert len(result.correlation.groups) == 0
    assert len(result.correlation.ungrouped_event_ids) == 2


def test_duplicate_event_ids_fail_and_are_audited():
    ledger = InMemoryAuditLedger()
    pipeline = make_pipeline(ledger=ledger)

    events = [
        make_event("duplicate-event"),
        make_event(
            "duplicate-event",
            event_time=NOW + timedelta(seconds=10),
        ),
    ]

    with pytest.raises(ValueError, match="unique"):
        pipeline.process_events(
            events,
            correlation_id="duplicate-events-001",
            completed_at=NOW,
        )

    assert len(ledger.events) == 1
    assert ledger.events[0].event_type == "events.correlation.failed"
    assert ledger.verify()


def test_audit_failure_is_chained_from_processing_failure():
    class FailingLedger:
        def append(self, **kwargs):
            raise OSError("audit storage unavailable")

    pipeline = make_pipeline(ledger=FailingLedger())

    events = [
        make_event("duplicate-event"),
        make_event(
            "duplicate-event",
            event_time=NOW + timedelta(seconds=10),
        ),
    ]

    with pytest.raises(OSError, match="audit storage unavailable") as exc_info:
        pipeline.process_events(
            events,
            correlation_id="audit-chain-001",
            completed_at=NOW,
        )

    assert isinstance(exc_info.value.__cause__, ValueError)


def test_naive_timestamp_is_rejected():
    pipeline = make_pipeline()

    with pytest.raises(ValueError):
        pipeline.process_events(
            [make_event("naive-event")],
            correlation_id="naive-timestamp-001",
            completed_at=datetime(2026, 10, 30, 12, 0),
        )


def test_unexpected_telemetry_ingestion_failure_is_audited(monkeypatch):
    ledger = InMemoryAuditLedger()
    pipeline = make_pipeline(ledger=ledger)

    def fail_ingestion(self, payload, *, received_at):
        raise RuntimeError("sensitive internal detail")

    monkeypatch.setattr(
        TelemetryIngestionBoundary,
        "ingest_mapping",
        fail_ingestion,
    )

    with pytest.raises(RuntimeError, match="sensitive internal detail"):
        pipeline.process_telemetry(
            measurement_payload(),
            correlation_id="unexpected-ingestion-failure",
            received_at=NOW,
        )

    assert len(ledger.events) == 1
    assert ledger.events[0].event_type == "telemetry.ingestion.failed"
    assert "sensitive internal detail" not in ledger.events[0].payload_json
    assert "RuntimeError" in ledger.events[0].payload_json
    assert ledger.verify()


def test_telemetry_failure_audit_failure_chains_original_error(monkeypatch):
    class FailingLedger:
        def append(self, **kwargs):
            raise OSError("audit unavailable")

    pipeline = make_pipeline(ledger=FailingLedger())

    def fail_ingestion(self, payload, *, received_at):
        raise RuntimeError("ingestion failed")

    monkeypatch.setattr(
        TelemetryIngestionBoundary,
        "ingest_mapping",
        fail_ingestion,
    )

    with pytest.raises(OSError, match="audit unavailable") as exc_info:
        pipeline.process_telemetry(
            measurement_payload(),
            correlation_id="audit-failure",
            received_at=NOW,
        )

    assert isinstance(exc_info.value.__cause__, RuntimeError)
    assert str(exc_info.value.__cause__) == "ingestion failed"


def test_malformed_accepted_ingestion_result_fails_closed(monkeypatch):
    ledger = InMemoryAuditLedger()
    pipeline = make_pipeline(ledger=ledger)

    malformed_result = IngestionResult(
        status=IngestionStatus.ACCEPTED,
        measurement=None,
        assessment=None,
        errors=(),
        received_at=NOW,
    )

    monkeypatch.setattr(
        TelemetryIngestionBoundary,
        "ingest_mapping",
        lambda self, payload, *, received_at: malformed_result,
    )

    with pytest.raises(TypeError, match="MeasurementRecord"):
        pipeline.process_telemetry(
            measurement_payload(),
            correlation_id="malformed-result",
            received_at=NOW,
        )

    assert len(ledger.events) == 1
    assert ledger.events[0].event_type == "telemetry.ingestion.failed"
    assert ledger.verify()


def test_unknown_ingestion_status_fails_closed_and_is_audited(monkeypatch):
    ledger = InMemoryAuditLedger()
    pipeline = make_pipeline(ledger=ledger)

    invalid_result = IngestionResult(
        status="unexpected",
        measurement=None,
        assessment=None,
        errors=(),
        received_at=NOW,
    )

    monkeypatch.setattr(
        TelemetryIngestionBoundary,
        "ingest_mapping",
        lambda self, payload, *, received_at: invalid_result,
    )

    with pytest.raises(TypeError, match="unsupported status"):
        pipeline.process_telemetry(
            measurement_payload(),
            correlation_id="unknown-status",
            received_at=NOW,
        )

    assert len(ledger.events) == 1
    assert ledger.events[0].event_type == "telemetry.ingestion.failed"
    assert ledger.verify()


def test_audit_append_must_return_audit_event():
    class InvalidReturnLedger:
        def append(self, **kwargs):
            return "not-an-audit-event"

    pipeline = make_pipeline(ledger=InvalidReturnLedger())

    with pytest.raises(TypeError, match="must return an AuditEvent"):
        pipeline.process_telemetry(
            measurement_payload(),
            correlation_id="invalid-audit-return",
            received_at=NOW,
        )


def test_process_events_consumes_generator_once():
    pipeline = make_pipeline()
    consumed = []

    def event_generator():
        for event in (
            make_event("generator-event-001"),
            make_event(
                "generator-event-002",
                event_time=NOW + timedelta(seconds=20),
            ),
        ):
            consumed.append(event.event_id)
            yield event

    result = pipeline.process_events(
        event_generator(),
        correlation_id="generator-events-001",
        completed_at=NOW,
    )

    assert result.correlation.input_event_count == 2
    assert consumed == ["generator-event-001", "generator-event-002"]


def test_invalid_event_item_fails_and_is_audited():
    ledger = InMemoryAuditLedger()
    pipeline = make_pipeline(ledger=ledger)

    events = [
        make_event("valid-event"),
        "not-an-event",
    ]

    with pytest.raises(TypeError):
        pipeline.process_events(
            events,
            correlation_id="invalid-event-item",
            completed_at=NOW,
        )

    assert len(ledger.events) == 1
    assert ledger.events[0].event_type == "events.correlation.failed"
    assert ledger.verify()


def test_process_telemetry_with_default_generated_correlation_id():
    ledger = InMemoryAuditLedger()
    pipeline = make_pipeline(ledger=ledger)

    result = pipeline.process_telemetry(
        measurement_payload(),
        received_at=NOW,
    )

    assert result.status == ProcessingStatus.ACCEPTED
    assert result.correlation_id.startswith("run-")
    assert len(ledger.events) == 1
    assert ledger.events[0].correlation_id == result.correlation_id
    assert ledger.verify()


def test_process_events_with_empty_iterable():
    ledger = InMemoryAuditLedger()
    pipeline = make_pipeline(ledger=ledger)

    result = pipeline.process_events(
        [],
        correlation_id="empty-events-run",
        completed_at=NOW,
    )

    assert result.status == ProcessingStatus.CORRELATED
    assert result.correlation.input_event_count == 0
    assert len(result.correlation.groups) == 0
    assert len(result.correlation.ungrouped_event_ids) == 0
    assert len(ledger.events) == 1
    assert ledger.events[0].event_type == "events.correlation.completed"
    assert ledger.verify()


def test_process_events_with_default_generated_correlation_and_completed_at():
    ledger = InMemoryAuditLedger()
    pipeline = make_pipeline(ledger=ledger)

    events = [make_event("event-default-test")]
    result = pipeline.process_events(events)

    assert result.status == ProcessingStatus.CORRELATED
    assert result.correlation_id.startswith("run-")
    assert result.completed_at.tzinfo is not None
    assert len(ledger.events) == 1
    assert ledger.events[0].correlation_id == result.correlation_id
    assert ledger.verify()


def test_pipeline_integration_with_sqlite_audit_ledger(tmp_path):
    from gridguard.audit_storage import SQLiteAuditLedger

    db_path = tmp_path / "pipeline_audit.db"
    with SQLiteAuditLedger(db_path) as sqlite_ledger:
        pipeline = make_pipeline(ledger=sqlite_ledger)

        # 1. Process Telemetry
        telemetry_result = pipeline.process_telemetry(
            measurement_payload(measurement_id="sqlite-m-001"),
            correlation_id="sqlite-pipeline-corr-001",
            received_at=NOW,
        )
        assert telemetry_result.status == ProcessingStatus.ACCEPTED

        # 2. Process Events
        events = [
            make_event("sqlite-ev-001", event_time=NOW),
            make_event("sqlite-ev-002", event_time=NOW + timedelta(seconds=15)),
        ]
        event_result = pipeline.process_events(
            events,
            correlation_id="sqlite-pipeline-corr-002",
            completed_at=NOW,
        )
        assert event_result.status == ProcessingStatus.CORRELATED
        assert len(event_result.correlation.groups) == 1

        # Verify SQLite Ledger State and Cryptographic Chain
        assert len(sqlite_ledger.events) == 2
        assert sqlite_ledger.verify()
