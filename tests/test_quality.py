"""Behavioral tests for GRIDGUARD AI telemetry quality policy."""

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from gridguard.contracts import (
    AssetReference,
    DataQuality,
    MeasurementRecord,
    MeasurementUnit,
    TrustLevel,
)
from gridguard.quality import (
    AssessmentStatus,
    MeasurementQualityPolicy,
    QualityFinding,
    QualityPolicyConfig,
)

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


@pytest.fixture
def policy() -> MeasurementQualityPolicy:
    return MeasurementQualityPolicy(
        QualityPolicyConfig(
            max_event_age=timedelta(minutes=2),
            max_future_skew=timedelta(seconds=5),
            max_ingestion_delay=timedelta(seconds=10),
            max_clock_skew=timedelta(seconds=5),
        )
    )


def make_measurement(
    *,
    event_time: datetime = NOW - timedelta(seconds=5),
    ingested_at: datetime = NOW - timedelta(seconds=4),
    quality: DataQuality = DataQuality.VALID,
    trust: TrustLevel = TrustLevel.TRUSTED,
    value: float | None = 230.0,
    quality_reason: str | None = None,
) -> MeasurementRecord:
    return MeasurementRecord(
        measurement_id="measurement-001",
        asset=AssetReference(
            asset_id="transformer-001",
            asset_type="transformer",
            network_id="network-001",
        ),
        signal_id="voltage.phase_a",
        value=value,
        unit=MeasurementUnit.VOLT,
        event_time=event_time,
        ingested_at=ingested_at,
        source_id="scada-gateway-001",
        quality=quality,
        trust=trust,
        quality_reason=quality_reason,
    )


def test_fresh_trusted_measurement_is_acceptable(
    policy: MeasurementQualityPolicy,
) -> None:
    result = policy.assess(make_measurement(), evaluated_at=NOW)

    assert result.status == AssessmentStatus.ACCEPTABLE
    assert result.findings == ()
    assert result.eligible_for_analytics is True
    assert result.event_age_seconds == 5.0
    assert result.ingestion_delay_seconds == 1.0


def test_stale_measurement_is_degraded(
    policy: MeasurementQualityPolicy,
) -> None:
    measurement = make_measurement(
        event_time=NOW - timedelta(minutes=3),
        ingested_at=NOW - timedelta(minutes=3) + timedelta(seconds=1),
    )

    result = policy.assess(measurement, evaluated_at=NOW)

    assert result.status == AssessmentStatus.DEGRADED
    assert QualityFinding.STALE_MEASUREMENT in result.findings


def test_measurement_exactly_at_age_limit_is_not_stale(
    policy: MeasurementQualityPolicy,
) -> None:
    measurement = make_measurement(
        event_time=NOW - timedelta(minutes=2),
        ingested_at=NOW - timedelta(minutes=2) + timedelta(seconds=1),
    )

    result = policy.assess(measurement, evaluated_at=NOW)

    assert QualityFinding.STALE_MEASUREMENT not in result.findings


def test_late_ingestion_is_degraded(
    policy: MeasurementQualityPolicy,
) -> None:
    measurement = make_measurement(
        event_time=NOW - timedelta(seconds=30),
        ingested_at=NOW - timedelta(seconds=5),
    )

    result = policy.assess(measurement, evaluated_at=NOW)

    assert result.status == AssessmentStatus.DEGRADED
    assert QualityFinding.LATE_INGESTION in result.findings


def test_ingestion_exactly_at_delay_limit_is_not_late(
    policy: MeasurementQualityPolicy,
) -> None:
    measurement = make_measurement(
        event_time=NOW - timedelta(seconds=20),
        ingested_at=NOW - timedelta(seconds=10),
    )

    result = policy.assess(measurement, evaluated_at=NOW)

    assert QualityFinding.LATE_INGESTION not in result.findings


def test_future_event_time_beyond_tolerance_is_rejected(
    policy: MeasurementQualityPolicy,
) -> None:
    measurement = make_measurement(
        event_time=NOW + timedelta(seconds=6),
        ingested_at=NOW + timedelta(seconds=6),
    )

    result = policy.assess(measurement, evaluated_at=NOW)

    assert result.status == AssessmentStatus.REJECTED
    assert QualityFinding.FUTURE_EVENT_TIME in result.findings
    assert result.eligible_for_analytics is False


def test_future_event_time_within_tolerance_is_not_flagged(
    policy: MeasurementQualityPolicy,
) -> None:
    measurement = make_measurement(
        event_time=NOW + timedelta(seconds=5),
        ingested_at=NOW + timedelta(seconds=5),
    )

    result = policy.assess(measurement, evaluated_at=NOW)

    assert QualityFinding.FUTURE_EVENT_TIME not in result.findings


def test_untrusted_source_is_rejected(
    policy: MeasurementQualityPolicy,
) -> None:
    result = policy.assess(
        make_measurement(trust=TrustLevel.UNTRUSTED),
        evaluated_at=NOW,
    )

    assert result.status == AssessmentStatus.REJECTED
    assert QualityFinding.SOURCE_UNTRUSTED in result.findings
    assert result.eligible_for_analytics is False


def test_unknown_source_trust_is_degraded(
    policy: MeasurementQualityPolicy,
) -> None:
    result = policy.assess(
        make_measurement(trust=TrustLevel.UNKNOWN),
        evaluated_at=NOW,
    )

    assert result.status == AssessmentStatus.DEGRADED
    assert QualityFinding.SOURCE_TRUST_UNKNOWN in result.findings


def test_suspect_measurement_is_degraded(
    policy: MeasurementQualityPolicy,
) -> None:
    result = policy.assess(
        make_measurement(
            quality=DataQuality.SUSPECT,
            quality_reason="Source quality flag raised",
        ),
        evaluated_at=NOW,
    )

    assert result.status == AssessmentStatus.DEGRADED
    assert QualityFinding.SOURCE_MARKED_SUSPECT in result.findings


def test_invalid_measurement_is_rejected(
    policy: MeasurementQualityPolicy,
) -> None:
    result = policy.assess(
        make_measurement(
            quality=DataQuality.INVALID,
            quality_reason="Source validation failed",
        ),
        evaluated_at=NOW,
    )

    assert result.status == AssessmentStatus.REJECTED
    assert QualityFinding.SOURCE_MARKED_INVALID in result.findings
    assert result.eligible_for_analytics is False


def test_missing_measurement_is_degraded(
    policy: MeasurementQualityPolicy,
) -> None:
    result = policy.assess(
        make_measurement(
            quality=DataQuality.MISSING,
            value=None,
        ),
        evaluated_at=NOW,
    )

    assert result.status == AssessmentStatus.DEGRADED
    assert QualityFinding.SOURCE_MARKED_MISSING in result.findings


def test_ingestion_before_event_is_reported(
    policy: MeasurementQualityPolicy,
) -> None:
    measurement = make_measurement(
        event_time=NOW - timedelta(seconds=5),
        ingested_at=NOW - timedelta(seconds=7),
    )

    result = policy.assess(measurement, evaluated_at=NOW)

    assert result.status == AssessmentStatus.DEGRADED
    assert QualityFinding.INGESTION_PRECEDES_EVENT in result.findings
    assert QualityFinding.CLOCK_SKEW_SUSPECTED not in result.findings


def test_large_negative_ingestion_delay_flags_clock_skew(
    policy: MeasurementQualityPolicy,
) -> None:
    measurement = make_measurement(
        event_time=NOW - timedelta(seconds=20),
        ingested_at=NOW - timedelta(seconds=30),
    )

    result = policy.assess(measurement, evaluated_at=NOW)

    assert QualityFinding.INGESTION_PRECEDES_EVENT in result.findings
    assert QualityFinding.CLOCK_SKEW_SUSPECTED in result.findings


def test_naive_evaluation_time_is_rejected(
    policy: MeasurementQualityPolicy,
) -> None:
    with pytest.raises(ValueError, match="explicit timezone"):
        policy.assess(make_measurement(), evaluated_at=datetime(2026, 1, 1, 12, 0))


@pytest.mark.parametrize(
    "field",
    ["max_event_age", "max_ingestion_delay"],
)
def test_required_thresholds_must_be_positive(field: str) -> None:
    with pytest.raises(ValidationError):
        QualityPolicyConfig(
            **{
                "max_event_age": timedelta(minutes=1),
                "max_ingestion_delay": timedelta(seconds=1),
                field: timedelta(0),
            }
        )


@pytest.mark.parametrize(
    "field",
    ["max_future_skew", "max_clock_skew"],
)
def test_optional_tolerances_must_not_be_negative(field: str) -> None:
    with pytest.raises(ValidationError):
        QualityPolicyConfig(
            max_event_age=timedelta(minutes=1),
            max_ingestion_delay=timedelta(seconds=1),
            **{field: timedelta(seconds=-1)},
        )


def test_acceptable_measurement_is_eligible_for_both_uses(
    policy: MeasurementQualityPolicy,
) -> None:
    result = policy.assess(make_measurement(), evaluated_at=NOW)

    assert result.status == AssessmentStatus.ACCEPTABLE
    assert result.eligible_for_analytics is True
    assert result.eligible_for_operational_decision is True


def test_suspect_measurement_is_analytics_eligible_but_not_operationally_eligible(
    policy: MeasurementQualityPolicy,
) -> None:
    measurement = make_measurement(
        quality=DataQuality.SUSPECT,
        quality_reason="Source quality flag raised",
    )

    result = policy.assess(measurement, evaluated_at=NOW)

    assert result.status == AssessmentStatus.DEGRADED
    assert result.eligible_for_analytics is True
    assert result.eligible_for_operational_decision is False


def test_stale_measurement_is_eligible_for_analytics_but_not_operationally_eligible(
    policy: MeasurementQualityPolicy,
) -> None:
    measurement = make_measurement(
        event_time=NOW - timedelta(minutes=3),
        ingested_at=NOW - timedelta(minutes=3) + timedelta(seconds=1),
    )

    result = policy.assess(measurement, evaluated_at=NOW)

    assert result.status == AssessmentStatus.DEGRADED
    assert result.eligible_for_analytics is True
    assert result.eligible_for_operational_decision is False


def test_untrusted_measurement_is_eligible_for_neither_use(
    policy: MeasurementQualityPolicy,
) -> None:
    result = policy.assess(
        make_measurement(trust=TrustLevel.UNTRUSTED),
        evaluated_at=NOW,
    )

    assert result.status == AssessmentStatus.REJECTED
    assert result.eligible_for_analytics is False
    assert result.eligible_for_operational_decision is False


def test_missing_measurement_is_eligible_for_neither_use(
    policy: MeasurementQualityPolicy,
) -> None:
    result = policy.assess(
        make_measurement(quality=DataQuality.MISSING, value=None),
        evaluated_at=NOW,
    )

    assert result.status == AssessmentStatus.DEGRADED
    assert result.eligible_for_analytics is False
    assert result.eligible_for_operational_decision is False


def test_estimated_measurement_is_explicitly_degraded_and_analytics_eligible(
    policy: MeasurementQualityPolicy,
) -> None:
    result = policy.assess(
        make_measurement(
            quality=DataQuality.ESTIMATED,
            quality_reason="Value interpolated from neighboring samples",
        ),
        evaluated_at=NOW,
    )

    assert result.status == AssessmentStatus.DEGRADED
    assert QualityFinding.SOURCE_MARKED_ESTIMATED in result.findings
    assert result.eligible_for_analytics is True
    assert result.eligible_for_operational_decision is False


def test_estimated_measurement_combined_with_invalid_trust_is_rejected(
    policy: MeasurementQualityPolicy,
) -> None:
    result = policy.assess(
        make_measurement(quality=DataQuality.ESTIMATED, trust=TrustLevel.UNTRUSTED),
        evaluated_at=NOW,
    )

    assert result.status == AssessmentStatus.REJECTED
    assert QualityFinding.SOURCE_MARKED_ESTIMATED in result.findings
    assert QualityFinding.SOURCE_UNTRUSTED in result.findings
    assert result.eligible_for_analytics is False
    assert result.eligible_for_operational_decision is False


def test_estimated_measurement_is_never_operationally_eligible(
    policy: MeasurementQualityPolicy,
) -> None:
    result = policy.assess(
        make_measurement(quality=DataQuality.ESTIMATED),
        evaluated_at=NOW,
    )

    assert result.eligible_for_operational_decision is False


def test_policy_rejects_non_timedelta_thresholds() -> None:
    with pytest.raises(ValidationError):
        QualityPolicyConfig(
            max_event_age=120,
            max_ingestion_delay=timedelta(seconds=10),
        )


def test_policy_rejects_wrong_measurement_type(
    policy: MeasurementQualityPolicy,
) -> None:
    with pytest.raises(TypeError, match="MeasurementRecord"):
        policy.assess(object(), evaluated_at=NOW)  # type: ignore[arg-type]


def test_estimated_measurement_is_degraded_analytics_eligible_and_not_operationally_eligible(
    policy: MeasurementQualityPolicy,
) -> None:
    measurement = make_measurement(quality=DataQuality.ESTIMATED)

    result = policy.assess(measurement, evaluated_at=NOW)

    assert result.status == AssessmentStatus.DEGRADED
    assert QualityFinding.SOURCE_MARKED_ESTIMATED in result.findings
    assert result.eligible_for_analytics is True
    assert result.eligible_for_operational_decision is False


def test_assessment_rejects_acceptable_status_with_findings(
    policy: MeasurementQualityPolicy,
) -> None:
    from gridguard.quality import QualityAssessment

    result = policy.assess(make_measurement(), evaluated_at=NOW)
    with pytest.raises(ValidationError, match="acceptable assessment"):
        QualityAssessment(
            **{
                **result.model_dump(),
                "status": AssessmentStatus.ACCEPTABLE,
                "findings": (QualityFinding.SOURCE_MARKED_ESTIMATED,),
                "eligible_for_analytics": True,
                "eligible_for_operational_decision": False,
            }
        )


def test_assessment_rejects_inconsistent_operational_eligibility(
    policy: MeasurementQualityPolicy,
) -> None:
    from gridguard.quality import QualityAssessment

    result = policy.assess(make_measurement(quality=DataQuality.ESTIMATED), evaluated_at=NOW)
    with pytest.raises(ValidationError, match="Operational eligibility is inconsistent"):
        QualityAssessment(
            **{
                **result.model_dump(),
                "eligible_for_operational_decision": True,
            }
        )
