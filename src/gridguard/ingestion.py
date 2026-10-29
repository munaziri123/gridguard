"""Hardened telemetry ingestion boundary for GRIDGUARD AI.

This module validates one telemetry measurement at a time. It does not provide
transport authentication, authorization, durable audit storage, replay
protection, SCADA protocol adapters, or control actions; those require separate
security-reviewed components.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import ValidationError

from gridguard.contracts import MeasurementRecord
from gridguard.quality import MeasurementQualityPolicy, QualityAssessment


class IngestionStatus(StrEnum):
    """Outcome of validating and assessing a telemetry payload."""

    ACCEPTED = "accepted"
    ACCEPTED_WITH_FINDINGS = "accepted_with_findings"
    REJECTED_VALIDATION = "rejected_validation"


class IngestionErrorCode(StrEnum):
    """Stable machine-readable categories for rejected payloads."""

    INVALID_JSON = "invalid_json"
    INVALID_PAYLOAD_TYPE = "invalid_payload_type"
    PAYLOAD_TOO_LARGE = "payload_too_large"
    CONTRACT_VALIDATION_FAILED = "contract_validation_failed"
    STRUCTURE_TOO_COMPLEX = "structure_too_complex"


@dataclass(frozen=True, slots=True)
class IngestionError:
    """Sanitized validation error that never echoes source values."""

    code: IngestionErrorCode
    message: str
    field_path: str | None = None


@dataclass(frozen=True, slots=True)
class IngestionResult:
    """Outcome for one payload; rejected results contain no record or assessment."""

    status: IngestionStatus
    measurement: MeasurementRecord | None
    assessment: QualityAssessment | None
    errors: tuple[IngestionError, ...]
    received_at: datetime

    @property
    def accepted(self) -> bool:
        """Whether contract validation and quality assessment completed."""
        return self.measurement is not None and self.assessment is not None


@dataclass(frozen=True, slots=True)
class TelemetryIngestionBoundary:
    """Bounded, deterministic validation of untrusted telemetry payloads.

    ``max_payload_bytes`` limits the encoded JSON body. ``max_nesting_depth``
    and ``max_mapping_items`` also bound decoded/mapping inputs. These limits
    are defensive defaults and may be configured for an approved deployment.
    """

    quality_policy: MeasurementQualityPolicy
    max_payload_bytes: int = 1_048_576
    max_nesting_depth: int = 32
    max_mapping_items: int = 10_000

    def __post_init__(self) -> None:
        for name in ("max_payload_bytes", "max_nesting_depth", "max_mapping_items"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError(f"{name} must be an integer.")
            if value <= 0:
                raise ValueError(f"{name} must be greater than zero.")
        if not isinstance(self.quality_policy, MeasurementQualityPolicy):
            raise TypeError("quality_policy must be a MeasurementQualityPolicy instance.")

    def ingest_mapping(
        self,
        payload: Mapping[str, object],
        *,
        received_at: datetime,
    ) -> IngestionResult:
        """Validate a mapping without trusting its size or nested structure."""
        normalized_received_at = self._normalize_received_at(received_at)
        if not isinstance(payload, Mapping):
            return self._rejected(
                received_at=normalized_received_at,
                code=IngestionErrorCode.INVALID_PAYLOAD_TYPE,
                message="Telemetry payload must be a mapping.",
            )

        try:
            # Materialize once so custom Mapping implementations cannot change
            # values between the structural check and contract validation.
            materialized = dict(payload)
            self._check_mapping_complexity(materialized)
        except _StructureLimitError:
            return self._rejected(
                received_at=normalized_received_at,
                code=IngestionErrorCode.STRUCTURE_TOO_COMPLEX,
                message="Telemetry payload exceeds structural limits.",
            )
        except Exception:
            # Do not leak arbitrary exceptions from a caller-provided Mapping.
            return self._rejected(
                received_at=normalized_received_at,
                code=IngestionErrorCode.INVALID_PAYLOAD_TYPE,
                message="Telemetry mapping could not be safely read.",
            )

        try:
            measurement = MeasurementRecord.model_validate(materialized)
        except ValidationError as exc:
            errors = tuple(
                IngestionError(
                    code=IngestionErrorCode.CONTRACT_VALIDATION_FAILED,
                    message="Payload does not satisfy the measurement contract.",
                    field_path=self._safe_field_path(error.get("loc", ())),
                )
                for error in exc.errors()
            )
            return IngestionResult(
                status=IngestionStatus.REJECTED_VALIDATION,
                measurement=None,
                assessment=None,
                errors=errors,
                received_at=normalized_received_at,
            )

        assessment = self.quality_policy.assess(
            measurement,
            evaluated_at=normalized_received_at,
        )
        status = (
            IngestionStatus.ACCEPTED
            if not assessment.findings
            else IngestionStatus.ACCEPTED_WITH_FINDINGS
        )
        return IngestionResult(
            status=status,
            measurement=measurement,
            assessment=assessment,
            errors=(),
            received_at=normalized_received_at,
        )

    def ingest_json(
        self,
        raw_payload: str | bytes | bytearray,
        *,
        received_at: datetime,
    ) -> IngestionResult:
        """Decode strict UTF-8 JSON, enforce limits, then validate the contract."""
        normalized_received_at = self._normalize_received_at(received_at)
        if not isinstance(raw_payload, (str, bytes, bytearray)):
            return self._rejected(
                received_at=normalized_received_at,
                code=IngestionErrorCode.INVALID_PAYLOAD_TYPE,
                message="JSON payload must be text or bytes.",
            )

        try:
            raw_bytes = (
                raw_payload.encode("utf-8", errors="strict")
                if isinstance(raw_payload, str)
                else bytes(raw_payload)
            )
        except (UnicodeEncodeError, ValueError, TypeError):
            return self._rejected(
                received_at=normalized_received_at,
                code=IngestionErrorCode.INVALID_JSON,
                message="JSON payload is not valid UTF-8 text.",
            )

        if len(raw_bytes) > self.max_payload_bytes:
            return self._rejected(
                received_at=normalized_received_at,
                code=IngestionErrorCode.PAYLOAD_TOO_LARGE,
                message="JSON payload exceeds the configured byte limit.",
            )

        # Decode explicitly as UTF-8: json.loads(bytes) otherwise accepts UTF-16
        # and UTF-32, which can make protocol behavior less predictable.
        try:
            text = raw_bytes.decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            return self._rejected(
                received_at=normalized_received_at,
                code=IngestionErrorCode.INVALID_JSON,
                message="JSON payload is not valid UTF-8 text.",
            )

        if not self._json_nesting_within_limit(text, self.max_nesting_depth):
            return self._rejected(
                received_at=normalized_received_at,
                code=IngestionErrorCode.STRUCTURE_TOO_COMPLEX,
                message="JSON payload exceeds the configured nesting limit.",
            )

        try:
            decoded: Any = json.loads(
                text,
                parse_constant=self._reject_nonstandard_constant,
                parse_float=self._parse_finite_float,
                object_pairs_hook=self._reject_duplicate_keys,
            )
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError, RecursionError):
            return self._rejected(
                received_at=normalized_received_at,
                code=IngestionErrorCode.INVALID_JSON,
                message="Payload is not valid unambiguous JSON.",
            )

        if not isinstance(decoded, dict):
            return self._rejected(
                received_at=normalized_received_at,
                code=IngestionErrorCode.INVALID_PAYLOAD_TYPE,
                message="JSON root must be an object.",
            )
        return self.ingest_mapping(decoded, received_at=normalized_received_at)

    def _check_mapping_complexity(self, root: dict[str, object]) -> None:
        """Bound mapping/list depth and total traversed values iteratively."""
        stack: list[tuple[object, int]] = [(root, 1)]
        visited = 0
        while stack:
            current, depth = stack.pop()
            visited += 1
            if visited > self.max_mapping_items:
                raise _StructureLimitError
            if depth > self.max_nesting_depth:
                raise _StructureLimitError
            if isinstance(current, Mapping):
                for key, value in current.items():
                    visited += 1
                    if visited > self.max_mapping_items:
                        raise _StructureLimitError
                    if not isinstance(key, str):
                        raise _StructureLimitError
                    stack.append((value, depth + 1))
            elif isinstance(current, (list, tuple)):
                stack.extend((item, depth + 1) for item in current)

    @staticmethod
    def _json_nesting_within_limit(text: str, limit: int) -> bool:
        """Count JSON containers outside strings before invoking the parser."""
        depth = 0
        in_string = False
        escaped = False
        for char in text:
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char in "[{":
                depth += 1
                if depth > limit:
                    return False
            elif char in "]}":
                depth -= 1
                # Mismatched brackets are left to json.loads, but a negative
                # depth is safe to reject as malformed structure immediately.
                if depth < 0:
                    return False
        return True

    @staticmethod
    def _parse_finite_float(value: str) -> float:
        number = float(value)
        if number != number or number in (float("inf"), float("-inf")):
            raise ValueError("Non-finite JSON number.")
        return number

    @staticmethod
    def _reject_nonstandard_constant(value: str) -> None:
        raise ValueError(f"Non-standard JSON numeric constant: {value}")

    @staticmethod
    def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate JSON object key.")
            result[key] = value
        return result

    @staticmethod
    def _safe_field_path(location: object) -> str | None:
        if not isinstance(location, (tuple, list)):
            return None
        # Locations contain field names/indexes, not source values. Limit length
        # to avoid unexpectedly large error payloads from deeply nested input.
        path = ".".join(str(part) for part in location)
        return path[:512] or None

    @staticmethod
    def _normalize_received_at(received_at: datetime) -> datetime:
        """Require a timezone-aware timestamp and normalize it to UTC."""
        if (
            not isinstance(received_at, datetime)
            or received_at.tzinfo is None
            or received_at.utcoffset() is None
        ):
            raise ValueError("received_at must include an explicit timezone.")
        return received_at.astimezone(UTC)

    @staticmethod
    def _rejected(
        *,
        received_at: datetime,
        code: IngestionErrorCode,
        message: str,
    ) -> IngestionResult:
        return IngestionResult(
            status=IngestionStatus.REJECTED_VALIDATION,
            measurement=None,
            assessment=None,
            errors=(IngestionError(code=code, message=message),),
            received_at=received_at,
        )


class _StructureLimitError(Exception):
    """Internal sentinel for payloads exceeding structural limits."""
