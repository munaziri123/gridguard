"""Automated data quality reporting and audit metrics for ingested grid datasets.

Stage 3: National Grid Data Engineering.
Generates comprehensive health reports on ingested SCADA datasets:
- Completeness percentage and missing interval counts.
- Statistical distributions (min, max, mean, standard deviation).
- Frequency & voltage threshold violations (< 49.5Hz, > 50.5Hz, +/- 10% kV).
- Anomaly rates and sensor communication continuity.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Annotated

from pydantic import AwareDatetime, Field, StrictFloat, StrictInt, StrictStr, field_validator

from gridguard.contracts import (
    CanonicalIdentifier,
    ContractModel,
    DataQuality,
    MeasurementRecord,
    MeasurementUnit,
    _normalize_utc,
    _validate_identifier,
)


class SignalQualitySummary(ContractModel):
    """Quality and statistical audit for a single telemetry signal stream."""

    signal_id: CanonicalIdentifier
    asset_id: CanonicalIdentifier
    unit: MeasurementUnit
    total_records: StrictInt
    valid_records: StrictInt
    missing_records: StrictInt
    suspect_records: StrictInt
    invalid_records: StrictInt
    estimated_records: StrictInt
    completeness_percentage: StrictFloat
    min_value: float | None = None
    max_value: float | None = None
    mean_value: float | None = None
    std_dev: float | None = None
    frequency_violations: StrictInt = 0
    voltage_violations: StrictInt = 0

    @field_validator("signal_id", "asset_id")
    @classmethod
    def validate_ids(cls, v: str) -> str:
        return _validate_identifier(v)


class DatasetQualityReport(ContractModel):
    """Consolidated data quality and integrity report for an ingested grid dataset."""

    dataset_name: Annotated[StrictStr, Field(min_length=1, max_length=256)]
    generated_at: AwareDatetime
    total_records: StrictInt
    overall_completeness_pct: StrictFloat
    signal_summaries: tuple[SignalQualitySummary, ...]

    @field_validator("generated_at")
    @classmethod
    def normalize_ts(cls, v: datetime) -> datetime:
        return _normalize_utc(v)


class DataQualityAuditor:
    """Evaluates and reports on dataset quality, statistical distributions, and violations."""

    @staticmethod
    def audit_dataset(
        records: Sequence[MeasurementRecord],
        *,
        dataset_name: str = "Ingested Grid Dataset",
    ) -> DatasetQualityReport:
        """Analyze a collection of measurement records and produce a formal quality audit."""
        if not records:
            return DatasetQualityReport(
                dataset_name=dataset_name,
                generated_at=datetime.now(UTC),
                total_records=0,
                overall_completeness_pct=0.0,
                signal_summaries=(),
            )

        # Group records by (asset_id, signal_id)
        groups: dict[tuple[str, str], list[MeasurementRecord]] = defaultdict(list)
        for r in records:
            groups[(r.asset.asset_id, r.signal_id)].append(r)

        summaries: list[SignalQualitySummary] = []
        total_valid_across_dataset = 0
        total_records_across_dataset = len(records)

        for (asset_id, signal_id), stream in sorted(groups.items()):
            n = len(stream)
            valid_cnt = sum(1 for r in stream if r.quality == DataQuality.VALID)
            missing_cnt = sum(1 for r in stream if r.quality == DataQuality.MISSING)
            suspect_cnt = sum(1 for r in stream if r.quality == DataQuality.SUSPECT)
            invalid_cnt = sum(1 for r in stream if r.quality == DataQuality.INVALID)
            estimated_cnt = sum(1 for r in stream if r.quality == DataQuality.ESTIMATED)

            total_valid_across_dataset += valid_cnt
            completeness = round((valid_cnt / n) * 100.0, 2) if n > 0 else 0.0

            numeric_values = [r.value for r in stream if r.value is not None]
            min_v = min(numeric_values) if numeric_values else None
            max_v = max(numeric_values) if numeric_values else None

            mean_v = None
            std_v = None
            if numeric_values:
                mean_v = round(sum(numeric_values) / len(numeric_values), 4)
                variance = sum((x - mean_v) ** 2 for x in numeric_values) / len(numeric_values)
                std_v = round(math.sqrt(variance), 4)

            # Threshold violations
            freq_viol = 0
            volt_viol = 0
            unit = stream[0].unit

            for r in stream:
                if r.value is None:
                    continue
                if signal_id == "frequency" and unit == MeasurementUnit.HERTZ:
                    if not (49.5 <= r.value <= 50.5):
                        freq_viol += 1
                elif signal_id == "voltage":
                    # Nominal check for 110kV (+/- 10%: 99kV to 121kV)
                    if unit == MeasurementUnit.KILOVOLT and not (99.0 <= r.value <= 121.0):
                        volt_viol += 1

            summaries.append(
                SignalQualitySummary(
                    signal_id=signal_id,
                    asset_id=asset_id,
                    unit=unit,
                    total_records=n,
                    valid_records=valid_cnt,
                    missing_records=missing_cnt,
                    suspect_records=suspect_cnt,
                    invalid_records=invalid_cnt,
                    estimated_records=estimated_cnt,
                    completeness_percentage=completeness,
                    min_value=min_v,
                    max_value=max_v,
                    mean_value=mean_v,
                    std_dev=std_v,
                    frequency_violations=freq_viol,
                    voltage_violations=volt_viol,
                )
            )

        overall_pct = (
            round((total_valid_across_dataset / total_records_across_dataset) * 100.0, 2)
            if total_records_across_dataset > 0
            else 0.0
        )

        return DatasetQualityReport(
            dataset_name=dataset_name,
            generated_at=datetime.now(UTC),
            total_records=total_records_across_dataset,
            overall_completeness_pct=overall_pct,
            signal_summaries=tuple(summaries),
        )
