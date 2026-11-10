"""Production-grade test suite for Stage 2: Grid Assets and Digital-Twin Topology."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from gridguard.assets import (
    AssetKind,
    AssetRegistry,
    BusAsset,
    OperationalState,
    RenewableGeneratorAsset,
    RenewableType,
    SubstationAsset,
    TransformerAsset,
    TransmissionLineAsset,
    VoltageLevel,
)
from gridguard.topology import (
    NetworkGraph,
    TopologySnapshot,
)

NOW = datetime(2026, 11, 10, 0, 0, tzinfo=UTC)


def make_substation(
    substation_id: str = "sub-jabana",
    name: str = "Jabana Thermal & Substation",
    voltage: float = 110.0,
) -> SubstationAsset:
    return SubstationAsset(
        asset_id=substation_id,
        name=name,
        network_id="rwanda-national-grid",
        nominal_voltage_kv=voltage,
        latitude=-1.9167,
        longitude=30.0500,
        created_at=NOW,
        effective_from=NOW,
    )


def make_bus(
    bus_id: str,
    substation_id: str,
    voltage: float = 110.0,
) -> BusAsset:
    return BusAsset(
        asset_id=bus_id,
        name=f"Busbar {bus_id}",
        network_id="rwanda-national-grid",
        substation_id=substation_id,
        nominal_voltage_kv=voltage,
        voltage_level=VoltageLevel.HV_110KV,
        created_at=NOW,
        effective_from=NOW,
    )


def test_substation_creation_and_coordinates_validation():
    sub = make_substation()
    assert sub.kind == AssetKind.SUBSTATION
    assert sub.nominal_voltage_kv == 110.0
    assert sub.operational_state == OperationalState.IN_SERVICE

    # Out of range coordinates
    with pytest.raises(ValueError, match="Latitude"):
        SubstationAsset(
            asset_id="sub-invalid",
            name="Invalid Substation",
            network_id="rwanda-national-grid",
            nominal_voltage_kv=110.0,
            latitude=95.0,  # Invalid
            longitude=30.0,
            created_at=NOW,
            effective_from=NOW,
        )


def test_asset_registry_operations():
    registry = AssetRegistry()
    sub = make_substation()
    bus = make_bus("bus-jabana-110", sub.asset_id)

    registry.register(sub)
    registry.register(bus)

    assert registry.count() == 2
    assert registry.get(sub.asset_id) == sub
    assert registry.get("non-existent") is None

    # Duplicate registration
    with pytest.raises(ValueError, match="already registered"):
        registry.register(sub)

    # Queries
    substations = registry.get_by_kind(AssetKind.SUBSTATION)
    assert len(substations) == 1
    assert substations[0].asset_id == sub.asset_id

    equipment = registry.get_by_substation(sub.asset_id)
    assert len(equipment) == 2


def test_renewable_generator_asset():
    solar_plant = RenewableGeneratorAsset(
        asset_id="gen-rwamagana-solar",
        name="Rwamagana Solar PV Plant",
        network_id="rwanda-national-grid",
        substation_id="sub-rwamagana",
        bus_id="bus-rwamagana-30",
        source_type=RenewableType.SOLAR,
        installed_capacity_mw=8.5,
        created_at=NOW,
        effective_from=NOW,
    )
    assert solar_plant.kind == AssetKind.RENEWABLE_GENERATOR
    assert solar_plant.source_type == RenewableType.SOLAR
    assert solar_plant.installed_capacity_mw == 8.5
    assert not solar_plant.is_dispatchable


def test_topology_snapshot_connectivity_validation():
    bus_a = make_bus("bus-birembo-110", "sub-birembo")
    bus_b = make_bus("bus-jabana-110", "sub-jabana")

    valid_line = TransmissionLineAsset(
        asset_id="line-birembo-jabana-1",
        name="110kV Birembo-Jabana Line",
        network_id="rwanda-national-grid",
        from_substation_id="sub-birembo",
        to_substation_id="sub-jabana",
        from_bus_id=bus_a.asset_id,
        to_bus_id=bus_b.asset_id,
        voltage_kv=110.0,
        length_km=14.2,
        thermal_rating_mva=85.0,
        created_at=NOW,
        effective_from=NOW,
    )

    snapshot = TopologySnapshot(
        network_id="rwanda-national-grid",
        topology_version="v1.0.0",
        effective_from=NOW,
        buses=(bus_a, bus_b),
        lines=(valid_line,),
        transformers=(),
    )

    assert len(snapshot.buses) == 2
    assert len(snapshot.lines) == 1


def test_topology_snapshot_rejects_dangling_line_terminal():
    bus_a = make_bus("bus-birembo-110", "sub-birembo")

    dangling_line = TransmissionLineAsset(
        asset_id="line-broken",
        name="Broken Line",
        network_id="rwanda-national-grid",
        from_substation_id="sub-birembo",
        to_substation_id="sub-unknown",
        from_bus_id=bus_a.asset_id,
        to_bus_id="bus-non-existent",  # Dangling connection
        voltage_kv=110.0,
        length_km=5.0,
        thermal_rating_mva=50.0,
        created_at=NOW,
        effective_from=NOW,
    )

    with pytest.raises(ValueError, match="references unknown to_bus_id"):
        TopologySnapshot(
            network_id="rwanda-national-grid",
            topology_version="v1.0.0",
            effective_from=NOW,
            buses=(bus_a,),
            lines=(dangling_line,),
            transformers=(),
        )


def test_topology_snapshot_rejects_self_connecting_branch():
    bus_a = make_bus("bus-a", "sub-a")

    self_loop = TransmissionLineAsset(
        asset_id="line-self",
        name="Self loop",
        network_id="rwanda-national-grid",
        from_substation_id="sub-a",
        to_substation_id="sub-a",
        from_bus_id=bus_a.asset_id,
        to_bus_id=bus_a.asset_id,
        voltage_kv=110.0,
        length_km=1.0,
        thermal_rating_mva=10.0,
        created_at=NOW,
        effective_from=NOW,
    )

    with pytest.raises(ValueError, match="connects a bus to itself"):
        TopologySnapshot(
            network_id="rwanda-national-grid",
            topology_version="v1.0.0",
            effective_from=NOW,
            buses=(bus_a,),
            lines=(self_loop,),
            transformers=(),
        )


def test_network_graph_connectivity_and_islands():
    # Island 1: A <-> B
    bus_a = make_bus("bus-a", "sub-a")
    bus_b = make_bus("bus-b", "sub-b")
    line_ab = TransmissionLineAsset(
        asset_id="line-ab",
        name="Line A-B",
        network_id="rwanda-national-grid",
        from_substation_id="sub-a",
        to_substation_id="sub-b",
        from_bus_id=bus_a.asset_id,
        to_bus_id=bus_b.asset_id,
        voltage_kv=110.0,
        length_km=10.0,
        thermal_rating_mva=50.0,
        created_at=NOW,
        effective_from=NOW,
    )

    # Island 2: C <-> D
    bus_c = make_bus("bus-c", "sub-c")
    bus_d = make_bus("bus-d", "sub-d")
    line_cd = TransmissionLineAsset(
        asset_id="line-cd",
        name="Line C-D",
        network_id="rwanda-national-grid",
        from_substation_id="sub-c",
        to_substation_id="sub-d",
        from_bus_id=bus_c.asset_id,
        to_bus_id=bus_d.asset_id,
        voltage_kv=110.0,
        length_km=12.0,
        thermal_rating_mva=50.0,
        created_at=NOW,
        effective_from=NOW,
    )

    snapshot = TopologySnapshot(
        network_id="rwanda-national-grid",
        topology_version="v1.0.0",
        effective_from=NOW,
        buses=(bus_a, bus_b, bus_c, bus_d),
        lines=(line_ab, line_cd),
        transformers=(),
    )

    graph = NetworkGraph(snapshot)
    assert not graph.is_fully_connected()
    components = graph.connected_components()
    assert len(components) == 2
    assert ("bus-a", "bus-b") in components
    assert ("bus-c", "bus-d") in components
    assert graph.neighbors("bus-a") == frozenset({"bus-b"})


def test_transformer_voltage_consistency_validation():
    bus_hv = make_bus("bus-birembo-110", "sub-birembo", voltage=110.0)
    bus_mv = make_bus("bus-birembo-30", "sub-birembo", voltage=30.0)

    # Valid step-down 110kV/30kV transformer
    valid_tx = TransformerAsset(
        asset_id="trafo-birembo-t1",
        name="Birembo T1 110/30kV 25MVA",
        network_id="rwanda-national-grid",
        substation_id="sub-birembo",
        from_bus_id=bus_hv.asset_id,
        to_bus_id=bus_mv.asset_id,
        rated_mva=25.0,
        primary_voltage_kv=110.0,
        secondary_voltage_kv=30.0,
        created_at=NOW,
        effective_from=NOW,
    )

    snapshot = TopologySnapshot(
        network_id="rwanda-national-grid",
        topology_version="v1.0.0",
        effective_from=NOW,
        buses=(bus_hv, bus_mv),
        lines=(),
        transformers=(valid_tx,),
    )
    assert len(snapshot.transformers) == 1

    # Incompatible transformer voltage rating (e.g. 220kV rated transformer hooked to 110kV bus)
    incompatible_tx = TransformerAsset(
        asset_id="trafo-incompatible",
        name="Incompatible Transformer",
        network_id="rwanda-national-grid",
        substation_id="sub-birembo",
        from_bus_id=bus_hv.asset_id,
        to_bus_id=bus_mv.asset_id,
        rated_mva=50.0,
        primary_voltage_kv=220.0,  # Expected 110kV
        secondary_voltage_kv=30.0,
        created_at=NOW,
        effective_from=NOW,
    )

    with pytest.raises(ValueError, match="mismatch bus voltages"):
        TopologySnapshot(
            network_id="rwanda-national-grid",
            topology_version="v1.0.0",
            effective_from=NOW,
            buses=(bus_hv, bus_mv),
            lines=(),
            transformers=(incompatible_tx,),
        )


def test_network_graph_energized_only_filtering():
    bus_a = make_bus("bus-a", "sub-a")
    bus_b = make_bus("bus-b", "sub-b")

    line_out_of_service = TransmissionLineAsset(
        asset_id="line-maintenance",
        name="Line Under Maintenance",
        network_id="rwanda-national-grid",
        from_substation_id="sub-a",
        to_substation_id="sub-b",
        from_bus_id=bus_a.asset_id,
        to_bus_id=bus_b.asset_id,
        voltage_kv=110.0,
        length_km=10.0,
        thermal_rating_mva=50.0,
        operational_state=OperationalState.OUT_OF_SERVICE,
        created_at=NOW,
        effective_from=NOW,
    )

    snapshot = TopologySnapshot(
        network_id="rwanda-national-grid",
        topology_version="v1.0.0",
        effective_from=NOW,
        buses=(bus_a, bus_b),
        lines=(line_out_of_service,),
        transformers=(),
    )

    # Physical construction graph includes the branch
    physical_graph = NetworkGraph(snapshot, energized_only=False)
    assert physical_graph.is_fully_connected()

    # Energized operational graph respects equipment out of service
    energized_graph = NetworkGraph(snapshot, energized_only=True)
    assert not energized_graph.is_fully_connected()
    assert len(energized_graph.connected_components()) == 2
