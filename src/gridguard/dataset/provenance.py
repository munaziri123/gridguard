"""Data source registration and provenance tracking for GRIDGUARD AI.

Stage 3: National Grid Data Engineering.
Ensures every dataset ingested carries cryptographic proof of origin,
explicit classification (REAL, PUBLIC, CALIBRATED_SIMULATION), and licensing.
Synthetic data is never allowed to pretend to be real utility operational data.
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated

from pydantic import (
    AwareDatetime,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    field_validator,
)

from gridguard.contracts import (
    CanonicalIdentifier,
    ContractModel,
    _normalize_utc,
    _validate_identifier,
    _validate_nonempty_text,
)


class DataOrigin(StrEnum):
    """Categorization of dataset origin and authority."""

    REAL_UTILITY = "real_utility"
    PUBLIC_BENCHMARK = "public_benchmark"
    CALIBRATED_SIMULATION = "calibrated_simulation"
    SYNTHETIC = "synthetic"


class ConfidentialityLevel(StrEnum):
    """Security classification for operational energy data."""

    PUBLIC = "public"
    INTERNAL_RESTRICTED = "internal_restricted"
    CONFIDENTIAL_UTILITY = "confidential_utility"
    NATIONAL_CRITICAL = "national_critical"


class DatasetManifest(ContractModel):
    """Immutable provenance manifest for an ingested or historical grid dataset."""

    dataset_id: CanonicalIdentifier
    name: Annotated[StrictStr, Field(min_length=1, max_length=256)]
    origin: DataOrigin
    confidentiality: ConfidentialityLevel
    is_real_utility: StrictBool
    sha256_hash: Annotated[StrictStr, Field(min_length=64, max_length=64)]
    record_count: Annotated[StrictInt, Field(ge=0)]
    created_at: AwareDatetime
    time_range_start: AwareDatetime
    time_range_end: AwareDatetime
    description: Annotated[StrictStr, Field(max_length=2048)]
    source_organization: Annotated[StrictStr, Field(min_length=1, max_length=256)] = (
        "Rwanda Energy Group / EUCL / RURA"
    )

    @field_validator("dataset_id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        return _validate_identifier(value)

    @field_validator("name", "source_organization")
    @classmethod
    def validate_text(cls, value: str) -> str:
        return _validate_nonempty_text(value)

    @field_validator("created_at", "time_range_start", "time_range_end")
    @classmethod
    def normalize_dates(cls, value: datetime) -> datetime:
        return _normalize_utc(value)


def calculate_sha256(file_path: str | Path) -> str:
    """Compute the SHA-256 cryptographic digest of a data file."""
    path = Path(file_path)
    if not path.is_file():
        raise FileNotFoundError(f"File not found for hash calculation: {file_path}")

    hasher = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


class DataSourceRegistry:
    """Registry maintaining provenance manifests for all ingested datasets."""

    def __init__(self) -> None:
        self._manifests: dict[str, DatasetManifest] = {}

    def register(self, manifest: DatasetManifest) -> None:
        """Register a new verified dataset manifest."""
        if not isinstance(manifest, DatasetManifest):
            raise TypeError("manifest must be an instance of DatasetManifest")
        if manifest.dataset_id in self._manifests:
            raise ValueError(f"Dataset '{manifest.dataset_id}' is already registered.")
        self._manifests[manifest.dataset_id] = manifest

    def get(self, dataset_id: str) -> DatasetManifest | None:
        """Retrieve dataset manifest by ID."""
        return self._manifests.get(dataset_id)

    def all_manifests(self) -> tuple[DatasetManifest, ...]:
        """Return an immutable snapshot of all registered manifests."""
        return tuple(self._manifests.values())

    def filter_by_origin(self, origin: DataOrigin) -> tuple[DatasetManifest, ...]:
        """Filter manifests by data origin."""
        return tuple(m for m in self._manifests.values() if m.origin == origin)
