"""Time-series alignment, resampling, and data quality gap auditing.

Stage 3: National Grid Data Engineering.
Handles irregular SCADA reporting intervals by aligning timestamps onto
uniform grid intervals and explicitly tagging missing or estimated intervals.
Never silently turns bad or missing data into good data.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from pydantic import AwareDatetime, field_validator

from gridguard.contracts import (
    CanonicalIdentifier,
    ContractModel,
    DataQuality,
    MeasurementRecord,
    MeasurementUnit,
    _normalize_utc,
)


class TimeSeriesPoint(ContractModel):
    """Uniformly aligned telemetry point."""

    timestamp: AwareDatetime
    asset_id: CanonicalIdentifier
    signal_id: CanonicalIdentifier
    value: float | None
    unit: MeasurementUnit
    quality: DataQuality
    is_interpolated: bool = False

    @field_validator("timestamp")
    @classmethod
    def normalize_ts(cls, v: datetime) -> datetime:
        return _normalize_utc(v)


class TimeSeriesAlignmentEngine:
    """Engine for aligning irregular time-series onto deterministic uniform grids."""

    def __init__(self, step_interval: timedelta = timedelta(minutes=1)) -> None:
        if step_interval <= timedelta(0):
            raise ValueError("step_interval must be a positive timedelta.")
        self.step_interval = step_interval

    def align_series(
        self,
        records: Sequence[MeasurementRecord],
        *,
        start_time: datetime,
        end_time: datetime,
        fill_missing: bool = False,
    ) -> tuple[TimeSeriesPoint, ...]:
        """Align an irregular sequence of measurements onto uniform step timestamps.

        If fill_missing is True, gaps are linearly interpolated and explicitly
        marked with DataQuality.ESTIMATED and is_interpolated=True.
        If fill_missing is False, gaps remain value=None with DataQuality.MISSING.
        """
        if start_time.tzinfo is None or end_time.tzinfo is None:
            raise ValueError("start_time and end_time must be timezone-aware.")
        if end_time <= start_time:
            raise ValueError("end_time must be strictly after start_time.")

        start = start_time.astimezone(UTC)
        end = end_time.astimezone(UTC)

        # Generate target timestamps on uniform step intervals
        grid_timestamps: list[datetime] = []
        curr = start
        while curr <= end:
            grid_timestamps.append(curr)
            curr += self.step_interval

        if not records:
            # Entire range is missing
            return tuple(
                TimeSeriesPoint(
                    timestamp=ts,
                    asset_id="unknown",
                    signal_id="unknown",
                    value=None,
                    unit=MeasurementUnit.NONE,
                    quality=DataQuality.MISSING,
                    is_interpolated=False,
                )
                for ts in grid_timestamps
            )

        asset_id = records[0].asset.asset_id
        signal_id = records[0].signal_id
        unit = records[0].unit

        # Sort measurements chronologically
        sorted_records = sorted(records, key=lambda r: r.event_time)

        # Index records by closest grid interval
        record_map: dict[datetime, MeasurementRecord] = {}
        for r in sorted_records:
            # Round event_time to nearest step interval
            offset = (r.event_time - start).total_seconds()
            step_sec = self.step_interval.total_seconds()
            nearest_idx = round(offset / step_sec)
            nearest_ts = start + timedelta(seconds=nearest_idx * step_sec)
            if start <= nearest_ts <= end:
                record_map[nearest_ts] = r

        aligned_points: list[TimeSeriesPoint] = []
        for ts in grid_timestamps:
            if ts in record_map:
                rec = record_map[ts]
                aligned_points.append(
                    TimeSeriesPoint(
                        timestamp=ts,
                        asset_id=rec.asset.asset_id,
                        signal_id=rec.signal_id,
                        value=rec.value,
                        unit=rec.unit,
                        quality=rec.quality,
                        is_interpolated=False,
                    )
                )
            else:
                aligned_points.append(
                    TimeSeriesPoint(
                        timestamp=ts,
                        asset_id=asset_id,
                        signal_id=signal_id,
                        value=None,
                        unit=unit,
                        quality=DataQuality.MISSING,
                        is_interpolated=False,
                    )
                )

        if not fill_missing:
            return tuple(aligned_points)

        # Linear interpolation for gaps with explicit ESTIMATED tagging
        return tuple(self._interpolate_gaps(aligned_points))

    @staticmethod
    def _interpolate_gaps(points: list[TimeSeriesPoint]) -> list[TimeSeriesPoint]:
        """Interpolate missing points between valid measurements and tag as ESTIMATED."""
        n = len(points)
        result = list(points)

        for i in range(n):
            if result[i].quality != DataQuality.MISSING:
                continue

            # Find previous valid point
            prev_idx = None
            for j in range(i - 1, -1, -1):
                if result[j].value is not None:
                    prev_idx = j
                    break

            # Find next valid point
            next_idx = None
            for j in range(i + 1, n):
                if result[j].value is not None:
                    next_idx = j
                    break

            if prev_idx is not None and next_idx is not None:
                p_prev = result[prev_idx]
                p_next = result[next_idx]
                total_span = (p_next.timestamp - p_prev.timestamp).total_seconds()
                span_to_curr = (result[i].timestamp - p_prev.timestamp).total_seconds()
                frac = span_to_curr / total_span
                assert p_prev.value is not None and p_next.value is not None
                interp_val = p_prev.value + frac * (p_next.value - p_prev.value)

                result[i] = TimeSeriesPoint(
                    timestamp=result[i].timestamp,
                    asset_id=result[i].asset_id,
                    signal_id=result[i].signal_id,
                    value=round(interp_val, 4),
                    unit=result[i].unit,
                    quality=DataQuality.ESTIMATED,
                    is_interpolated=True,
                )

        return result
