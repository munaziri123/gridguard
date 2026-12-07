"""Unit tests for IEEE C57.91 transformer thermal-aging engine."""

from __future__ import annotations

import pytest

from gridguard.physics import (
    TransformerThermalParams,
    simulate_transformer_thermal_aging,
)


def test_normal_load_within_design_life():
    params = TransformerThermalParams(transformer_id="tx-kigali-315kva", rated_kva=315.0)
    # 24 hours at 75% load, 22 C ambient
    loads = [0.75] * 96
    ambient = [22.0] * 96

    state = simulate_transformer_thermal_aging(
        params,
        load_pu_series=loads,
        ambient_temp_c_series=ambient,
        step_hours=0.25,
    )
    assert state.burnout_risk is False
    assert state.risk_level == "NORMAL_WITHIN_DESIGN"
    assert state.peak_hotspot_c < 95.0
    assert state.equivalent_aging_hours < 24.0


def test_sustained_overload_triggers_burnout_risk():
    params = TransformerThermalParams(transformer_id="tx-nyamirambo-315kva", rated_kva=315.0)
    # 12 hours at 135% overload (e.g. illegal taps) in 28 C ambient
    loads = [1.35] * 48
    ambient = [28.0] * 48

    state = simulate_transformer_thermal_aging(
        params,
        load_pu_series=loads,
        ambient_temp_c_series=ambient,
        step_hours=0.25,
    )
    assert state.burnout_risk is True
    assert state.peak_hotspot_c > 110.0
    assert state.equivalent_aging_hours > 12.0
    assert state.max_aging_factor > 2.0


def test_mismatched_series_raises():
    params = TransformerThermalParams(transformer_id="tx-01")
    with pytest.raises(ValueError, match="equal length"):
        simulate_transformer_thermal_aging(
            params,
            load_pu_series=[0.8, 0.9],
            ambient_temp_c_series=[25.0],
        )
