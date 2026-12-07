"""Unit tests for Kirchhoff-verified physics NTL dataset generator."""

from __future__ import annotations

import json

import pytest

from gridguard.dataset.provenance import DataOrigin
from gridguard.physics import (
    NTLDatasetConfig,
    NTLScenarioSample,
    generate_ieee33_ntl_dataset,
)


def test_generate_ieee33_ntl_dataset_kirchhoff_and_determinism(tmp_path):
    cfg = NTLDatasetConfig(num_scenarios=12, seed=123, ntl_probability=0.5, mask_probability=0.6)

    dir_a = tmp_path / "run_a"
    dir_b = tmp_path / "run_b"

    data_a, topo_a, manifest_a = generate_ieee33_ntl_dataset(dir_a, config=cfg)
    data_b, _, manifest_b = generate_ieee33_ntl_dataset(dir_b, config=cfg)

    assert data_a.is_file()
    assert topo_a.is_file()
    assert manifest_a.origin == DataOrigin.PUBLIC_BENCHMARK
    assert manifest_a.is_real_utility is False
    assert manifest_a.record_count == 12
    # Deterministic reproducibility for identical seed & config
    assert manifest_a.sha256_hash == manifest_b.sha256_hash
    assert data_a.read_text(encoding="utf-8") == data_b.read_text(encoding="utf-8")

    topo = json.loads(topo_a.read_text(encoding="utf-8"))
    assert topo["n_buses"] == 33
    assert len(topo["edges"]) >= 32

    lines = data_a.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 12

    for raw in lines:
        sample = NTLScenarioSample.model_validate_json(raw)
        # Verify Kirchhoff energy balance on every sample
        balance_err = abs(
            sample.substation_p_mw
            - (sample.total_legit_p_mw + sample.total_ntl_mw + sample.technical_loss_mw)
        )
        assert balance_err < 1e-3
        assert len(sample.bus_vm_pu) == 33
        assert len(sample.metered_p_mw) == len(sample.observed_mask)
        # Unobserved buses must have metered_p_mw == None
        for metered, obs in zip(sample.metered_p_mw, sample.observed_mask, strict=True):
            if not obs:
                assert metered is None
            else:
                assert metered is not None


def test_ntl_dataset_config_rejects_invalid_ranges():
    with pytest.raises(ValueError, match="max_load_scale"):
        NTLDatasetConfig(min_load_scale=1.2, max_load_scale=0.8)

    with pytest.raises(ValueError, match="max_ntl_buses"):
        NTLDatasetConfig(min_ntl_buses=4, max_ntl_buses=2)
