"""Deterministic event correlation for GRIDGUARD AI.

This module groups events using explicit, reviewable relationships. A correlation
is not a diagnosis or proof of causality. It performs no I/O and issues no control
commands. Inputs are normalized EventRecord contracts; results preserve the
observed event IDs and the rule that connected each pair.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

from gridguard.contracts import EventRecord


class CorrelationRule(StrEnum):
    SAME_ASSET_WITHIN_WINDOW = "same_asset_within_window"
    SHARED_EVIDENCE = "shared_evidence"


class CorrelationConfig(BaseModel):
    """Conservative, configurable correlation thresholds."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    time_window: timedelta = Field(default=timedelta(minutes=5))
    min_group_size: StrictInt = 2
    max_events: StrictInt = 10_000

    @field_validator("time_window")
    @classmethod
    def validate_window(cls, value: timedelta) -> timedelta:
        if not isinstance(value, timedelta) or value <= timedelta(0):
            raise ValueError("time_window must be a positive timedelta.")
        if value > timedelta(days=1):
            raise ValueError("time_window must not exceed 24 hours.")
        return value

    @field_validator("min_group_size", "max_events")
    @classmethod
    def validate_positive_limits(cls, value: int) -> int:
        if isinstance(value, bool) or value < 1:
            raise ValueError("Correlation limits must be positive integers.")
        return value

    @model_validator(mode="after")
    def validate_group_limit(self) -> CorrelationConfig:
        if self.min_group_size > self.max_events:
            raise ValueError("min_group_size cannot exceed max_events.")
        return self


class CorrelationLink(BaseModel):
    """Explainable edge between two observed events."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    event_id_a: StrictStr
    event_id_b: StrictStr
    rules: tuple[CorrelationRule, ...]

    @model_validator(mode="after")
    def validate_link(self) -> CorrelationLink:
        if self.event_id_a == self.event_id_b:
            raise ValueError("A correlation link must connect two different events.")
        if not self.rules or len(self.rules) != len(set(self.rules)):
            raise ValueError("A correlation link requires unique, non-empty rules.")
        return self


class CorrelationGroup(BaseModel):
    """Connected event cluster with explicit evidence and no inferred root cause."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    group_id: StrictStr
    event_ids: tuple[StrictStr, ...]
    links: tuple[CorrelationLink, ...]
    correlation_window_seconds: float
    root_cause: None = None

    @model_validator(mode="after")
    def validate_group(self) -> CorrelationGroup:
        if len(self.event_ids) < 2 or len(self.event_ids) != len(set(self.event_ids)):
            raise ValueError("A correlation group requires at least two unique event IDs.")
        member_ids = set(self.event_ids)
        if any(
            link.event_id_a not in member_ids or link.event_id_b not in member_ids
            for link in self.links
        ):
            raise ValueError("All correlation links must reference group members.")
        if not self.links:
            raise ValueError("A correlation group must contain at least one link.")
        return self


@dataclass(frozen=True, slots=True)
class CorrelationResult:
    """Stable output of one correlation pass."""

    groups: tuple[CorrelationGroup, ...]
    ungrouped_event_ids: tuple[str, ...]
    input_event_count: int


def correlate_events(
    events: Iterable[EventRecord],
    *,
    config: CorrelationConfig | None = None,
) -> CorrelationResult:
    """Group events by shared asset/time proximity or shared evidence IDs.

    Pairwise links are deterministic and explainable. Connected components may
    span longer than the configured window through a chain of pairwise links;
    the window applies to each same-asset pair, not necessarily the whole group.
    Events are sorted by event_time then event_id before processing. Duplicate
    event IDs are rejected rather than silently merged.
    """
    policy = config or CorrelationConfig()
    if isinstance(events, (str, bytes, bytearray)):
        raise TypeError("events must be an iterable of EventRecord objects.")

    try:
        materialized = tuple(events)
    except Exception as exc:
        raise TypeError("events must be a readable iterable of EventRecord objects.") from exc

    if len(materialized) > policy.max_events:
        raise ValueError("Event batch exceeds configured max_events.")
    if any(not isinstance(event, EventRecord) for event in materialized):
        raise TypeError("Every input must be a validated EventRecord.")

    ids = [event.event_id for event in materialized]
    if len(ids) != len(set(ids)):
        raise ValueError("Event IDs must be unique within a correlation batch.")

    ordered = tuple(sorted(materialized, key=lambda event: (event.event_time, event.event_id)))
    index_by_id = {event.event_id: index for index, event in enumerate(ordered)}
    pair_rules: dict[tuple[str, str], set[CorrelationRule]] = {}

    asset_buckets: dict[tuple[str, str], list[EventRecord]] = {}
    evidence_buckets: dict[str, list[EventRecord]] = {}

    for event in ordered:
        if event.asset is not None:
            key = (event.asset.network_id, event.asset.asset_id)
            asset_buckets.setdefault(key, []).append(event)

        # An event contributes only once per evidence ID.
        for evidence_id in set(event.evidence_ids):
            evidence_buckets.setdefault(evidence_id, []).append(event)

    def add_rule(
        left: EventRecord,
        right: EventRecord,
        rule: CorrelationRule,
    ) -> None:
        if index_by_id[left.event_id] > index_by_id[right.event_id]:
            left, right = right, left
        pair = (left.event_id, right.event_id)
        pair_rules.setdefault(pair, set()).add(rule)

    # Only compare same-asset events whose timestamps can meet the time window.
    window = policy.time_window
    for bucket in asset_buckets.values():
        right_start = 0
        for left_index, left in enumerate(bucket):
            right_start = max(right_start, left_index + 1)
            right_index = right_start

            while right_index < len(bucket):
                right = bucket[right_index]
                if right.event_time - left.event_time > window:
                    break
                add_rule(left, right, CorrelationRule.SAME_ASSET_WITHIN_WINDOW)
                right_index += 1

    # Avoid allocating a new suffix list for every left-hand event.
    # Dense shared-evidence buckets still necessarily produce pairwise links.
    for bucket in evidence_buckets.values():
        bucket_size = len(bucket)
        for left_index in range(bucket_size - 1):
            left = bucket[left_index]
            for right_index in range(left_index + 1, bucket_size):
                add_rule(
                    left,
                    bucket[right_index],
                    CorrelationRule.SHARED_EVIDENCE,
                )

    ordered_pairs = sorted(
        pair_rules,
        key=lambda pair: (index_by_id[pair[0]], index_by_id[pair[1]]),
    )

    links: list[CorrelationLink] = []
    adjacency: dict[str, set[str]] = {event.event_id: set() for event in ordered}
    links_by_event: dict[str, list[CorrelationLink]] = {event.event_id: [] for event in ordered}

    for event_id_a, event_id_b in ordered_pairs:
        rules = pair_rules[(event_id_a, event_id_b)]
        link = CorrelationLink(
            event_id_a=event_id_a,
            event_id_b=event_id_b,
            rules=tuple(rule for rule in CorrelationRule if rule in rules),
        )
        links.append(link)
        adjacency[event_id_a].add(event_id_b)
        adjacency[event_id_b].add(event_id_a)
        links_by_event[event_id_a].append(link)
        links_by_event[event_id_b].append(link)

    event_by_id = {event.event_id: event for event in ordered}
    seen: set[str] = set()
    groups: list[CorrelationGroup] = []
    ungrouped: list[str] = []

    for event in ordered:
        start = event.event_id
        if start in seen:
            continue

        stack = [start]
        component: set[str] = set()

        while stack:
            current = stack.pop()
            if current in component:
                continue
            component.add(current)
            stack.extend(adjacency[current] - component)

        seen.update(component)

        if len(component) < policy.min_group_size:
            ungrouped.extend(
                sorted(component, key=lambda event_id: (event_by_id[event_id].event_time, event_id))
            )
            continue

        member_ids = tuple(
            sorted(component, key=lambda event_id: (event_by_id[event_id].event_time, event_id))
        )
        member_set = set(member_ids)
        member_links = tuple(
            link
            for event_id in member_ids
            for link in links_by_event[event_id]
            if link.event_id_a == event_id and link.event_id_b in member_set
        )

        group_id = "corr-" + "-".join(member_ids)
        groups.append(
            CorrelationGroup(
                group_id=group_id,
                event_ids=member_ids,
                links=member_links,
                correlation_window_seconds=window.total_seconds(),
                root_cause=None,
            )
        )

    groups.sort(key=lambda group: group.event_ids)

    return CorrelationResult(
        groups=tuple(groups),
        ungrouped_event_ids=tuple(ungrouped),
        input_event_count=len(ordered),
    )
