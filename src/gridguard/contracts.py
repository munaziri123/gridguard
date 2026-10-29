"""Canonical domain contracts for GRIDGUARD AI.

These models define validated boundaries between data producers and consumers.
They intentionally contain no I/O, network access, database operations, or
simulation side effects.

Contract changes must be reviewed for backward compatibility.
"""

from __future__ import annotations

import math
import re
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictFloat,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

CONTRACT_SCHEMA_VERSION = "1.0.0"

_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_MAX_TEXT_LENGTH = 2048


class ContractModel(BaseModel):
    """Base policy shared by all public domain contracts."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        str_strip_whitespace=True,
        validate_default=True,
    )


def _validate_identifier(value: str) -> str:
    """Validate a canonical identifier without silently rewriting it."""
    if not _IDENTIFIER_PATTERN.fullmatch(value):
        raise ValueError(
            "Identifier must be 1-128 characters and contain only "
            "ASCII letters, digits, '.', '_', ':', '/', or '-'."
        )
    return value


def _normalize_utc(value: datetime) -> datetime:
    """Require an explicit timezone and normalize the instant to UTC."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Datetime must include an explicit timezone.")
    return value.astimezone(UTC)


def _validate_nonempty_text(value: str) -> str:
    """Validate bounded text while preserving meaningful internal whitespace."""
    value = value.strip()
    if not value:
        raise ValueError("Value must not be empty.")
    if len(value) > _MAX_TEXT_LENGTH:
        raise ValueError(f"Value must not exceed {_MAX_TEXT_LENGTH} characters.")
    if any(ord(char) < 32 and char not in "\t\n\r" for char in value):
        raise ValueError("Value contains unsupported control characters.")
    return value


CanonicalIdentifier = Annotated[
    StrictStr,
    Field(min_length=1, max_length=128),
]

FiniteNumber = Annotated[
    StrictFloat,
    Field(allow_inf_nan=False),
]

NonNegativeInteger = Annotated[
    StrictInt,
    Field(ge=0),
]


class DataQuality(StrEnum):
    """Quality assessment of a measurement value."""

    VALID = "valid"
    SUSPECT = "suspect"
    INVALID = "invalid"
    ESTIMATED = "estimated"
    MISSING = "missing"


class TrustLevel(StrEnum):
    """Upstream source-integrity assessment, not proof of authenticity."""

    UNKNOWN = "unknown"
    TRUSTED = "trusted"
    SUSPECT = "suspect"
    UNTRUSTED = "untrusted"


class EventSeverity(StrEnum):
    """Normalized severity; utility-specific mappings remain external."""

    INFO = "info"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"
    UNKNOWN = "unknown"


class EventLifecycle(StrEnum):
    """Lifecycle state of an event in the application."""

    OBSERVED = "observed"
    ACKNOWLEDGED = "acknowledged"
    INVESTIGATING = "investigating"
    RESOLVED = "resolved"
    CLOSED = "closed"


class MeasurementUnit(StrEnum):
    """Canonical units supported by the initial measurement contract."""

    NONE = "1"
    PER_UNIT = "pu"
    VOLT = "V"
    KILOVOLT = "kV"
    AMPERE = "A"
    KILOAMPERE = "kA"
    WATT = "W"
    KILOWATT = "kW"
    MEGAWATT = "MW"
    VAR = "var"
    KILOVAR = "kvar"
    MEGAVAR = "Mvar"
    VOLT_AMPERE = "VA"
    KILOVOLT_AMPERE = "kVA"
    MEGAVOLT_AMPERE = "MVA"
    HERTZ = "Hz"
    DEGREE_CELSIUS = "degC"
    PERCENT = "%"
    DEGREE = "deg"
    SECOND = "s"
    MILLISECOND = "ms"
    MINUTE = "min"
    COUNT = "count"


class AssetReference(ContractModel):
    """Reference to an asset, not its complete master record."""

    asset_id: CanonicalIdentifier
    asset_type: Annotated[StrictStr, Field(min_length=1, max_length=128)]
    network_id: CanonicalIdentifier | None = None

    @field_validator("asset_id", "network_id")
    @classmethod
    def validate_ids(cls, value: str | None) -> str | None:
        return _validate_identifier(value) if value is not None else None

    @field_validator("asset_type")
    @classmethod
    def validate_asset_type(cls, value: str) -> str:
        return _validate_nonempty_text(value)


class TopologyReference(ContractModel):
    """Reference to a versioned topology snapshot."""

    network_id: CanonicalIdentifier
    topology_version: CanonicalIdentifier
    effective_at: AwareDatetime

    @field_validator("network_id", "topology_version")
    @classmethod
    def validate_ids(cls, value: str) -> str:
        return _validate_identifier(value)

    @field_validator("effective_at")
    @classmethod
    def normalize_effective_at(cls, value: datetime) -> datetime:
        return _normalize_utc(value)


class MeasurementRecord(ContractModel):
    """Observed, estimated, or missing numeric telemetry measurement.

    event_time is the source-reported measurement time.
    ingested_at is when this platform accepted the record.

    Timestamp ordering and freshness are assessed downstream because source
    clocks can drift and messages can arrive late. Both timestamps are retained
    so quality policy can assess that evidence explicitly.
    """

    schema_version: StrictStr = CONTRACT_SCHEMA_VERSION

    measurement_id: CanonicalIdentifier
    asset: AssetReference
    signal_id: CanonicalIdentifier

    value: FiniteNumber | None
    unit: MeasurementUnit

    event_time: AwareDatetime
    ingested_at: AwareDatetime

    source_id: CanonicalIdentifier
    source_sequence: NonNegativeInteger | None = None

    quality: DataQuality = DataQuality.VALID
    trust: TrustLevel = TrustLevel.UNKNOWN

    topology: TopologyReference | None = None
    quality_reason: Annotated[StrictStr, Field(max_length=512)] | None = None

    @field_validator("measurement_id", "signal_id", "source_id")
    @classmethod
    def validate_ids(cls, value: str) -> str:
        return _validate_identifier(value)

    @field_validator("event_time", "ingested_at")
    @classmethod
    def normalize_timestamps(cls, value: datetime) -> datetime:
        return _normalize_utc(value)

    @field_validator("quality_reason")
    @classmethod
    def validate_quality_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_nonempty_text(value)

    @model_validator(mode="after")
    def validate_measurement_semantics(self) -> MeasurementRecord:
        if self.schema_version != CONTRACT_SCHEMA_VERSION:
            raise ValueError(f"Unsupported contract schema version: {self.schema_version}")

        if self.quality == DataQuality.MISSING and self.value is not None:
            raise ValueError("A missing measurement must have value=None.")

        if self.quality != DataQuality.MISSING and self.value is None:
            raise ValueError("A non-missing measurement must contain a value.")

        if self.quality in {DataQuality.SUSPECT, DataQuality.INVALID}:
            if not self.quality_reason:
                raise ValueError("Suspect or invalid measurements require quality_reason.")

        if isinstance(self.value, float) and not math.isfinite(self.value):
            raise ValueError("Measurement values must be finite.")

        return self


class EventRecord(ContractModel):
    """Normalized event with provenance and evidence references.

    event_time is the source-reported event time.
    observed_at is when this application observed the event.

    Their ordering is not constrained because source clock skew and delayed
    observations are possible. Preserve both timestamps for downstream review.
    """

    schema_version: StrictStr = CONTRACT_SCHEMA_VERSION

    event_id: CanonicalIdentifier
    event_type: CanonicalIdentifier
    source_id: CanonicalIdentifier

    event_time: AwareDatetime
    observed_at: AwareDatetime

    severity: EventSeverity = EventSeverity.UNKNOWN
    lifecycle: EventLifecycle = EventLifecycle.OBSERVED

    asset: AssetReference | None = None
    topology: TopologyReference | None = None

    evidence_ids: tuple[CanonicalIdentifier, ...] = ()
    description: Annotated[StrictStr, Field(min_length=1, max_length=2048)]

    @field_validator("event_id", "event_type", "source_id")
    @classmethod
    def validate_ids(cls, value: str) -> str:
        return _validate_identifier(value)

    @field_validator("evidence_ids")
    @classmethod
    def validate_evidence_ids(
        cls,
        values: tuple[str, ...],
    ) -> tuple[str, ...]:
        validated = tuple(_validate_identifier(value) for value in values)
        if len(validated) != len(set(validated)):
            raise ValueError("evidence_ids must not contain duplicates.")
        return validated

    @field_validator("event_time", "observed_at")
    @classmethod
    def normalize_timestamps(cls, value: datetime) -> datetime:
        return _normalize_utc(value)

    @field_validator("description")
    @classmethod
    def validate_description(cls, value: str) -> str:
        return _validate_nonempty_text(value)

    @model_validator(mode="after")
    def validate_event_semantics(self) -> EventRecord:
        if self.schema_version != CONTRACT_SCHEMA_VERSION:
            raise ValueError(f"Unsupported contract schema version: {self.schema_version}")
        return self
