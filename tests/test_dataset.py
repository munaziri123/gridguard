"""Comprehensive test suite for Stage 3: National Grid Data Engineering."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from gridguard.contracts import (
    AssetReference,
    DataQuality,
    MeasurementRecord,
    MeasurementUnit,
    TrustLevel,
)
from gridguard.dataset import (
    ConfidentialityLevel,
    DataOrigin,
    DataQualityAuditor,
    DatasetManifest,
    DataSourceRegistry,
    SCADALoader,
    TimeSeriesAlignmentEngine,
    calculate_sha256,
    generate_rwanda_diurnal_dataset,
)

NOW = datetime(2026, 11, 10, 0, 0, tzinfo=UTC)


def make_measurement(
    idx: int,
    offset_seconds: int,
    val: float,
    signal_id: str = "active_power",
    unit: MeasurementUnit = MeasurementUnit.MEGAWATT,
    quality: DataQuality = DataQuality.VALID,
) -> MeasurementRecord:
    t = NOW + timedelta(seconds=offset_seconds)
    return MeasurementRecord(
        measurement_id=f"m-{idx:03d}",
        asset=AssetReference(
            asset_id="sub-birembo",
            asset_type="substation",
            network_id="rwanda-national-grid",
        ),
        signal_id=signal_id,
        value=val,
        unit=unit,
        event_time=t,
        ingested_at=t,
        source_id="scada-rtu",
        quality=quality,
        trust=TrustLevel.TRUSTED,
    )


def test_provenance_registry_operations(tmp_path):
    test_file = tmp_path / "test_data.txt"
    test_file.write_text("Hello GridGuard National Utility SCADA", encoding="utf-8")

    digest = calculate_sha256(test_file)
    assert len(digest) == 64

    manifest = DatasetManifest(
        dataset_id="ds-rwanda-scada-001",
        name="REG EUCL SCADA Ingestion Sample",
        origin=DataOrigin.REAL_UTILITY,
        confidentiality=ConfidentialityLevel.CONFIDENTIAL_UTILITY,
        is_real_utility=True,
        sha256_hash=digest,
        record_count=1000,
        created_at=NOW,
        time_range_start=NOW,
        time_range_end=NOW + timedelta(hours=24),
        description="Official SCADA extraction for Rwanda 110kV grid.",
    )

    registry = DataSourceRegistry()
    registry.register(manifest)

    assert registry.get("ds-rwanda-scada-001") == manifest
    assert len(registry.all_manifests()) == 1
    assert len(registry.filter_by_origin(DataOrigin.REAL_UTILITY)) == 1
    assert len(registry.filter_by_origin(DataOrigin.SYNTHETIC)) == 0

    with pytest.raises(ValueError, match="already registered"):
        registry.register(manifest)


def test_time_series_alignment_and_gap_detection():
    # Irregular readings: at +0s (100MW), at +130s (104MW) -> gap at +60s
    r0 = make_measurement(0, 0, 100.0)
    r1 = make_measurement(1, 130, 104.0)

    engine = TimeSeriesAlignmentEngine(step_interval=timedelta(minutes=1))

    # Without interpolation: interval at +1 min should be marked DataQuality.MISSING
    aligned_raw = engine.align_series(
        [r0, r1],
        start_time=NOW,
        end_time=NOW + timedelta(minutes=2),
        fill_missing=False,
    )

    assert len(aligned_raw) == 3  # 00:00, 00:01, 00:02
    assert aligned_raw[0].quality == DataQuality.VALID
    assert aligned_raw[0].value == 100.0

    assert aligned_raw[1].quality == DataQuality.MISSING
    assert aligned_raw[1].value is None

    assert aligned_raw[2].quality == DataQuality.VALID
    assert aligned_raw[2].value == 104.0

    # With interpolation: interval at +1 min should be filled and tagged DataQuality.ESTIMATED
    aligned_filled = engine.align_series(
        [r0, r1],
        start_time=NOW,
        end_time=NOW + timedelta(minutes=2),
        fill_missing=True,
    )

    assert aligned_filled[1].quality == DataQuality.ESTIMATED
    assert aligned_filled[1].is_interpolated is True
    assert aligned_filled[1].value == 102.0  # Linear midpoint between 100 and 104


def test_generate_rwanda_diurnal_dataset_and_scada_loader(tmp_path):
    # Test generation of a high-resolution 1-day dataset at 1-minute resolution
    # 1 day * 1440 minutes * 5 concurrent telemetry streams = 7,200 records
    csv_file, manifest = generate_rwanda_diurnal_dataset(
        tmp_path,
        date_str="2026-11-10",
        interval_seconds=60,
        days=1,
    )

    assert csv_file.is_file()
    assert manifest.origin == DataOrigin.CALIBRATED_SIMULATION
    assert manifest.record_count == 7200  # 1440 min * 5 signals
    assert not manifest.is_real_utility
    assert manifest.sha256_hash == calculate_sha256(csv_file)

    # Ingest using SCADALoader
    records = SCADALoader.load_csv(csv_file)
    assert len(records) == 7200
    assert all(r.source_id == "sim-calibrated-diurnal-benchmark" for r in records)

    # Test DataQualityAuditor reporting
    report = DataQualityAuditor.audit_dataset(records, dataset_name="Rwanda 1-Day Benchmark Audit")
    assert report.total_records == 7200
    assert report.overall_completeness_pct == 100.0
    assert len(report.signal_summaries) == 5  # Birembo P, F, V, KivuWatt P, Solar P

    # Check signal values follow calibrated parameters
    power_records = [
        r for r in records if r.signal_id == "active_power" and r.asset.asset_id == "sub-birembo"
    ]
    assert len(power_records) == 1440
    max_p = max(r.value for r in power_records)
    min_p = min(r.value for r in power_records)

    # Matches peak ~233.74 MW and trough ~195.6 MW
    assert round(max_p, 1) == 233.7
    assert round(min_p, 1) == 195.6

    freq_records = [r for r in records if r.signal_id == "frequency"]
    assert len(freq_records) == 1440
    for fr in freq_records:
        assert 49.95 <= fr.value <= 50.05
