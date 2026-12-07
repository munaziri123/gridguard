"""Self-healing topology and wrong-GIS detection via voltage-difference correlation.

Distribution utilities frequently reconfigure tie-switches or move transformers
between feeders/phases in the field without updating GIS asset records.
A physics-informed model built on a wrong GIS graph will fail.

This module uses first-differenced voltage time-series (Delta V_t = V_t - V_{t-1})
to isolate true electrical impedance coupling from slow diurnal trends, detecting
when a bus or distribution transformer is physically energized by a different
feeder than the one recorded in GIS.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Annotated

import numpy as np
from pydantic import Field, StrictBool, StrictFloat, StrictInt, StrictStr

from gridguard.contracts import CanonicalIdentifier, ContractModel


class TopologyMismatchAlert(ContractModel):
    """Flags a bus/transformer whose electrical voltage coupling contradicts GIS."""

    bus_id: CanonicalIdentifier
    gis_feeder_id: CanonicalIdentifier
    inferred_feeder_id: CanonicalIdentifier
    gis_correlation: float
    inferred_correlation: float
    correlation_margin: float
    confidence: StrictStr


class TopologyAuditResult(ContractModel):
    """Summary of a full feeder-topology verification pass."""

    total_buses_checked: Annotated[StrictInt, Field(ge=0)]
    mismatch_count: Annotated[StrictInt, Field(ge=0)]
    gis_accuracy_pct: float
    topology_healthy: StrictBool
    mismatches: tuple[TopologyMismatchAlert, ...]
    explanation: StrictStr


def _first_diff_pearson(series_a: Sequence[float], series_b: Sequence[float]) -> float:
    """Compute Pearson correlation on first-differences of two voltage series."""
    a = np.asarray(series_a, dtype=np.float64)
    b = np.asarray(series_b, dtype=np.float64)
    if a.shape != b.shape or len(a) < 4:
        raise ValueError("Voltage series must have identical length >= 4.")

    da = np.diff(a)
    db = np.diff(b)
    std_a = float(np.std(da))
    std_b = float(np.std(db))
    if std_a < 1e-9 or std_b < 1e-9:
        return 0.0

    corr = float(np.corrcoef(da, db)[0, 1])
    if not np.isfinite(corr):
        return 0.0
    return max(-1.0, min(1.0, corr))


def detect_topology_mismatches(
    *,
    feeder_voltage_series: Mapping[str, Sequence[float]],
    bus_voltage_series: Mapping[str, Sequence[float]],
    gis_assignments: Mapping[str, str],
    min_confidence_corr: Annotated[StrictFloat, Field(ge=0.0, le=1.0)] = 0.70,
    min_corr_margin: Annotated[StrictFloat, Field(ge=0.0, le=1.0)] = 0.15,
) -> TopologyAuditResult:
    """Identify buses/transformers whose GIS feeder assignment is physically wrong."""
    if not feeder_voltage_series:
        raise ValueError("feeder_voltage_series must not be empty.")

    mismatches: list[TopologyMismatchAlert] = []
    checked = 0

    for bus_id, bus_v in sorted(bus_voltage_series.items()):
        if bus_id not in gis_assignments:
            raise ValueError(f"Bus '{bus_id}' is missing from gis_assignments.")
        gis_feeder = gis_assignments[bus_id]
        if gis_feeder not in feeder_voltage_series:
            raise ValueError(
                f"GIS feeder '{gis_feeder}' for bus '{bus_id}' not in feeder_voltage_series."
            )

        checked += 1
        scores = {
            f_id: _first_diff_pearson(bus_v, f_v) for f_id, f_v in feeder_voltage_series.items()
        }
        gis_corr = scores[gis_feeder]
        best_feeder, best_corr = max(scores.items(), key=lambda kv: kv[1])
        margin = best_corr - gis_corr

        if (
            best_feeder != gis_feeder
            and best_corr >= min_confidence_corr
            and margin >= min_corr_margin
        ):
            confidence = "HIGH" if (best_corr >= 0.85 and margin >= 0.30) else "MEDIUM"
            mismatches.append(
                TopologyMismatchAlert(
                    bus_id=bus_id,
                    gis_feeder_id=gis_feeder,
                    inferred_feeder_id=best_feeder,
                    gis_correlation=round(gis_corr, 4),
                    inferred_correlation=round(best_corr, 4),
                    correlation_margin=round(margin, 4),
                    confidence=confidence,
                )
            )

    mismatch_count = len(mismatches)
    accuracy = ((checked - mismatch_count) / checked * 100.0) if checked > 0 else 100.0
    healthy = mismatch_count == 0
    explanation = (
        f"Checked {checked} buses against {len(feeder_voltage_series)} feeders: "
        f"{mismatch_count} GIS mismatch(es) detected (GIS accuracy {accuracy:.1f}%)."
    )

    return TopologyAuditResult(
        total_buses_checked=checked,
        mismatch_count=mismatch_count,
        gis_accuracy_pct=round(accuracy, 2),
        topology_healthy=healthy,
        mismatches=tuple(mismatches),
        explanation=explanation,
    )
