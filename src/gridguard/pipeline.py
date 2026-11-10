"""Orchestration for GRIDGUARD AI telemetry and event processing.

This module coordinates ingestion, quality assessment, event correlation,
and audit recording through a single processing entry point. It does not
perform transport-level security, SCADA protocol adaptation, durable storage
of measurements, or automated control actions.

Processing guarantees
---------------------
* Every successful telemetry or event operation produces exactly one
  audit record.
* Every processing failure that reaches the pipeline boundary is audited
  before the exception is re-raised, unless the audit ledger itself is
  unavailable.
* When both processing and audit fail, the audit error is raised with
  the processing error chained as its ``__cause__``.
* The pipeline never silently discards a processing or audit failure.
* Audit payloads never contain raw measurement values. Only metadata
  (measurement ID, source ID, assessment status, findings, eligibility)
  is recorded.
* Quality assessments performed by the ingestion boundary are reused;
  the pipeline does not re-assess accepted measurements.
* Ingestion results are validated for internal consistency before
  processing continues. Malformed results cause the pipeline to fail
  closed.
* Correlation results are deterministic for the same input events and
  configuration.

Error handling
--------------
* ``process_telemetry`` may raise ``ValueError`` for invalid correlation
  IDs or timestamps, ``TypeError`` for unsupported ingestion results, or
  any exception from the ingestion boundary or audit ledger.
* ``process_events`` may raise ``ValueError`` for invalid correlation
  IDs, timestamps, or duplicate events, ``TypeError`` for non-EventRecord
  inputs, or any exception from the correlation engine or audit ledger.
* In both methods, audit failures during error recording produce a
  chained exception: the audit error wraps the original processing error
  as ``__cause__``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Protocol
from uuid import uuid4

from gridguard.audit import AuditEvent
from gridguard.contracts import EventRecord, MeasurementRecord
from gridguard.correlation import (
    CorrelationConfig,
    CorrelationResult,
    correlate_events,
)
from gridguard.ingestion import (
    IngestionResult,
    IngestionStatus,
    TelemetryIngestionBoundary,
)
from gridguard.quality import QualityAssessment


class AuditLedger(Protocol):
    """Minimum append contract required from an audit ledger."""

    def append(
        self,
        *,
        occurred_at: datetime,
        event_type: str,
        actor_id: str,
        correlation_id: str,
        subject_type: str,
        subject_id: str,
        payload: Mapping[str, Any],
        event_id: str | None = None,
    ) -> AuditEvent: ...


class ProcessingStatus(StrEnum):
    """Stable outcome labels for orchestration operations."""

    ACCEPTED = "accepted"
    ACCEPTED_WITH_FINDINGS = "accepted_with_findings"
    REJECTED = "rejected"
    CORRELATED = "correlated"


@dataclass(frozen=True, slots=True)
class TelemetryProcessingResult:
    processing_id: str
    correlation_id: str
    completed_at: datetime
    status: ProcessingStatus
    ingestion: IngestionResult
    audit_event: AuditEvent


@dataclass(frozen=True, slots=True)
class EventProcessingResult:
    processing_id: str
    correlation_id: str
    completed_at: datetime
    status: ProcessingStatus
    correlation: CorrelationResult
    audit_event: AuditEvent


@dataclass(frozen=True, slots=True)
class ProcessingPipeline:
    ingestion_boundary: TelemetryIngestionBoundary
    audit_ledger: AuditLedger
    actor_id: str = "gridguard-pipeline"
    correlation_config: CorrelationConfig | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.ingestion_boundary, TelemetryIngestionBoundary):
            raise TypeError("ingestion_boundary must be a TelemetryIngestionBoundary.")
        if not callable(getattr(self.audit_ledger, "append", None)):
            raise TypeError("audit_ledger must provide an append method.")
        if not isinstance(self.actor_id, str) or not self.actor_id.strip():
            raise ValueError("actor_id must be a non-empty string.")
        if self.correlation_config is not None and not isinstance(
            self.correlation_config, CorrelationConfig
        ):
            raise TypeError("correlation_config must be a CorrelationConfig or None.")

    def process_telemetry(
        self,
        payload: Any,
        *,
        received_at: datetime,
        correlation_id: str | None = None,
    ) -> TelemetryProcessingResult:
        """Ingest telemetry, reuse its assessment, and audit the outcome."""
        processing_id = self._new_id("proc-")
        audit_correlation_id = self._resolve_correlation_id(correlation_id)

        try:
            if isinstance(payload, Mapping):
                ingestion = self.ingestion_boundary.ingest_mapping(
                    payload,
                    received_at=received_at,
                )
            else:
                ingestion = self.ingestion_boundary.ingest_json(
                    payload,
                    received_at=received_at,
                )

            self._validate_ingestion_result(ingestion)

        except Exception as processing_error:
            self._audit_processing_failure(
                occurred_at=self._utc_now(),
                event_type="telemetry.ingestion.failed",
                processing_id=processing_id,
                correlation_id=audit_correlation_id,
                subject_type="telemetry_processing",
                error=processing_error,
            )
            raise

        completed_at = self._utc_now()

        if ingestion.status is IngestionStatus.REJECTED_VALIDATION:
            status = ProcessingStatus.REJECTED
            event_type = "telemetry.ingestion.rejected"
            subject_type = "telemetry_processing"
            subject_id = processing_id
            audit_payload = {
                "processing_id": processing_id,
                "ingestion_status": ingestion.status.value,
                "error_codes": [error.code.value for error in ingestion.errors],
                "error_count": len(ingestion.errors),
            }
        else:
            measurement = ingestion.measurement
            assessment = ingestion.assessment

            if ingestion.status is IngestionStatus.ACCEPTED:
                status = ProcessingStatus.ACCEPTED
            elif ingestion.status is IngestionStatus.ACCEPTED_WITH_FINDINGS:
                status = ProcessingStatus.ACCEPTED_WITH_FINDINGS
            else:
                error = TypeError("Unsupported ingestion status.")
                self._audit_processing_failure(
                    occurred_at=completed_at,
                    event_type="telemetry.ingestion.failed",
                    processing_id=processing_id,
                    correlation_id=audit_correlation_id,
                    subject_type="telemetry_processing",
                    error=error,
                )
                raise error

            event_type = "telemetry.ingestion.accepted"
            subject_type = "measurement"
            subject_id = measurement.measurement_id
            audit_payload = {
                "processing_id": processing_id,
                "ingestion_status": ingestion.status.value,
                "measurement_id": measurement.measurement_id,
                "source_id": measurement.source_id,
                "asset_id": measurement.asset.asset_id,
                "network_id": measurement.asset.network_id,
                "assessment_status": assessment.status.value,
                "findings": [finding.value for finding in assessment.findings],
                "eligible_for_analytics": assessment.eligible_for_analytics,
                "eligible_for_operational_decision": (assessment.eligible_for_operational_decision),
            }

        audit_event = self._append_audit(
            occurred_at=completed_at,
            event_type=event_type,
            correlation_id=audit_correlation_id,
            subject_type=subject_type,
            subject_id=subject_id,
            payload=audit_payload,
        )

        return TelemetryProcessingResult(
            processing_id=processing_id,
            correlation_id=audit_correlation_id,
            completed_at=completed_at,
            status=status,
            ingestion=ingestion,
            audit_event=audit_event,
        )

    def process_events(
        self,
        events: Iterable[EventRecord],
        *,
        completed_at: datetime | None = None,
        correlation_id: str | None = None,
    ) -> EventProcessingResult:
        """Correlate supplied events and audit the outcome."""
        timestamp = self._normalize_time(
            completed_at if completed_at is not None else self._utc_now()
        )
        processing_id = self._new_id("proc-")
        audit_correlation_id = self._resolve_correlation_id(correlation_id)

        try:
            if isinstance(events, (str, bytes, Mapping)):
                raise TypeError("events must be an iterable of EventRecord objects.")

            materialized = tuple(events)
            if any(not isinstance(event, EventRecord) for event in materialized):
                raise TypeError("Every item in events must be an EventRecord.")

            correlation = correlate_events(
                materialized,
                config=self.correlation_config,
            )
        except Exception as processing_error:
            self._audit_processing_failure(
                occurred_at=timestamp,
                event_type="events.correlation.failed",
                processing_id=processing_id,
                correlation_id=audit_correlation_id,
                subject_type="event_processing",
                error=processing_error,
            )
            raise

        audit_payload = {
            "processing_id": processing_id,
            "input_event_count": correlation.input_event_count,
            "correlated_group_count": len(correlation.groups),
            "ungrouped_event_count": len(correlation.ungrouped_event_ids),
            "groups": [
                {
                    "group_id": group.group_id,
                    "event_ids": list(group.event_ids),
                    "link_count": len(group.links),
                    "root_cause": None,
                }
                for group in correlation.groups
            ],
            "ungrouped_event_ids": list(correlation.ungrouped_event_ids),
        }

        audit_event = self._append_audit(
            occurred_at=timestamp,
            event_type="events.correlation.completed",
            correlation_id=audit_correlation_id,
            subject_type="event_processing",
            subject_id=processing_id,
            payload=audit_payload,
        )

        return EventProcessingResult(
            processing_id=processing_id,
            correlation_id=audit_correlation_id,
            completed_at=timestamp,
            status=ProcessingStatus.CORRELATED,
            correlation=correlation,
            audit_event=audit_event,
        )

    @staticmethod
    def _validate_ingestion_result(ingestion: object) -> None:
        if not isinstance(ingestion, IngestionResult):
            raise TypeError("ingestion boundary must return an IngestionResult.")

        if not isinstance(ingestion.status, IngestionStatus):
            raise TypeError("IngestionResult contains an unsupported status.")

        if ingestion.status is IngestionStatus.REJECTED_VALIDATION:
            if ingestion.measurement is not None or ingestion.assessment is not None:
                raise ValueError(
                    "Rejected ingestion results must not contain a measurement or assessment."
                )
            if not ingestion.errors:
                raise ValueError("Rejected ingestion results must contain at least one error.")
            return

        if not isinstance(ingestion.measurement, MeasurementRecord):
            raise TypeError("Accepted ingestion results must contain a MeasurementRecord.")
        if not isinstance(ingestion.assessment, QualityAssessment):
            raise TypeError("Accepted ingestion results must contain a QualityAssessment.")
        if ingestion.errors:
            raise ValueError("Accepted ingestion results must not contain validation errors.")

    def _append_audit(
        self,
        *,
        occurred_at: datetime,
        event_type: str,
        correlation_id: str,
        subject_type: str,
        subject_id: str,
        payload: Mapping[str, Any],
    ) -> AuditEvent:
        event = self.audit_ledger.append(
            occurred_at=occurred_at,
            event_type=event_type,
            actor_id=self.actor_id,
            correlation_id=correlation_id,
            subject_type=subject_type,
            subject_id=subject_id,
            payload=payload,
        )
        if not isinstance(event, AuditEvent):
            raise TypeError("audit_ledger.append must return an AuditEvent.")
        return event

    def _audit_processing_failure(
        self,
        *,
        occurred_at: datetime,
        event_type: str,
        processing_id: str,
        correlation_id: str,
        subject_type: str,
        error: Exception,
    ) -> None:
        try:
            self._append_audit(
                occurred_at=occurred_at,
                event_type=event_type,
                correlation_id=correlation_id,
                subject_type=subject_type,
                subject_id=processing_id,
                payload={
                    "processing_id": processing_id,
                    "error_type": type(error).__name__,
                },
            )
        except Exception as audit_error:
            raise audit_error from error

    @staticmethod
    def _resolve_correlation_id(correlation_id: str | None) -> str:
        if correlation_id is None:
            return ProcessingPipeline._new_id("run-")
        if not isinstance(correlation_id, str) or not correlation_id.strip():
            raise ValueError("correlation_id must be a non-empty string.")
        return correlation_id

    @staticmethod
    def _utc_now() -> datetime:
        return datetime.now(UTC)

    @staticmethod
    def _normalize_time(value: datetime) -> datetime:
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("completed_at must include an explicit timezone.")
        return value.astimezone(UTC)

    @staticmethod
    def _new_id(prefix: str) -> str:
        return f"{prefix}{uuid4().hex}"
