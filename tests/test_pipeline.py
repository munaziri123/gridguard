from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from gridguard.audit import InMemoryAuditLedger
from gridguard.contracts import (
    AssetReference,
    DataQuality,
    EventRecord,
    MeasurementUnit,
    TrustLevel,
)
from gridguard.correlation import CorrelationConfig
from gridguard.ingestion import TelemetryIngestionBoundary
from gridguard.pipeline import ProcessingPipeline, ProcessingStatus
from gridguard.quality import MeasurementQualityPolicy, QualityPolicyConfig

NOW = datetime(2026, 10, 30, 12, 0, tzinfo=UTC)


def make_pipeline(*, ledger=None) -> ProcessingPipeline:
    policy = MeasurementQualityPolicy(
        config=QualityPolicyConfig(
            max_event_age=timedelta(minutes=10),
            max_ingestion_delay=timedelta(minutes=2),
        )
    )
    boundary = TelemetryIngestionBoundary(quality_policy=policy)
    return ProcessingPipeline(
        ingestion_boundary=boundary,
        audit_ledger=ledger or InMemoryAuditLedger(),
        actor_id="gridguard-test",
        correlation_config=CorrelationConfig(),
    )


def measurement_payload(**overrides):
    payload = {
        "measurement_id": "measurement-001",
        "asset": {
            "asset_id": "transformer-001",
            "asset_type": "transformer",
            "network_id": "network-001",
        },
        "signal_id": "temperature",
        "value": 42.5,
        "unit": MeasurementUnit.DEGREE_CELSIUS.value,
        "event_time": NOW.isoformat(),
        "ingested_at": NOW.isoformat(),
        "source_id": "scada-source-001",
        "quality": DataQuality.VALID.value,
        "trust": TrustLevel.TRUSTED.value,
    }
    payload.update(overrides)
    return payload


def make_event(event_id: str, *, observed_at: datetime = NOW) -> EventRecord:
    return EventRecord(
        event_id=event_id,
        event_type="protection.trip",
        source_id="relay-001",
        event_time=NOW,
        observed_at=observed_at,
        asset=AssetReference(
            asset_id="breaker-001",
            asset_type="circuit_breaker",
            network_id="network-001",
        ),
        description=f"Protection event {event_id}",
    )


def test_process_telemetry_accepts_mapping_and_audits_without_raw_value():
    ledger = InMemoryAuditLedger()
    pipeline = make_pipeline(ledger=ledger)

    result = pipeline.process_telemetry(
        measurement_payload(), received_at=NOW, correlation_id="run-fixed"
    )

    assert result.status == ProcessingStatus.ACCEPTED
    assert result.ingestion.accepted
    assert result.correlation_id == "run-fixed"
    assert result.audit_event.event_type == "telemetry.ingestion.accepted"
    assert result.audit_event.subject_type == "measurement"
    assert result.audit_event.subject_id == "measurement-001"
    assert result.audit_event.payload_json.find("42.5") == -1
    assert ledger.verify()


def test_process_telemetry_accepts_json_payload():
    pipeline = make_pipeline()
    result = pipeline.process_telemetry(
        json.dumps(measurement_payload()),
        received_at=NOW,
    )

    assert result.status == ProcessingStatus.ACCEPTED
    assert result.ingestion.measurement.measurement_id == "measurement-001"


def test_process_telemetry_records_quality_findings():
    pipeline = make_pipeline()
    payload = measurement_payload(
        quality=DataQuality.ESTIMATED.value,
        trust=TrustLevel.TRUSTED.value,
    )

    result = pipeline.process_telemetry(payload, received_at=NOW)

    assert result.status == ProcessingStatus.ACCEPTED_WITH_FINDINGS
    assert result.ingestion.assessment.findings
    assert result.audit_event.payload_json.find("source_marked_estimated") != -1


def test_process_telemetry_rejects_invalid_payload_and_audits_rejection():
    ledger = InMemoryAuditLedger()
    pipeline = make_pipeline(ledger=ledger)

    result = pipeline.process_telemetry(
        {"measurement_id": "bad-payload"},
        received_at=NOW,
    )

    assert result.status == ProcessingStatus.REJECTED
    assert not result.ingestion.accepted
    assert result.audit_event.event_type == "telemetry.ingestion.rejected"
    assert result.audit_event.subject_type == "telemetry_processing"
    assert result.audit_event.payload_json.find("measurement-001") == -1
    assert ledger.verify()


def test_process_telemetry_does_not_return_success_if_audit_fails():
    class FailingLedger:
        def append(self, **kwargs):
            raise OSError("audit storage unavailable")

    pipeline = make_pipeline(ledger=FailingLedger())

    with pytest.raises(OSError, match="audit storage unavailable"):
        pipeline.process_telemetry(measurement_payload(), received_at=NOW)


def test_process_events_correlates_and_audits_result():
    ledger = InMemoryAuditLedger()
    pipeline = make_pipeline(ledger=ledger)

    result = pipeline.process_events(
        [make_event("event-001"), make_event("event-002")],
        completed_at=NOW,
        correlation_id="event-run-001",
    )

    assert result.status == ProcessingStatus.CORRELATED
    assert result.correlation.input_event_count == 2
    assert len(result.correlation.groups) == 1
    assert result.audit_event.event_type == "events.correlation.completed"
    assert result.audit_event.correlation_id == "event-run-001"
    assert ledger.verify()


def test_process_events_audits_ungrouped_events():
    pipeline = make_pipeline()

    result = pipeline.process_events(
        [make_event("event-alone")],
        completed_at=NOW,
    )

    assert result.status == ProcessingStatus.CORRELATED
    assert result.correlation.groups == ()
    assert result.correlation.ungrouped_event_ids == ("event-alone",)


def test_process_events_audits_failure_then_reraises_original_error():
    ledger = InMemoryAuditLedger()
    pipeline = make_pipeline(ledger=ledger)

    with pytest.raises(ValueError, match="unique"):
        pipeline.process_events(
            [make_event("duplicate-event"), make_event("duplicate-event")],
            completed_at=NOW,
        )

    assert len(ledger.events) == 1
    assert ledger.events[0].event_type == "events.correlation.failed"
    assert "duplicate-event" not in ledger.events[0].payload_json
    assert ledger.verify()


def test_process_events_raises_audit_failure_chained_from_processing_failure():
    class FailingLedger:
        def append(self, **kwargs):
            raise OSError("audit storage unavailable")

    pipeline = make_pipeline(ledger=FailingLedger())

    with pytest.raises(OSError, match="audit storage unavailable") as exc_info:
        pipeline.process_events(
            [make_event("duplicate-event"), make_event("duplicate-event")],
            completed_at=NOW,
        )

    assert isinstance(exc_info.value.__cause__, ValueError)


def test_process_events_rejects_naive_completion_timestamp():
    pipeline = make_pipeline()

    with pytest.raises(ValueError, match="explicit timezone"):
        pipeline.process_events([], completed_at=datetime(2026, 10, 30, 12, 0))
