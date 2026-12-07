"""IEEE C57.91 Distribution Transformer Thermal-Aging & Failure Risk Engine.

Models top-oil temperature rise, winding hotspot temperature, and Arrhenius
insulation aging acceleration factor (F_AA) from transformer load ratio (K) and
ambient temperature. Used to detect impending thermal burnout caused by
overloading, illegal taps, or high ambient heat before catastrophic failure.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Annotated

from pydantic import Field, StrictBool, StrictFloat, StrictStr

from gridguard.contracts import CanonicalIdentifier, ContractModel


class TransformerThermalParams(ContractModel):
    """IEEE C57.91 thermal constants for a mineral-oil distribution transformer."""

    transformer_id: CanonicalIdentifier
    rated_kva: Annotated[StrictFloat, Field(gt=0.0)] = 315.0
    top_oil_rise_rated_c: Annotated[StrictFloat, Field(gt=0.0)] = 55.0
    hotspot_gradient_rated_c: Annotated[StrictFloat, Field(gt=0.0)] = 23.0
    loss_ratio_r: Annotated[StrictFloat, Field(gt=0.0)] = 5.0
    oil_exponent_n: Annotated[StrictFloat, Field(gt=0.0)] = 0.8
    winding_exponent_m: Annotated[StrictFloat, Field(gt=0.0)] = 0.8
    oil_time_constant_hr: Annotated[StrictFloat, Field(gt=0.0)] = 3.0
    winding_time_constant_hr: Annotated[StrictFloat, Field(gt=0.0)] = 0.1


class TransformerThermalState(ContractModel):
    """Thermal and insulation-aging assessment over a load/ambient series."""

    transformer_id: CanonicalIdentifier
    peak_load_pu: float
    peak_top_oil_c: float
    peak_hotspot_c: float
    max_aging_factor: float
    equivalent_aging_hours: float
    hours_simulated: float
    burnout_risk: StrictBool
    risk_level: StrictStr
    explanation: StrictStr


def simulate_transformer_thermal_aging(
    params: TransformerThermalParams,
    *,
    load_pu_series: Sequence[float],
    ambient_temp_c_series: Sequence[float],
    step_hours: float = 0.25,
    initial_top_oil_c: float | None = None,
) -> TransformerThermalState:
    """Simulate IEEE C57.91 top-oil, hotspot, and insulation loss of life.

    ``load_pu_series`` is apparent load divided by ``rated_kva`` (e.g. 1.15 = 115%).
    """
    if not load_pu_series:
        raise ValueError("load_pu_series must not be empty.")
    if len(load_pu_series) != len(ambient_temp_c_series):
        raise ValueError("load_pu_series and ambient_temp_c_series must have equal length.")
    if step_hours <= 0.0:
        raise ValueError("step_hours must be positive.")

    top_oil = (
        initial_top_oil_c
        if initial_top_oil_c is not None
        else float(ambient_temp_c_series[0]) + 20.0
    )
    hotspot_rise = 10.0

    peak_load = 0.0
    peak_top_oil = top_oil
    peak_hotspot = top_oil + hotspot_rise
    max_faa = 0.0
    eq_aging_hours = 0.0

    for k_raw, amb in zip(load_pu_series, ambient_temp_c_series, strict=True):
        k = max(0.0, float(k_raw))
        peak_load = max(peak_load, k)

        # Ultimate top-oil rise under load K
        num = (k**2) * params.loss_ratio_r + 1.0
        den = params.loss_ratio_r + 1.0
        ultimate_top_oil_rise = params.top_oil_rise_rated_c * ((num / den) ** params.oil_exponent_n)
        ultimate_top_oil = float(amb) + ultimate_top_oil_rise

        # Exponential Euler step for top-oil temperature
        alpha_oil = 1.0 - math.exp(-step_hours / params.oil_time_constant_hr)
        top_oil = top_oil + alpha_oil * (ultimate_top_oil - top_oil)

        # Ultimate winding hotspot gradient above top-oil
        ultimate_hs_rise = params.hotspot_gradient_rated_c * (
            k ** (2.0 * params.winding_exponent_m)
        )
        alpha_w = 1.0 - math.exp(-step_hours / params.winding_time_constant_hr)
        hotspot_rise = hotspot_rise + alpha_w * (ultimate_hs_rise - hotspot_rise)

        hotspot_c = top_oil + hotspot_rise
        peak_top_oil = max(peak_top_oil, top_oil)
        peak_hotspot = max(peak_hotspot, hotspot_c)

        # IEEE C57.91 Arrhenius aging acceleration factor (reference 110 C)
        faa = math.exp((15000.0 / 383.0) - (15000.0 / (hotspot_c + 273.0)))
        max_faa = max(max_faa, faa)
        eq_aging_hours += faa * step_hours

    hours_simulated = len(load_pu_series) * step_hours
    aging_ratio = eq_aging_hours / hours_simulated

    if peak_hotspot >= 130.0 or aging_ratio >= 5.0:
        risk_level = "CRITICAL_IMMEDIATE_DERATE"
        burnout_risk = True
    elif peak_hotspot >= 110.0 or aging_ratio >= 1.5:
        risk_level = "HIGH_ACCELERATED_AGING"
        burnout_risk = True
    else:
        risk_level = "NORMAL_WITHIN_DESIGN"
        burnout_risk = False

    explanation = (
        f"Transformer {params.transformer_id}: peak load {peak_load:.2f} pu, "
        f"peak hotspot {peak_hotspot:.1f} C (top-oil {peak_top_oil:.1f} C), "
        f"equivalent aging {eq_aging_hours:.2f} h over {hours_simulated:.1f} h "
        f"(max F_AA={max_faa:.2f}x) -> {risk_level}."
    )

    return TransformerThermalState(
        transformer_id=params.transformer_id,
        peak_load_pu=round(peak_load, 3),
        peak_top_oil_c=round(peak_top_oil, 2),
        peak_hotspot_c=round(peak_hotspot, 2),
        max_aging_factor=round(max_faa, 3),
        equivalent_aging_hours=round(eq_aging_hours, 3),
        hours_simulated=round(hours_simulated, 2),
        burnout_risk=burnout_risk,
        risk_level=risk_level,
        explanation=explanation,
    )
