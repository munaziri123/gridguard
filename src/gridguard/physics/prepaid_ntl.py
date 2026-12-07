"""Prepaid (Cashpower / STS) to Distribution Transformer NTL & ROI Engine.

Addresses the reality of African distribution grids (including Rwanda REG/EUCL):
most customers use irregular prepaid token purchases rather than 15-minute AMI
smart meters. Standard smart-meter ML fails on prepaid grids because customers
buy energy in lump sums across multi-day intervals.

This module:
1. Converts irregular prepaid token purchases into time-weighted daily energy
   consumption rates (eliminating false positives on non-purchase days).
2. Computes rolling transformer-level energy balances:
   ``NTL_kWh = Transformer_Sent_kWh - Technical_Loss_kWh - Prepaid_Consumed_kWh``.
3. Detects individual customer sudden-drop / zero-vending anomalies (bypass risk).
4. Ranks transformers by net financial recovery (tariff revenue - truck-roll cost).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Annotated

from pydantic import AwareDatetime, Field, StrictBool, StrictFloat, StrictStr, field_validator

from gridguard.contracts import CanonicalIdentifier, ContractModel, _normalize_utc


class PrepaidPurchaseEvent(ContractModel):
    """Single STS / Cashpower token purchase record."""

    purchase_id: CanonicalIdentifier
    customer_id: CanonicalIdentifier
    transformer_id: CanonicalIdentifier
    purchased_at: AwareDatetime
    kwh: Annotated[StrictFloat, Field(gt=0.0)]

    @field_validator("purchased_at")
    @classmethod
    def normalize_ts(cls, v: datetime) -> datetime:
        return _normalize_utc(v)


class TransformerEnergyReading(ContractModel):
    """Total energy sent out from a distribution transformer over a window."""

    transformer_id: CanonicalIdentifier
    window_start: AwareDatetime
    window_end: AwareDatetime
    energy_sent_kwh: Annotated[StrictFloat, Field(ge=0.0)]
    technical_loss_kwh: Annotated[StrictFloat, Field(ge=0.0)]

    @field_validator("window_start", "window_end")
    @classmethod
    def normalize_ts(cls, v: datetime) -> datetime:
        return _normalize_utc(v)


class CustomerBypassAlert(ContractModel):
    """Flags a customer whose prepaid vending rate collapsed (potential meter bypass)."""

    customer_id: CanonicalIdentifier
    transformer_id: CanonicalIdentifier
    baseline_kwh_per_day: float
    recent_kwh_per_day: float
    drop_pct: float


class TransformerNTLAssessment(ContractModel):
    """Transformer-level NTL diagnosis and economic crew-dispatch priority."""

    transformer_id: CanonicalIdentifier
    energy_sent_kwh: float
    technical_loss_kwh: float
    prepaid_consumed_kwh: float
    unexplained_ntl_kwh: float
    ntl_pct: float
    estimated_monthly_loss_usd: float
    net_recovery_usd: float
    dispatch_recommended: StrictBool
    flagged_customers: tuple[CustomerBypassAlert, ...]
    explanation: StrictStr


def _allocate_customer_kwh_in_window(
    purchases: list[PrepaidPurchaseEvent],
    window_start: datetime,
    window_end: datetime,
) -> float:
    """Allocate a customer's lump-sum token purchases across [window_start, window_end].

    Each purchase ``i`` covers the interval ``[t_i, t_{i+1})`` at a constant rate
    ``kwh_i / (t_{i+1} - t_i)``. For the final purchase, its rate is estimated from
    the customer's historical average daily rate (or 7-day default horizon).
    """
    if not purchases or window_end <= window_start:
        return 0.0

    ordered = sorted(purchases, key=lambda p: p.purchased_at)
    total_kwh = 0.0

    # Compute average consumption rate from closed intervals for tail extrapolation
    closed_rates: list[float] = []
    for i in range(len(ordered) - 1):
        dt_days = (ordered[i + 1].purchased_at - ordered[i].purchased_at).total_seconds() / 86400.0
        if dt_days > 0.01:
            closed_rates.append(ordered[i].kwh / dt_days)
    avg_rate_per_day = sum(closed_rates) / len(closed_rates) if closed_rates else None

    for i, p in enumerate(ordered):
        seg_start = p.purchased_at
        if i + 1 < len(ordered):
            seg_end = ordered[i + 1].purchased_at
        else:
            # Extrapolate tail using historical daily burn rate (fallback: 7 days)
            est_days = (p.kwh / avg_rate_per_day) if avg_rate_per_day else 7.0
            est_days = max(1.0, min(est_days, 60.0))
            seg_end = datetime.fromtimestamp(
                seg_start.timestamp() + est_days * 86400.0,
                tz=seg_start.tzinfo,
            )

        seg_seconds = (seg_end - seg_start).total_seconds()
        if seg_seconds <= 0:
            continue

        overlap_start = max(seg_start, window_start)
        overlap_end = min(seg_end, window_end)
        if overlap_end > overlap_start:
            overlap_frac = (overlap_end - overlap_start).total_seconds() / seg_seconds
            total_kwh += p.kwh * overlap_frac

    return total_kwh


def assess_transformer_prepaid_ntl(
    reading: TransformerEnergyReading,
    purchases: list[PrepaidPurchaseEvent],
    *,
    tariff_usd_per_kwh: float = 0.20,
    inspection_cost_usd: float = 45.0,
    ntl_alert_threshold_pct: float = 5.0,
    customer_drop_threshold_pct: float = 60.0,
) -> TransformerNTLAssessment:
    """Evaluate transformer-level NTL and rank dispatch ROI from prepaid vending data."""
    if reading.window_end <= reading.window_start:
        raise ValueError("window_end must be strictly after window_start.")

    tx_purchases = [p for p in purchases if p.transformer_id == reading.transformer_id]
    by_customer: dict[str, list[PrepaidPurchaseEvent]] = defaultdict(list)
    for p in tx_purchases:
        by_customer[p.customer_id].append(p)

    prepaid_consumed = 0.0
    flagged: list[CustomerBypassAlert] = []
    window_mid = datetime.fromtimestamp(
        (reading.window_start.timestamp() + reading.window_end.timestamp()) / 2.0,
        tz=reading.window_start.tzinfo,
    )
    first_half_days = max(0.1, (window_mid - reading.window_start).total_seconds() / 86400.0)
    second_half_days = max(0.1, (reading.window_end - window_mid).total_seconds() / 86400.0)

    for cust_id, cust_purchases in sorted(by_customer.items()):
        prepaid_consumed += _allocate_customer_kwh_in_window(
            cust_purchases, reading.window_start, reading.window_end
        )

        # Compare first half vs second half of window to spot sudden vending collapse
        early_kwh = _allocate_customer_kwh_in_window(
            cust_purchases, reading.window_start, window_mid
        )
        late_kwh = _allocate_customer_kwh_in_window(cust_purchases, window_mid, reading.window_end)
        early_rate = early_kwh / first_half_days
        late_rate = late_kwh / second_half_days
        if early_rate > 0.5:
            drop_pct = ((early_rate - late_rate) / early_rate) * 100.0
            if drop_pct >= customer_drop_threshold_pct:
                flagged.append(
                    CustomerBypassAlert(
                        customer_id=cust_id,
                        transformer_id=reading.transformer_id,
                        baseline_kwh_per_day=round(early_rate, 3),
                        recent_kwh_per_day=round(late_rate, 3),
                        drop_pct=round(drop_pct, 1),
                    )
                )

    unexplained = max(0.0, reading.energy_sent_kwh - reading.technical_loss_kwh - prepaid_consumed)
    ntl_pct = (
        (unexplained / reading.energy_sent_kwh) * 100.0 if reading.energy_sent_kwh > 0 else 0.0
    )

    window_days = max(1.0, (reading.window_end - reading.window_start).total_seconds() / 86400.0)
    monthly_ntl_kwh = unexplained * (30.0 / window_days)
    monthly_loss_usd = monthly_ntl_kwh * tariff_usd_per_kwh
    net_recovery_usd = monthly_loss_usd - inspection_cost_usd
    dispatch = ntl_pct >= ntl_alert_threshold_pct and net_recovery_usd > 0.0

    explanation = (
        f"Transformer {reading.transformer_id}: sent {reading.energy_sent_kwh:.1f} kWh, "
        f"technical loss {reading.technical_loss_kwh:.1f} kWh, "
        f"prepaid consumed {prepaid_consumed:.1f} kWh -> "
        f"unexplained NTL {unexplained:.1f} kWh ({ntl_pct:.1f}%). "
        f"Est. monthly recovery: ${monthly_loss_usd:.2f} "
        f"(net after ${inspection_cost_usd:.0f} crew cost: ${net_recovery_usd:.2f})."
    )

    return TransformerNTLAssessment(
        transformer_id=reading.transformer_id,
        energy_sent_kwh=round(reading.energy_sent_kwh, 2),
        technical_loss_kwh=round(reading.technical_loss_kwh, 2),
        prepaid_consumed_kwh=round(prepaid_consumed, 2),
        unexplained_ntl_kwh=round(unexplained, 2),
        ntl_pct=round(ntl_pct, 2),
        estimated_monthly_loss_usd=round(monthly_loss_usd, 2),
        net_recovery_usd=round(net_recovery_usd, 2),
        dispatch_recommended=dispatch,
        flagged_customers=tuple(flagged),
        explanation=explanation,
    )
