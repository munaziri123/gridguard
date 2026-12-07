"""Unit and integration tests for PhysicsInformedNTLEstimator and quality gating."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from gridguard.intelligence import (
    PhysicsInformedNTLEstimator,
    evaluate_ntl_benchmark,
)
from gridguard.physics import (
    NTLDatasetConfig,
    NTLScenarioSample,
    generate_ieee33_ntl_dataset,
)
from gridguard.quality import AssessmentStatus, QualityAssessment, QualityFinding


def test_physics_informed_ntl_estimator_end_to_end(tmp_path):
    cfg = NTLDatasetConfig(
        num_scenarios=96,
        seed=42,
        ntl_probability=0.5,
        mask_probability=0.50,
        min_ntl_buses=2,
        max_ntl_buses=4,
    )
    data_path, _, _ = generate_ieee33_ntl_dataset(tmp_path, config=cfg)
    samples = [
        NTLScenarioSample.model_validate_json(line)
        for line in data_path.read_text(encoding="utf-8").strip().splitlines()
    ]
    assert len(samples) == 96

    train = samples[:56]
    cal = samples[56:76]
    test = samples[76:]

    estimator = PhysicsInformedNTLEstimator(ridge_alpha=0.1, ntl_threshold_mw=0.03)
    estimator.fit(train, calibration_samples=cal, alpha_miscoverage=0.10)

    report = evaluate_ntl_benchmark(estimator, test)
    assert report.sample_count == 20
    assert report.f1_score > 0.60
    assert report.conformal_coverage_pct >= 75.0
    assert report.ntl_mae_mw < 0.25


def test_quality_gate_blocks_ineligible_telemetry(tmp_path):
    cfg = NTLDatasetConfig(num_scenarios=20, seed=7)
    data_path, _, _ = generate_ieee33_ntl_dataset(tmp_path, config=cfg)
    samples = [
        NTLScenarioSample.model_validate_json(line)
        for line in data_path.read_text(encoding="utf-8").strip().splitlines()
    ]
    estimator = PhysicsInformedNTLEstimator().fit(samples[:15])

    now = datetime.now(UTC)
    rejected_qa = QualityAssessment(
        measurement_id="m-bad-01",
        evaluated_at=now,
        status=AssessmentStatus.REJECTED,
        findings=(QualityFinding.SOURCE_UNTRUSTED,),
        event_age_seconds=1.0,
        ingestion_delay_seconds=0.5,
        eligible_for_analytics=False,
        eligible_for_operational_decision=False,
        explanation="Untrusted telemetry source.",
    )
    with pytest.raises(ValueError, match="Quality gate blocked inference"):
        estimator.predict(samples[15], quality_assessments=[rejected_qa])

    valid_qa = QualityAssessment(
        measurement_id="m-ok-01",
        evaluated_at=now + timedelta(seconds=1),
        status=AssessmentStatus.ACCEPTABLE,
        findings=(),
        event_age_seconds=1.0,
        ingestion_delay_seconds=0.5,
        eligible_for_analytics=True,
        eligible_for_operational_decision=True,
        explanation="Valid telemetry.",
    )
    pred = estimator.predict(samples[15], quality_assessments=[valid_qa])
    assert pred.quality_gated is True
