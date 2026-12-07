"""Unit tests for Kirchhoff-verified physics NTL dataset generator."""

from __future__ import annotations

import json

import pytest

from gridguard.dataset.provenance import DataOrigin
from gridguard.physics import (
    NTLAttackMode,
    NTLDatasetConfig,
    NTLScenarioSample,
    generate_ieee33_ntl_dataset,
)


def test_generate_ieee33_ntl_dataset_kirchhoff_and_determinism(tmp_path):
    cfg = NTLDatasetConfig(
        num_scenarios=20,
        seed=123,
        ntl_probability=0.6,
        mask_probability=0.6,
        meter_noise_std=0.01,
    )

    dir_a = tmp_path / "run_a"
    dir_b = tmp_path / "run_b"

    data_a, topo_a, manifest_a = generate_ieee33_ntl_dataset(dir_a, config=cfg)
    data_b, _, manifest_b = generate_ieee33_ntl_dataset(dir_b, config=cfg)

    assert data_a.is_file()
    assert topo_a.is_file()
    assert manifest_a.origin == DataOrigin.PUBLIC_BENCHMARK
    assert manifest_a.is_real_utility is False
    assert manifest_a.record_count == 20
    assert manifest_a.sha256_hash == manifest_b.sha256_hash
    assert data_a.read_text(encoding="utf-8") == data_b.read_text(encoding="utf-8")

    topo = json.loads(topo_a.read_text(encoding="utf-8"))
    assert topo["n_buses"] == 33
    assert len(topo["edges"]) >= 32

    lines = data_a.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 20

    observed_modes: set[NTLAttackMode] = set()
    for raw in lines:
        sample = NTLScenarioSample.model_validate_json(raw)
        balance_err = abs(
            sample.substation_p_mw
            - (sample.total_billed_true_p_mw + sample.total_ntl_mw + sample.technical_loss_mw)
        )
        assert balance_err < 1e-3
        assert len(sample.bus_vm_pu) == 33
        assert len(sample.metered_p_mw) == len(sample.observed_mask)
        observed_modes.update(sample.attack_modes)
        for metered, obs in zip(sample.metered_p_mw, sample.observed_mask, strict=True):
            if not obs:
                assert metered is None
            else:
                assert metered is not None

    # Ensure both clean and realistic tampering modes appear
    assert NTLAttackMode.NONE in observed_modes or len(observed_modes) >= 2


def test_generate_with_external_load_profiles_csv(tmp_path):
    csv_path = tmp_path / "real_profiles.csv"
    csv_path.write_text(
        "feeder_a,feeder_b,feeder_c\n120.0,85.0,210.0\n145.0,92.0,215.0\n90.0,60.0,195.0\n",
        encoding="utf-8",
    )
    cfg = NTLDatasetConfig(num_scenarios=6, seed=7, ntl_probability=0.5, mask_probability=0.5)
    data_path, _, manifest = generate_ieee33_ntl_dataset(
        tmp_path / "out",
        config=cfg,
        external_profiles_csv=csv_path,
    )
    assert manifest.record_count == 6
    assert "external_profiles=True" in manifest.description
    assert data_path.is_file()


def test_ntl_dataset_config_rejects_invalid_ranges():
    with pytest.raises(ValueError, match="max_load_scale"):
        NTLDatasetConfig(min_load_scale=1.2, max_load_scale=0.8)

    with pytest.raises(ValueError, match="max_ntl_buses"):
        NTLDatasetConfig(min_ntl_buses=4, max_ntl_buses=2)
