"""Unit tests for Rwanda Cashpower / STS prepaid-to-transformer NTL engine."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from gridguard.physics import (
    PrepaidPurchaseEvent,
    TransformerEnergyReading,
    assess_transformer_prepaid_ntl,
)

T0 = datetime(2026, 11, 1, 0, 0, tzinfo=UTC)


def test_prepaid_lump_sum_purchases_no_false_positive():
    # Customer buys 140 kWh on Day 0, Day 14, Day 28 (10 kWh/day)
    # Over a 14-day window [Day 0, Day 14), exactly 140 kWh is consumed.
    purchases = [
        PrepaidPurchaseEvent(
            purchase_id="p-1",
            customer_id="cust-001",
            transformer_id="tx-kigali-01",
            purchased_at=T0,
            kwh=140.0,
        ),
        PrepaidPurchaseEvent(
            purchase_id="p-2",
            customer_id="cust-001",
            transformer_id="tx-kigali-01",
            purchased_at=T0 + timedelta(days=14),
            kwh=140.0,
        ),
    ]
    reading = TransformerEnergyReading(
        transformer_id="tx-kigali-01",
        window_start=T0,
        window_end=T0 + timedelta(days=14),
        energy_sent_kwh=148.0,
        technical_loss_kwh=8.0,
    )

    result = assess_transformer_prepaid_ntl(reading, purchases)
    assert result.prepaid_consumed_kwh == 140.0
    assert result.unexplained_ntl_kwh == 0.0
    assert result.dispatch_recommended is False
    assert result.flagged_customers == ()


def test_prepaid_detects_bypass_and_ranks_roi():
    # Customer A: steady 10 kWh/day across 28 days (280 kWh)
    # Customer B: 15 kWh/day in first 14 days (210 kWh), then stops vending (bypassed meter!)
    purchases = [
        PrepaidPurchaseEvent(
            purchase_id="pa-1",
            customer_id="cust-a",
            transformer_id="tx-kigali-02",
            purchased_at=T0,
            kwh=140.0,
        ),
        PrepaidPurchaseEvent(
            purchase_id="pa-2",
            customer_id="cust-a",
            transformer_id="tx-kigali-02",
            purchased_at=T0 + timedelta(days=14),
            kwh=140.0,
        ),
        PrepaidPurchaseEvent(
            purchase_id="pb-1",
            customer_id="cust-b",
            transformer_id="tx-kigali-02",
            purchased_at=T0,
            kwh=210.0,
        ),
        PrepaidPurchaseEvent(
            purchase_id="pb-2",
            customer_id="cust-b",
            transformer_id="tx-kigali-02",
            purchased_at=T0 + timedelta(days=14),
            kwh=14.0,  # Collapsed from 15 kWh/day to 1 kWh/day
        ),
    ]
    # Transformer actually delivered 700 kWh + 30 kWh technical loss = 730 kWh
    # Prepaid accounted for ~490 + 14 = 504 kWh -> ~196 kWh stolen
    reading = TransformerEnergyReading(
        transformer_id="tx-kigali-02",
        window_start=T0,
        window_end=T0 + timedelta(days=28),
        energy_sent_kwh=730.0,
        technical_loss_kwh=30.0,
    )

    result = assess_transformer_prepaid_ntl(
        reading,
        purchases,
        tariff_usd_per_kwh=0.20,
        inspection_cost_usd=25.0,
    )
    assert result.unexplained_ntl_kwh > 150.0
    assert result.ntl_pct > 20.0
    assert result.dispatch_recommended is True
    assert result.net_recovery_usd > 0.0
    assert len(result.flagged_customers) == 1
    assert result.flagged_customers[0].customer_id == "cust-b"
    assert result.flagged_customers[0].drop_pct >= 60.0
