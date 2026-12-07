"""Contracts and model-card schemas for GRIDGUARD AI analytical intelligence."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import (
    AwareDatetime,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    field_validator,
)

from gridguard.contracts import CanonicalIdentifier, ContractModel, _normalize_utc
from gridguard.dataset.provenance import DataOrigin


class ModelCard(ContractModel):
    """Provenance, evaluation, and baseline comparison record for a trained model."""

    model_id: CanonicalIdentifier
    model_version: CanonicalIdentifier
    architecture: StrictStr
    training_dataset_id: CanonicalIdentifier
    training_origin: DataOrigin
    metrics: dict[str, float]
    baseline_comparison: dict[str, dict[str, float]]
    created_at: AwareDatetime

    @field_validator("created_at")
    @classmethod
    def normalize_ts(cls, v: datetime) -> datetime:
        return _normalize_utc(v)


class NTLPrediction(ContractModel):
    """Explainable, uncertainty-bounded Non-Technical Loss prediction."""

    scenario_id: Annotated[StrictInt, Field(ge=0)]
    predicted_has_ntl: StrictBool
    ntl_probability: Annotated[StrictFloat, Field(ge=0.0, le=1.0)]
    estimated_ntl_mw: float
    uncertainty_lower_mw: float
    uncertainty_upper_mw: float
    suspected_bus_indices: tuple[int, ...]
    kirchhoff_residual_mw: float
    quality_gated: StrictBool
    explanation: StrictStr


class BenchmarkReport(ContractModel):
    """Reproducible evaluation metrics on held-out test scenarios."""

    sample_count: Annotated[StrictInt, Field(ge=1)]
    precision: float
    recall: float
    f1_score: float
    false_alarm_rate: float
    ntl_mae_mw: float
    conformal_coverage_pct: float
