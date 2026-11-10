"""Network topology and digital-twin representation for GRIDGUARD AI.

Stage 2: Grid Data and Digital-Twin Foundation.
Provides explicit graph connectivity, versioning, effective-time validation,
and network state calculation capabilities.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import (
    AwareDatetime,
    Field,
    StrictStr,
    field_validator,
    model_validator,
)

from gridguard.assets import (
    BusAsset,
    OperationalState,
    SwitchingDeviceAsset,
    TransformerAsset,
    TransmissionLineAsset,
)
from gridguard.contracts import (
    CanonicalIdentifier,
    ContractModel,
    _normalize_utc,
    _validate_identifier,
)


class TopologyValidationError(ValueError):
    """Network graph inconsistency or illegal electrical connection."""


class TopologySnapshot(ContractModel):
    """Immutable, versioned snapshot of an electrical network's topology."""

    network_id: CanonicalIdentifier
    topology_version: CanonicalIdentifier
    effective_from: AwareDatetime
    effective_until: AwareDatetime | None = None
    buses: tuple[BusAsset, ...]
    lines: tuple[TransmissionLineAsset, ...]
    transformers: tuple[TransformerAsset, ...]
    switches: tuple[SwitchingDeviceAsset, ...] = ()
    description: Annotated[StrictStr, Field(max_length=1024)] = "Network topology snapshot"

    @field_validator("network_id", "topology_version")
    @classmethod
    def validate_canonical_ids(cls, value: str) -> str:
        return _validate_identifier(value)

    @field_validator("effective_from", "effective_until")
    @classmethod
    def normalize_dates(cls, value: datetime | None) -> datetime | None:
        return _normalize_utc(value) if value is not None else None

    @model_validator(mode="after")
    def validate_topological_consistency(self) -> TopologySnapshot:
        """Validate that all branches connect to existing buses defined in this snapshot."""
        bus_ids = {b.asset_id for b in self.buses}

        # Validate line terminal connections
        for line in self.lines:
            if line.from_bus_id not in bus_ids:
                raise TopologyValidationError(
                    f"Line '{line.asset_id}' references unknown from_bus_id '{line.from_bus_id}'."
                )
            if line.to_bus_id not in bus_ids:
                raise TopologyValidationError(
                    f"Line '{line.asset_id}' references unknown to_bus_id '{line.to_bus_id}'."
                )
            if line.from_bus_id == line.to_bus_id:
                raise TopologyValidationError(
                    f"Line '{line.asset_id}' connects a bus to itself: '{line.from_bus_id}'."
                )

        # Validate transformer terminals and voltage consistency
        buses_by_id = {b.asset_id: b for b in self.buses}
        for tx in self.transformers:
            if tx.from_bus_id not in bus_ids:
                raise TopologyValidationError(
                    f"Transformer '{tx.asset_id}' references unknown from_bus '{tx.from_bus_id}'."
                )
            if tx.to_bus_id not in bus_ids:
                raise TopologyValidationError(
                    f"Transformer '{tx.asset_id}' references unknown to_bus '{tx.to_bus_id}'."
                )
            if tx.from_bus_id == tx.to_bus_id:
                raise TopologyValidationError(
                    f"Transformer '{tx.asset_id}' connects identical buses: '{tx.from_bus_id}'."
                )
            # Electrical voltage consistency check
            bus_from = buses_by_id[tx.from_bus_id]
            bus_to = buses_by_id[tx.to_bus_id]
            expected_voltages = {round(tx.primary_voltage_kv, 2), round(tx.secondary_voltage_kv, 2)}
            actual_voltages = {
                round(bus_from.nominal_voltage_kv, 2),
                round(bus_to.nominal_voltage_kv, 2),
            }
            if expected_voltages != actual_voltages:
                err_msg = (
                    f"Transformer '{tx.asset_id}' ratings ({tx.primary_voltage_kv}kV/"
                    f"{tx.secondary_voltage_kv}kV) mismatch bus voltages "
                    f"({bus_from.nominal_voltage_kv}kV, {bus_to.nominal_voltage_kv}kV)."
                )
                raise TopologyValidationError(err_msg)

        # Validate switch terminal bus
        for sw in self.switches:
            if sw.bus_id not in bus_ids:
                raise TopologyValidationError(
                    f"Switch '{sw.asset_id}' references unknown bus_id '{sw.bus_id}'."
                )

        if self.effective_until is not None and self.effective_until <= self.effective_from:
            raise TopologyValidationError("effective_until must be strictly after effective_from.")

        return self


class NetworkGraph:
    """Explicit graph representation of the electricity grid network."""

    def __init__(self, snapshot: TopologySnapshot, *, energized_only: bool = False) -> None:
        self.snapshot = snapshot
        self.energized_only = energized_only
        self._adjacency: dict[str, set[str]] = {b.asset_id: set() for b in snapshot.buses}
        self._build_graph()

    def _build_graph(self) -> None:
        """Construct adjacency graph considering branch connectivity and operational status."""
        for line in self.snapshot.lines:
            if self.energized_only and line.operational_state != OperationalState.IN_SERVICE:
                continue
            self._adjacency[line.from_bus_id].add(line.to_bus_id)
            self._adjacency[line.to_bus_id].add(line.from_bus_id)

        for tx in self.snapshot.transformers:
            if self.energized_only and tx.operational_state != OperationalState.IN_SERVICE:
                continue
            self._adjacency[tx.from_bus_id].add(tx.to_bus_id)
            self._adjacency[tx.to_bus_id].add(tx.from_bus_id)

    def neighbors(self, bus_id: str) -> frozenset[str]:
        """Return adjacent bus IDs directly connected to the specified bus."""
        return frozenset(self._adjacency.get(bus_id, set()))

    def connected_components(self) -> tuple[tuple[str, ...], ...]:
        """Find all electrically connected islands/sub-networks in the grid."""
        visited: set[str] = set()
        components: list[tuple[str, ...]] = []

        for bus_id in sorted(self._adjacency.keys()):
            if bus_id in visited:
                continue

            island: set[str] = set()
            queue = [bus_id]

            while queue:
                curr = queue.pop(0)
                if curr in island:
                    continue
                island.add(curr)
                for neighbor in self._adjacency[curr]:
                    if neighbor not in island:
                        queue.append(neighbor)

            visited.update(island)
            components.append(tuple(sorted(island)))

        return tuple(components)

    def is_fully_connected(self) -> bool:
        """Check whether the grid network has a single connected component (no isolated islands)."""
        if not self._adjacency:
            return True
        return len(self.connected_components()) == 1
