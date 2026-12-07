"""Unit tests for wrong-GIS / self-healing topology detection."""

from __future__ import annotations

import numpy as np
import pytest

from gridguard.physics import detect_topology_mismatches


def test_detects_switched_feeder_with_zero_false_positives():
    rng = np.random.default_rng(42)
    n_steps = 96

    # Two independent feeder head voltage dynamics (slow trend + fast switching/load steps)
    t = np.linspace(0, 2 * np.pi, n_steps)
    v_north = 1.00 - 0.02 * np.sin(t) + np.cumsum(rng.normal(0, 0.004, n_steps))
    v_south = 1.01 - 0.02 * np.sin(t) + np.cumsum(rng.normal(0, 0.004, n_steps))

    feeder_v = {
        "feeder-north": v_north.tolist(),
        "feeder-south": v_south.tolist(),
    }

    # Bus 1 & 2 are truly on north; Bus 3 is truly on south;
    # Bus 4 is LISTED as north in GIS, but physically switched to south!
    bus_v = {
        "bus-01": (v_north - 0.015 + rng.normal(0, 0.0008, n_steps)).tolist(),
        "bus-02": (v_north - 0.022 + rng.normal(0, 0.0008, n_steps)).tolist(),
        "bus-03": (v_south - 0.018 + rng.normal(0, 0.0008, n_steps)).tolist(),
        "bus-04": (v_south - 0.025 + rng.normal(0, 0.0008, n_steps)).tolist(),
    }
    gis_map = {
        "bus-01": "feeder-north",
        "bus-02": "feeder-north",
        "bus-03": "feeder-south",
        "bus-04": "feeder-north",  # Wrong GIS record!
    }

    result = detect_topology_mismatches(
        feeder_voltage_series=feeder_v,
        bus_voltage_series=bus_v,
        gis_assignments=gis_map,
    )

    assert result.total_buses_checked == 4
    assert result.mismatch_count == 1
    assert result.topology_healthy is False
    assert result.gis_accuracy_pct == 75.0
    alert = result.mismatches[0]
    assert alert.bus_id == "bus-04"
    assert alert.gis_feeder_id == "feeder-north"
    assert alert.inferred_feeder_id == "feeder-south"
    assert alert.inferred_correlation > 0.9
    assert alert.confidence == "HIGH"


def test_rejects_short_series():
    with pytest.raises(ValueError, match="identical length >= 4"):
        detect_topology_mismatches(
            feeder_voltage_series={"f1": [1.0, 1.0]},
            bus_voltage_series={"b1": [1.0, 1.0]},
            gis_assignments={"b1": "f1"},
        )
