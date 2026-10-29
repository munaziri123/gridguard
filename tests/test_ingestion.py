"""Adversarial tests for the GRIDGUARD AI telemetry ingestion boundary."""

import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

import pytest

from gridguard.contracts import DataQuality, MeasurementUnit, TrustLevel
from gridguard.ingestion import (
    IngestionErrorCode,
    IngestionStatus,
    TelemetryIngestionBoundary,
)
from gridguard.quality import MeasurementQualityPolicy, QualityPolicyConfig

NOW = datetime(2026, 10, 25, 12, 0, tzinfo=UTC)


@pytest.fixture
def boundary() -> TelemetryIngestionBoundary:
    policy = MeasurementQualityPolicy(
        QualityPolicyConfig(
            max_event_age=timedelta(minutes=5),
            max_future_skew=timedelta(seconds=5),
            max_ingestion_delay=timedelta(seconds=10),
            max_clock_skew=timedelta(seconds=5),
        )
    )
    return TelemetryIngestionBoundary(policy)


def valid_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "measurement_id": "measurement-001",
        "asset": {
            "asset_id": "transformer-001",
            "asset_type": "transformer",
            "network_id": "benchmark-distribution",
        },
        "signal_id": "winding-temperature",
        "value": 72.5,
        "unit": MeasurementUnit.DEGREE_CELSIUS.value,
        "event_time": NOW - timedelta(seconds=2),
        "ingested_at": NOW - timedelta(seconds=1),
        "source_id": "simulator-001",
        "quality": DataQuality.VALID.value,
        "trust": TrustLevel.TRUSTED.value,
    }
    payload.update(overrides)
    return payload


def test_valid_mapping_is_accepted_and_normalized(boundary: TelemetryIngestionBoundary) -> None:
    result = boundary.ingest_mapping(valid_payload(), received_at=NOW)

    assert result.status is IngestionStatus.ACCEPTED
    assert result.accepted
    assert result.measurement is not None
    assert result.measurement.measurement_id == "measurement-001"
    assert result.assessment is not None
    assert result.errors == ()
    assert result.received_at == NOW


def test_valid_json_is_accepted(boundary: TelemetryIngestionBoundary) -> None:
    payload = valid_payload()
    payload["event_time"] = (NOW - timedelta(seconds=2)).isoformat()
    payload["ingested_at"] = (NOW - timedelta(seconds=1)).isoformat()

    result = boundary.ingest_json(json.dumps(payload), received_at=NOW)

    assert result.status is IngestionStatus.ACCEPTED
    assert result.measurement is not None


def test_quality_findings_are_accepted_with_findings(boundary: TelemetryIngestionBoundary) -> None:
    payload = valid_payload(quality=DataQuality.ESTIMATED.value)
    result = boundary.ingest_mapping(payload, received_at=NOW)

    assert result.status is IngestionStatus.ACCEPTED_WITH_FINDINGS
    assert result.accepted
    assert result.assessment is not None
    assert result.assessment.eligible_for_operational_decision is False


def test_contract_failure_has_sanitized_error_and_no_record(
    boundary: TelemetryIngestionBoundary,
) -> None:
    secret_value = "private-sensitive-value"
    result = boundary.ingest_mapping(valid_payload(value=secret_value), received_at=NOW)

    assert result.status is IngestionStatus.REJECTED_VALIDATION
    assert result.measurement is None
    assert result.assessment is None
    assert result.errors
    assert all(
        error.code is IngestionErrorCode.CONTRACT_VALIDATION_FAILED for error in result.errors
    )
    assert secret_value not in repr(result.errors)
    assert result.errors[0].field_path == "value"


def test_non_mapping_input_is_rejected(boundary: TelemetryIngestionBoundary) -> None:
    result = boundary.ingest_mapping([], received_at=NOW)  # type: ignore[arg-type]
    assert result.errors[0].code is IngestionErrorCode.INVALID_PAYLOAD_TYPE


@pytest.mark.parametrize("payload", [None, 42, 1.5, True, []])
def test_non_json_body_types_are_rejected(
    boundary: TelemetryIngestionBoundary, payload: object
) -> None:
    result = boundary.ingest_json(payload, received_at=NOW)  # type: ignore[arg-type]
    assert result.errors[0].code is IngestionErrorCode.INVALID_PAYLOAD_TYPE


def test_json_root_must_be_object(boundary: TelemetryIngestionBoundary) -> None:
    result = boundary.ingest_json("[]", received_at=NOW)
    assert result.errors[0].code is IngestionErrorCode.INVALID_PAYLOAD_TYPE


@pytest.mark.parametrize("payload", ["{", "not-json", '{"x": 1,}', '{"x": NaN}', '{"x": Infinity}'])
def test_malformed_or_nonstandard_json_is_rejected(
    boundary: TelemetryIngestionBoundary, payload: str
) -> None:
    result = boundary.ingest_json(payload, received_at=NOW)
    assert result.errors[0].code is IngestionErrorCode.INVALID_JSON


def test_duplicate_keys_are_rejected_at_any_nesting_level(
    boundary: TelemetryIngestionBoundary,
) -> None:
    result = boundary.ingest_json('{"asset":{"asset_id":"a","asset_id":"b"}}', received_at=NOW)
    assert result.errors[0].code is IngestionErrorCode.INVALID_JSON


def test_bytes_must_be_utf8_not_utf16(boundary: TelemetryIngestionBoundary) -> None:
    utf16_payload = "{}".encode("utf-16")
    result = boundary.ingest_json(utf16_payload, received_at=NOW)
    assert result.errors[0].code is IngestionErrorCode.INVALID_JSON


def test_invalid_utf8_is_rejected(boundary: TelemetryIngestionBoundary) -> None:
    result = boundary.ingest_json(b"{\xff}", received_at=NOW)
    assert result.errors[0].code is IngestionErrorCode.INVALID_JSON


def test_payload_byte_limit_is_enforced() -> None:
    policy = MeasurementQualityPolicy(
        QualityPolicyConfig(
            max_event_age=timedelta(minutes=5),
            max_ingestion_delay=timedelta(seconds=10),
        )
    )
    boundary = TelemetryIngestionBoundary(policy, max_payload_bytes=10)
    result = boundary.ingest_json(" " * 11, received_at=NOW)
    assert result.errors[0].code is IngestionErrorCode.PAYLOAD_TOO_LARGE


def test_utf8_byte_length_not_character_count_controls_size() -> None:
    policy = MeasurementQualityPolicy(
        QualityPolicyConfig(
            max_event_age=timedelta(minutes=5),
            max_ingestion_delay=timedelta(seconds=10),
        )
    )
    boundary = TelemetryIngestionBoundary(policy, max_payload_bytes=2)
    result = boundary.ingest_json("éé", received_at=NOW)
    assert result.errors[0].code is IngestionErrorCode.PAYLOAD_TOO_LARGE


def test_json_nesting_limit_is_enforced_before_parse() -> None:
    policy = MeasurementQualityPolicy(
        QualityPolicyConfig(
            max_event_age=timedelta(minutes=5),
            max_ingestion_delay=timedelta(seconds=10),
        )
    )
    boundary = TelemetryIngestionBoundary(policy, max_nesting_depth=3)
    result = boundary.ingest_json('{"a":{"b":{"c":{"d":1}}}}', received_at=NOW)
    assert result.errors[0].code is IngestionErrorCode.STRUCTURE_TOO_COMPLEX


def test_brackets_inside_json_strings_do_not_count_as_nesting(
    boundary: TelemetryIngestionBoundary,
) -> None:
    result = boundary.ingest_json('{"text":"[[[[[[ not nesting ]]]]]"}', received_at=NOW)
    assert result.errors[0].code is IngestionErrorCode.CONTRACT_VALIDATION_FAILED


def test_mapping_nesting_limit_is_enforced(boundary: TelemetryIngestionBoundary) -> None:
    limited = TelemetryIngestionBoundary(boundary.quality_policy, max_nesting_depth=4)
    payload = valid_payload(extra={"a": {"b": {"c": {"d": "deep"}}}})
    result = limited.ingest_mapping(payload, received_at=NOW)
    assert result.errors[0].code is IngestionErrorCode.STRUCTURE_TOO_COMPLEX


def test_mapping_item_limit_is_enforced() -> None:
    policy = MeasurementQualityPolicy(
        QualityPolicyConfig(
            max_event_age=timedelta(minutes=5),
            max_ingestion_delay=timedelta(seconds=10),
        )
    )
    boundary = TelemetryIngestionBoundary(policy, max_mapping_items=5)
    result = boundary.ingest_mapping(valid_payload(), received_at=NOW)
    assert result.errors[0].code is IngestionErrorCode.STRUCTURE_TOO_COMPLEX


def test_non_string_mapping_keys_are_rejected(boundary: TelemetryIngestionBoundary) -> None:
    payload = valid_payload()
    payload[7] = "invalid key"  # type: ignore[index]
    result = boundary.ingest_mapping(payload, received_at=NOW)
    assert result.errors[0].code is IngestionErrorCode.STRUCTURE_TOO_COMPLEX


def test_non_finite_json_float_is_rejected(boundary: TelemetryIngestionBoundary) -> None:
    result = boundary.ingest_json('{"value": 1e9999}', received_at=NOW)
    assert result.errors[0].code is IngestionErrorCode.INVALID_JSON


def test_received_at_must_be_timezone_aware(boundary: TelemetryIngestionBoundary) -> None:
    with pytest.raises(ValueError, match="explicit timezone"):
        boundary.ingest_json("{}", received_at=datetime(2026, 10, 25, 12, 0))


@pytest.mark.parametrize(
    "field,value", [("max_payload_bytes", 0), ("max_nesting_depth", 0), ("max_mapping_items", 0)]
)
def test_structural_limits_must_be_positive_integers(
    boundary: TelemetryIngestionBoundary, field: str, value: int
) -> None:
    with pytest.raises(ValueError, match="greater than zero"):
        TelemetryIngestionBoundary(
            boundary.quality_policy,
            **{field: value},
        )


def test_boolean_is_not_accepted_as_a_limit(boundary: TelemetryIngestionBoundary) -> None:
    with pytest.raises(TypeError, match="must be an integer"):
        TelemetryIngestionBoundary(boundary.quality_policy, max_payload_bytes=True)


def test_custom_mapping_that_raises_is_rejected_without_exception_leak(
    boundary: TelemetryIngestionBoundary,
) -> None:
    class BrokenMapping(Mapping[str, object]):
        def __getitem__(self, key: str) -> object:
            raise RuntimeError("internal secret")

        def __iter__(self):
            raise RuntimeError("internal secret")

        def __len__(self) -> int:
            return 1

    result = boundary.ingest_mapping(BrokenMapping(), received_at=NOW)
    assert result.errors[0].code is IngestionErrorCode.INVALID_PAYLOAD_TYPE
    assert "internal secret" not in repr(result.errors)


def test_result_received_at_is_normalized_to_utc(boundary: TelemetryIngestionBoundary) -> None:
    local_time = datetime.fromisoformat("2026-10-25T14:00:00+02:00")
    result = boundary.ingest_json("[]", received_at=local_time)
    assert result.received_at == NOW
    assert result.received_at.utcoffset() == timedelta(0)
