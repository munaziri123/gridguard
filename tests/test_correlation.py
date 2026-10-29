from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from gridguard.contracts import AssetReference, EventRecord
from gridguard.correlation import (
    CorrelationConfig,
    CorrelationRule,
    correlate_events,
)

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def event(
    event_id: str,
    *,
    seconds: int = 0,
    asset_id: str | None = "breaker-1",
    network_id: str | None = "network-1",
    evidence_ids: tuple[str, ...] = (),
) -> EventRecord:
    asset = (
        AssetReference(asset_id=asset_id, asset_type="breaker", network_id=network_id)
        if asset_id is not None
        else None
    )
    return EventRecord(
        event_id=event_id,
        event_type="protection_alarm",
        source_id="scada-source-1",
        event_time=NOW + timedelta(seconds=seconds),
        observed_at=NOW + timedelta(seconds=seconds + 1),
        asset=asset,
        evidence_ids=evidence_ids,
        description="Test event",
    )


def test_same_asset_events_inside_window_are_grouped_with_explanation() -> None:
    result = correlate_events([event("evt-2", seconds=30), event("evt-1")])

    assert result.input_event_count == 2
    assert len(result.groups) == 1
    group = result.groups[0]
    assert group.event_ids == ("evt-1", "evt-2")
    assert group.links[0].rules == (CorrelationRule.SAME_ASSET_WITHIN_WINDOW,)
    assert group.root_cause is None


def test_same_asset_events_outside_window_are_not_grouped() -> None:
    result = correlate_events([event("evt-1"), event("evt-2", seconds=301)])

    assert result.groups == ()
    assert result.ungrouped_event_ids == ("evt-1", "evt-2")


def test_different_assets_are_not_grouped_without_shared_evidence() -> None:
    result = correlate_events(
        [event("evt-1", asset_id="breaker-1"), event("evt-2", asset_id="breaker-2")]
    )

    assert not result.groups
    assert len(result.ungrouped_event_ids) == 2


def test_shared_evidence_correlates_events_even_without_asset() -> None:
    result = correlate_events(
        [
            event("evt-1", asset_id=None, evidence_ids=("measurement-9",)),
            event("evt-2", asset_id=None, evidence_ids=("measurement-9",)),
        ]
    )

    assert len(result.groups) == 1
    assert result.groups[0].links[0].rules == (CorrelationRule.SHARED_EVIDENCE,)


def test_pair_can_have_multiple_explanatory_rules() -> None:
    result = correlate_events(
        [
            event("evt-1", evidence_ids=("measurement-9",)),
            event("evt-2", seconds=10, evidence_ids=("measurement-9",)),
        ]
    )

    assert len(result.groups[0].links[0].rules) == 2


def test_network_mismatch_prevents_same_asset_rule() -> None:
    result = correlate_events(
        [event("evt-1", network_id="network-1"), event("evt-2", network_id="network-2")]
    )

    assert not result.groups


def test_input_order_does_not_change_group_membership() -> None:
    events = [event("evt-3", seconds=60), event("evt-1"), event("evt-2", seconds=30)]

    first = correlate_events(events)
    second = correlate_events(reversed(events))

    assert first.groups == second.groups
    assert first.ungrouped_event_ids == second.ungrouped_event_ids


def test_duplicate_event_ids_are_rejected() -> None:
    with pytest.raises(ValueError, match="unique"):
        correlate_events([event("evt-1"), event("evt-1", seconds=1)])


def test_unvalidated_input_types_are_rejected() -> None:
    with pytest.raises(TypeError, match="validated EventRecord"):
        correlate_events([{"event_id": "evt-1"}])  # type: ignore[list-item]


def test_string_is_not_treated_as_an_event_iterable() -> None:
    with pytest.raises(TypeError, match="iterable of EventRecord"):
        correlate_events("not-events")  # type: ignore[arg-type]


def test_event_batch_limit_is_enforced() -> None:
    policy = CorrelationConfig(max_events=2)
    with pytest.raises(ValueError, match="max_events"):
        correlate_events([event("evt-1"), event("evt-2"), event("evt-3")], config=policy)


def test_invalid_correlation_thresholds_are_rejected() -> None:
    with pytest.raises(ValidationError):
        CorrelationConfig(time_window=timedelta(0))
    with pytest.raises(ValidationError):
        CorrelationConfig(max_events=0)
    with pytest.raises(ValidationError):
        CorrelationConfig(min_group_size=3, max_events=2)


def test_transitive_groups_are_explicitly_connected_by_pairwise_links() -> None:
    result = correlate_events(
        [event("evt-a"), event("evt-b", seconds=240), event("evt-c", seconds=480)]
    )

    assert len(result.groups) == 1
    assert len(result.groups[0].links) == 2
    assert result.groups[0].event_ids == ("evt-a", "evt-b", "evt-c")


def test_empty_batch_is_valid() -> None:
    result = correlate_events([])

    assert result.input_event_count == 0
    assert result.groups == ()
    assert result.ungrouped_event_ids == ()


def test_dense_shared_evidence_produces_all_expected_links() -> None:
    count = 100
    events = [
        event(
            f"evt-{index:03d}",
            asset_id=None,
            evidence_ids=("shared-measurement",),
        )
        for index in range(count)
    ]

    result = correlate_events(events)

    assert len(result.groups) == 1
    assert len(result.groups[0].event_ids) == count
    assert len(result.groups[0].links) == count * (count - 1) // 2
    assert all(link.rules == (CorrelationRule.SHARED_EVIDENCE,) for link in result.groups[0].links)


def test_duplicate_evidence_ids_are_rejected_by_event_contract() -> None:
    with pytest.raises(ValidationError, match="evidence_ids must not contain duplicates"):
        event(
            "evt-1",
            asset_id=None,
            evidence_ids=("measurement-9", "measurement-9"),
        )


def test_valid_shared_evidence_creates_only_one_link_per_pair() -> None:
    result = correlate_events(
        [
            event("evt-1", asset_id=None, evidence_ids=("measurement-9",)),
            event("evt-2", asset_id=None, evidence_ids=("measurement-9",)),
        ]
    )

    assert len(result.groups) == 1
    assert len(result.groups[0].links) == 1
    assert result.groups[0].links[0].rules == (CorrelationRule.SHARED_EVIDENCE,)
