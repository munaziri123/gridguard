"""Deterministic, policy-driven telemetry quality and freshness assessment.

This module preserves source evidence and reports policy findings. It does not
repair timestamps, authenticate a source, infer physical grid state, or authorize
control actions. Operational eligibility is a conservative screening result,
not an authorization to operate equipment.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from pydantic import (
    BaseModel,
    ConfigDict,
    StrictBool,
    StrictStr,
    field_validator,
    model_validator,
)

from gridguard.contracts import DataQuality, MeasurementRecord, TrustLevel


class AssessmentStatus(StrEnum):
    """Overall assessment severity; never a switching/protection command."""

    ACCEPTABLE = "acceptable"
    DEGRADED = "degraded"
    REJECTED = "rejected"


class QualityFinding(StrEnum):
    """Stable machine-readable findings from one quality assessment."""

    SOURCE_MARKED_SUSPECT = "source_marked_suspect"
    SOURCE_MARKED_INVALID = "source_marked_invalid"
    SOURCE_MARKED_ESTIMATED = "source_marked_estimated"
    SOURCE_MARKED_MISSING = "source_marked_missing"
    SOURCE_TRUST_UNKNOWN = "source_trust_unknown"
    SOURCE_TRUST_SUSPECT = "source_trust_suspect"
    SOURCE_UNTRUSTED = "source_untrusted"
    STALE_MEASUREMENT = "stale_measurement"
    FUTURE_EVENT_TIME = "future_event_time"
    LATE_INGESTION = "late_ingestion"
    INGESTION_PRECEDES_EVENT = "ingestion_precedes_event"
    CLOCK_SKEW_SUSPECTED = "clock_skew_suspected"


# Keep severity and eligibility classification in one place so policy output
# and independently constructed QualityAssessment objects cannot disagree.
_REJECTION_FINDINGS = frozenset(
    {
        QualityFinding.SOURCE_MARKED_INVALID,
        QualityFinding.SOURCE_UNTRUSTED,
        QualityFinding.FUTURE_EVENT_TIME,
    }
)
_ANALYTICS_BLOCKING_FINDINGS = frozenset(
    {
        QualityFinding.SOURCE_MARKED_INVALID,
        QualityFinding.SOURCE_MARKED_MISSING,
        QualityFinding.SOURCE_UNTRUSTED,
        QualityFinding.FUTURE_EVENT_TIME,
    }
)
_OPERATIONAL_BLOCKING_FINDINGS = frozenset(
    {
        QualityFinding.SOURCE_MARKED_INVALID,
        QualityFinding.SOURCE_MARKED_MISSING,
        QualityFinding.SOURCE_UNTRUSTED,
        QualityFinding.FUTURE_EVENT_TIME,
        QualityFinding.SOURCE_MARKED_SUSPECT,
        QualityFinding.SOURCE_MARKED_ESTIMATED,
        QualityFinding.SOURCE_TRUST_UNKNOWN,
        QualityFinding.SOURCE_TRUST_SUSPECT,
        QualityFinding.STALE_MEASUREMENT,
        QualityFinding.LATE_INGESTION,
        QualityFinding.INGESTION_PRECEDES_EVENT,
        QualityFinding.CLOCK_SKEW_SUSPECTED,
    }
)


class QualityPolicyConfig(BaseModel):
    """Explicit thresholds for assessing a configured class of telemetry.

    ``max_event_age`` and ``max_ingestion_delay`` must be positive. The future
    timestamp and clock-skew tolerances may be zero. Thresholds are inclusive:
    a finding is emitted only when a measured duration is strictly beyond its
    configured limit. Signal-specific production policies should be configured
    from utility requirements rather than using one threshold for every signal.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, validate_default=True)

    max_event_age: timedelta
    max_future_skew: timedelta = timedelta(seconds=5)
    max_ingestion_delay: timedelta
    max_clock_skew: timedelta = timedelta(seconds=5)

    @field_validator(
        "max_event_age",
        "max_future_skew",
        "max_ingestion_delay",
        "max_clock_skew",
        mode="before",
    )
    @classmethod
    def require_timedelta(cls, value: object) -> object:
        if not isinstance(value, timedelta):
            raise ValueError("Quality thresholds must be datetime.timedelta values.")
        return value

    @field_validator("max_event_age", "max_ingestion_delay")
    @classmethod
    def require_positive_duration(cls, value: timedelta) -> timedelta:
        if value <= timedelta(0):
            raise ValueError("This duration must be greater than zero.")
        return value

    @field_validator("max_future_skew", "max_clock_skew")
    @classmethod
    def require_nonnegative_duration(cls, value: timedelta) -> timedelta:
        if value < timedelta(0):
            raise ValueError("This duration must not be negative.")
        return value


class QualityAssessment(BaseModel):
    """Immutable and internally consistent assessment output."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    measurement_id: StrictStr
    evaluated_at: datetime
    status: AssessmentStatus
    findings: tuple[QualityFinding, ...]
    event_age_seconds: float
    ingestion_delay_seconds: float
    eligible_for_analytics: StrictBool
    eligible_for_operational_decision: StrictBool
    explanation: StrictStr

    @field_validator("measurement_id")
    @classmethod
    def require_measurement_id(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("measurement_id must not be empty.")
        return value

    @field_validator("evaluated_at")
    @classmethod
    def require_utc_evaluation_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("evaluated_at must include an explicit timezone.")
        return value.astimezone(UTC)

    @field_validator("event_age_seconds", "ingestion_delay_seconds")
    @classmethod
    def require_finite_metrics(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("Assessment time metrics must be finite.")
        return value

    @field_validator("findings")
    @classmethod
    def require_unique_findings(
        cls, value: tuple[QualityFinding, ...]
    ) -> tuple[QualityFinding, ...]:
        if len(value) != len(set(value)):
            raise ValueError("Assessment findings must not contain duplicates.")
        return value

    @model_validator(mode="after")
    def validate_eligibility_consistency(self) -> QualityAssessment:
        if self.eligible_for_operational_decision and not self.eligible_for_analytics:
            raise ValueError(
                "Operational eligibility cannot be true when analytics eligibility is false."
            )
        finding_set = set(self.findings)
        has_rejection_finding = bool(finding_set & _REJECTION_FINDINGS)

        if self.status == AssessmentStatus.ACCEPTABLE and finding_set:
            raise ValueError("An acceptable assessment must not contain findings.")
        if self.status == AssessmentStatus.DEGRADED and (not finding_set or has_rejection_finding):
            raise ValueError(
                "A degraded assessment requires findings and must not contain rejection findings."
            )
        if self.status == AssessmentStatus.REJECTED and not has_rejection_finding:
            raise ValueError("A rejected assessment must contain a rejection finding.")

        expected_analytics_eligibility = not bool(finding_set & _ANALYTICS_BLOCKING_FINDINGS)
        expected_operational_eligibility = self.status == AssessmentStatus.ACCEPTABLE and not bool(
            finding_set & _OPERATIONAL_BLOCKING_FINDINGS
        )
        if self.eligible_for_analytics != expected_analytics_eligibility:
            raise ValueError("Analytics eligibility is inconsistent with assessment findings.")
        if self.eligible_for_operational_decision != expected_operational_eligibility:
            raise ValueError(
                "Operational eligibility is inconsistent with assessment status and findings."
            )
        return self


@dataclass(frozen=True, slots=True)
class MeasurementQualityPolicy:
    """Deterministic assessment policy for normalized measurement records."""

    config: QualityPolicyConfig

    def __post_init__(self) -> None:
        if not isinstance(self.config, QualityPolicyConfig):
            raise TypeError("config must be a QualityPolicyConfig instance.")

    def assess(
        self,
        measurement: MeasurementRecord,
        *,
        evaluated_at: datetime,
    ) -> QualityAssessment:
        """Assess a measurement at an explicit instant, without mutating it.

        Policy defaults:
        * Invalid, untrusted, or excessively future-dated records are rejected.
        * Estimated values are degraded, analytics-eligible, and never
          operationally eligible under this generic policy.
        * Missing, suspect, unknown-trust, stale, late, and clock-anomalous
          records are degraded unless a rejection condition also applies.
        * Analytics eligibility is a broad inclusion gate, not a guarantee that
          a particular model or use case should consume the value.
        """
        if not isinstance(measurement, MeasurementRecord):
            raise TypeError("measurement must be a MeasurementRecord instance.")
        if not isinstance(evaluated_at, datetime):
            raise TypeError("evaluated_at must be a datetime instance.")
        if evaluated_at.tzinfo is None or evaluated_at.utcoffset() is None:
            raise ValueError("evaluated_at must include an explicit timezone.")

        evaluation_time = evaluated_at.astimezone(UTC)
        event_time = measurement.event_time
        ingestion_time = measurement.ingested_at
        event_age = (evaluation_time - event_time).total_seconds()
        ingestion_delay = (ingestion_time - event_time).total_seconds()
        findings: list[QualityFinding] = []

        quality_findings = {
            DataQuality.SUSPECT: QualityFinding.SOURCE_MARKED_SUSPECT,
            DataQuality.INVALID: QualityFinding.SOURCE_MARKED_INVALID,
            DataQuality.ESTIMATED: QualityFinding.SOURCE_MARKED_ESTIMATED,
            DataQuality.MISSING: QualityFinding.SOURCE_MARKED_MISSING,
        }
        quality_finding = quality_findings.get(measurement.quality)
        if quality_finding is not None:
            findings.append(quality_finding)

        trust_findings = {
            TrustLevel.UNKNOWN: QualityFinding.SOURCE_TRUST_UNKNOWN,
            TrustLevel.SUSPECT: QualityFinding.SOURCE_TRUST_SUSPECT,
            TrustLevel.UNTRUSTED: QualityFinding.SOURCE_UNTRUSTED,
        }
        trust_finding = trust_findings.get(measurement.trust)
        if trust_finding is not None:
            findings.append(trust_finding)

        if event_time > evaluation_time + self.config.max_future_skew:
            findings.append(QualityFinding.FUTURE_EVENT_TIME)
        if event_age > self.config.max_event_age.total_seconds():
            findings.append(QualityFinding.STALE_MEASUREMENT)
        if ingestion_delay > self.config.max_ingestion_delay.total_seconds():
            findings.append(QualityFinding.LATE_INGESTION)
        if ingestion_delay < 0:
            findings.append(QualityFinding.INGESTION_PRECEDES_EVENT)
            if abs(ingestion_delay) > self.config.max_clock_skew.total_seconds():
                findings.append(QualityFinding.CLOCK_SKEW_SUSPECTED)

        finding_set = set(findings)
        if finding_set & _REJECTION_FINDINGS:
            status = AssessmentStatus.REJECTED
        elif finding_set:
            status = AssessmentStatus.DEGRADED
        else:
            status = AssessmentStatus.ACCEPTABLE

        # Estimated and suspect values remain available to analytics but never
        # pass this generic operational screening policy.
        analytics_eligible = not bool(finding_set & _ANALYTICS_BLOCKING_FINDINGS)
        operational_eligible = status == AssessmentStatus.ACCEPTABLE and not bool(
            finding_set & _OPERATIONAL_BLOCKING_FINDINGS
        )

        explanation = (
            "No configured quality or timing thresholds were breached."
            if not findings
            else "Assessment findings: "
            + ", ".join(finding.value for finding in findings)
            + ". Review findings before operational use."
        )

        return QualityAssessment(
            measurement_id=measurement.measurement_id,
            evaluated_at=evaluation_time,
            status=status,
            findings=tuple(findings),
            event_age_seconds=event_age,
            ingestion_delay_seconds=ingestion_delay,
            eligible_for_analytics=analytics_eligible,
            eligible_for_operational_decision=operational_eligible,
            explanation=explanation,
        )
