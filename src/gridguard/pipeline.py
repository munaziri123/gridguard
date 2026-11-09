"""Orchestration for GRIDGUARD AI telemetry and event processing.

This layer coordinates existing validation, quality, correlation, and audit
components. It does not infer events from measurements or issue grid controls.
A processing operation is only returned as successful after its audit record
has been appended successfully.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Protocol
from uuid import uuid4

from gridguard.audit import AuditEvent
from gridguard.correlation import CorrelationConfig, CorrelationResult, correlate_events
from gridguard.ingestion import IngestionResult, IngestionStatus, TelemetryIngestionBoundary


class AuditLedger(Protocol):
    """Minimum append contract required from an audit ledger implementation."""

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
    """Telemetry ingestion outcome and the audit event that records it."""

    processing_id: str
    correlation_id: str
    completed_at: datetime
    status: ProcessingStatus
    ingestion: IngestionResult
    audit_event: AuditEvent


@dataclass(frozen=True, slots=True)
class EventProcessingResult:
    """Event correlation outcome and the audit event that records it."""

    processing_id: str
    correlation_id: str
    completed_at: datetime
    status: ProcessingStatus
    correlation: CorrelationResult
    audit_event: AuditEvent


@dataclass(frozen=True, slots=True)
class ProcessingPipeline:
    """Coordinate ingestion/correlation and append tamper-evident audit records.

    ``audit_ledger`` may be an InMemoryAuditLedger or SQLiteAuditLedger. The
    pipeline depends only on their shared append interface.
    """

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
        """Validate one telemetry payload, reuse its assessment, and audit it.

        Mapping payloads use ``ingest_mapping``; text/bytes use ``ingest_json``.
        Other payload types are passed to the boundary so it can return its
        normal sanitized rejection result.
        """
        completed_at = self._utc_now()
        processing_id = self._new_id("proc-")
        audit_correlation_id = correlation_id or self._new_id("run-")

        if isinstance(payload, Mapping):
            ingestion = self.ingestion_boundary.ingest_mapping(payload, received_at=received_at)
        else:
            ingestion = self.ingestion_boundary.ingest_json(payload, received_at=received_at)

        if ingestion.status == IngestionStatus.REJECTED_VALIDATION:
            status = ProcessingStatus.REJECTED
            event_type = "telemetry.ingestion.rejected"
            measurement = None
            audit_payload: dict[str, Any] = {
                "processing_id": processing_id,
                "ingestion_status": ingestion.status.value,
                "error_codes": [error.code.value for error in ingestion.errors],
                "error_count": len(ingestion.errors),
            }
            subject_id = processing_id
        else:
            measurement = ingestion.measurement
            assessment = ingestion.assessment
            # The boundary guarantees both values for accepted results. Guard
            # this invariant explicitly so a broken adapter cannot be audited
            # as a successful operation.
            if measurement is None or assessment is None:
                raise RuntimeError("Accepted ingestion result is missing its record or assessment.")

            status = (
                ProcessingStatus.ACCEPTED
                if ingestion.status == IngestionStatus.ACCEPTED
                else ProcessingStatus.ACCEPTED_WITH_FINDINGS
            )
            event_type = "telemetry.ingestion.accepted"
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

        # Do not catch audit exceptions: callers must see that the operation
        # could not be durably recorded. No success result is returned.
        audit_event = self.audit_ledger.append(
            occurred_at=completed_at,
            event_type=event_type,
            actor_id=self.actor_id,
            correlation_id=audit_correlation_id,
            subject_type="measurement" if measurement is not None else "telemetry_processing",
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
        events: Any,
        *,
        completed_at: datetime | None = None,
        correlation_id: str | None = None,
    ) -> EventProcessingResult:
        """Correlate validated EventRecord objects and audit the result.

        Correlation failures are recorded as sanitized failure events before
        the original exception is re-raised. If that audit append also fails,
        the audit exception is raised with the processing exception as cause.
        """
        timestamp = self._normalize_time(completed_at or self._utc_now())
        processing_id = self._new_id("proc-")
        audit_correlation_id = correlation_id or self._new_id("run-")

        try:
            materialized = tuple(events)
            correlation = correlate_events(
                materialized,
                config=self.correlation_config,
            )
        except Exception as processing_error:
            try:
                self.audit_ledger.append(
                    occurred_at=timestamp,
                    event_type="events.correlation.failed",
                    actor_id=self.actor_id,
                    correlation_id=audit_correlation_id,
                    subject_type="event_processing",
                    subject_id=processing_id,
                    payload={
                        "processing_id": processing_id,
                        "error_type": type(processing_error).__name__,
                    },
                )
            except Exception as audit_error:
                raise audit_error from processing_error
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
        audit_event = self.audit_ledger.append(
            occurred_at=timestamp,
            event_type="events.correlation.completed",
            actor_id=self.actor_id,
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
