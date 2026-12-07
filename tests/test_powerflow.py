"""Unit tests for pandapower AC power-flow solver and NTL residual engine."""

from __future__ import annotations

import pytest

from gridguard.dataset.provenance import DataOrigin
from gridguard.physics import (
    compute_feeder_loss_residual,
    solve_ieee33_powerflow,
)


def test_ieee33_ac_powerflow_converges_with_real_losses():
    result = solve_ieee33_powerflow(load_scale=1.0)

    assert result.converged is True
    assert result.origin == DataOrigin.PUBLIC_BENCHMARK
    assert result.total_load_mw == pytest.approx(3.715, rel=1e-2)
    assert result.total_technical_loss_mw > 0.15
    assert result.total_generation_mw == pytest.approx(
        result.total_load_mw + result.total_technical_loss_mw,
        rel=1e-3,
    )
    assert result.min_bus_voltage_pu < 0.95
    assert len(result.branches) > 30


def test_ieee33_ntl_injection_and_residual_localization():
    # Baseline: 0.5 MW unmetered theft injected at bus 17 (far end of feeder)
    theft_mw = 0.50
    result = solve_ieee33_powerflow(load_scale=1.0, extra_bus_loads_mw={17: theft_mw})

    assert result.converged is True
    # Substation sees total_generation_mw, but legitimate customer meters only see ~3.715 MW
    metered_legitimate_mw = 3.715
    residual = compute_feeder_loss_residual(
        substation_injected_mw=result.total_generation_mw,
        metered_customer_mw=metered_legitimate_mw,
        technical_loss_i2r_mw=result.total_technical_loss_mw,
        feeder_id="ieee33-test-feeder",
    )

    assert residual.suspected_theft_or_unmetered is True
    assert residual.unexplained_ntl_mw == pytest.approx(theft_mw, abs=0.02)
    assert residual.ntl_ratio_pct > 5.0
