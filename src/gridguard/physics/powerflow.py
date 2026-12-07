"""Real AC power-flow solver and NTL residual engine powered by pandapower.

Replaces hardcoded flow approximations with Kirchhoff-law AC power flow:
- Computes real I^2R technical losses, bus voltage profiles, and branch thermal loadings.
- Computes feeder-level Non-Technical Loss (NTL / theft) residuals by separating
  physical I^2R losses from unexplained energy deficits.
- Solves N-1 AC contingencies on TopologySnapshot networks.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

import pandapower as pp
import pandapower.networks as pn
from pydantic import StrictBool

from gridguard.assets import GeneratorAsset, OperationalState, RenewableGeneratorAsset
from gridguard.contracts import ContractModel
from gridguard.dataset.provenance import DataOrigin
from gridguard.topology import TopologySnapshot


class BranchFlowResult(ContractModel):
    """Solved AC power-flow telemetry for a single line or transformer branch."""

    line_id: str
    name: str
    loading_pct: float
    p_from_mw: float
    q_from_mvar: float
    loss_mw: float
    in_service: StrictBool


class PowerFlowResult(ContractModel):
    """Immutable AC power-flow solution summary."""

    converged: StrictBool
    origin: DataOrigin
    total_load_mw: float
    total_generation_mw: float
    total_technical_loss_mw: float
    min_bus_voltage_pu: float
    max_bus_voltage_pu: float
    max_line_loading_pct: float
    bus_voltages_pu: dict[str, float]
    branches: tuple[BranchFlowResult, ...]


class FeederLossResidual(ContractModel):
    """Physics-grounded separation of I^2R technical losses vs. unexplained NTL."""

    feeder_id: str
    origin: DataOrigin
    substation_injected_mw: float
    metered_customer_mw: float
    technical_loss_i2r_mw: float
    unexplained_ntl_mw: float
    ntl_ratio_pct: float
    suspected_theft_or_unmetered: StrictBool


def _extract_powerflow_result(
    net: pp.pandapowerNet,
    *,
    origin: DataOrigin,
    line_ids: Sequence[str] | None = None,
    line_names: Sequence[str] | None = None,
    bus_ids: Sequence[str] | None = None,
) -> PowerFlowResult:
    """Extract a validated PowerFlowResult from a solved pandapower network."""
    if not net.converged:
        return PowerFlowResult(
            converged=False,
            origin=origin,
            total_load_mw=0.0,
            total_generation_mw=0.0,
            total_technical_loss_mw=0.0,
            min_bus_voltage_pu=0.0,
            max_bus_voltage_pu=0.0,
            max_line_loading_pct=0.0,
            bus_voltages_pu={},
            branches=(),
        )

    total_load_mw = float(net.res_load["p_mw"].sum()) if len(net.res_load) else 0.0
    total_ext_mw = float(net.res_ext_grid["p_mw"].sum()) if len(net.res_ext_grid) else 0.0
    total_gen_mw = float(net.res_gen["p_mw"].sum()) if len(net.res_gen) else 0.0
    total_sgen_mw = float(net.res_sgen["p_mw"].sum()) if len(net.res_sgen) else 0.0
    total_generation_mw = total_ext_mw + total_gen_mw + total_sgen_mw

    line_loss = float(net.res_line["pl_mw"].sum()) if len(net.res_line) else 0.0
    trafo_loss = float(net.res_trafo["pl_mw"].sum()) if len(net.res_trafo) else 0.0
    total_loss_mw = max(0.0, line_loss + trafo_loss)

    vm_series = net.res_bus["vm_pu"]
    min_v = float(vm_series.min()) if len(vm_series) else 0.0
    max_v = float(vm_series.max()) if len(vm_series) else 0.0

    bus_voltages: dict[str, float] = {}
    for idx, val in vm_series.items():
        b_key = bus_ids[idx] if bus_ids is not None and idx < len(bus_ids) else f"bus-{idx}"
        bus_voltages[b_key] = round(float(val), 5)

    branches: list[BranchFlowResult] = []
    max_loading = 0.0
    for idx in net.line.index:
        in_svc = bool(net.line.at[idx, "in_service"])
        loading = float(net.res_line.at[idx, "loading_percent"]) if in_svc else 0.0
        if not math.isfinite(loading):
            loading = 0.0
        max_loading = max(max_loading, loading)
        lid = line_ids[idx] if line_ids is not None and idx < len(line_ids) else f"line-{idx}"
        lname = (
            line_names[idx]
            if line_names is not None and idx < len(line_names)
            else str(net.line.at[idx, "name"] or lid)
        )
        p_from = float(net.res_line.at[idx, "p_from_mw"]) if in_svc else 0.0
        q_from = float(net.res_line.at[idx, "q_from_mvar"]) if in_svc else 0.0
        loss = float(net.res_line.at[idx, "pl_mw"]) if in_svc else 0.0
        branches.append(
            BranchFlowResult(
                line_id=lid,
                name=lname,
                loading_pct=round(loading, 2),
                p_from_mw=round(p_from if math.isfinite(p_from) else 0.0, 4),
                q_from_mvar=round(q_from if math.isfinite(q_from) else 0.0, 4),
                loss_mw=round(loss if math.isfinite(loss) else 0.0, 5),
                in_service=in_svc,
            )
        )

    return PowerFlowResult(
        converged=True,
        origin=origin,
        total_load_mw=round(total_load_mw, 4),
        total_generation_mw=round(total_generation_mw, 4),
        total_technical_loss_mw=round(total_loss_mw, 5),
        min_bus_voltage_pu=round(min_v, 5),
        max_bus_voltage_pu=round(max_v, 5),
        max_line_loading_pct=round(max_loading, 2),
        bus_voltages_pu=bus_voltages,
        branches=tuple(branches),
    )


def solve_ieee33_powerflow(
    *,
    load_scale: float = 1.0,
    extra_bus_loads_mw: dict[int, float] | None = None,
) -> PowerFlowResult:
    """Solve AC power flow on the IEEE 33-bus radial distribution benchmark."""
    if load_scale <= 0:
        raise ValueError("load_scale must be positive.")

    net = pn.case33bw()
    net.load["p_mw"] = net.load["p_mw"] * load_scale
    net.load["q_mvar"] = net.load["q_mvar"] * load_scale

    if extra_bus_loads_mw:
        for bus_idx, extra_mw in extra_bus_loads_mw.items():
            if bus_idx not in net.bus.index:
                raise ValueError(f"Unknown IEEE 33-bus index: {bus_idx}")
            pp.create_load(
                net,
                bus=bus_idx,
                p_mw=float(extra_mw),
                q_mvar=float(extra_mw) * 0.3,
                name=f"unmetered-load-bus-{bus_idx}",
            )

    try:
        pp.runpp(net, algorithm="nr", calculate_voltage_angles=True)
    except pp.LoadflowNotConverged:
        return _extract_powerflow_result(net, origin=DataOrigin.PUBLIC_BENCHMARK)

    return _extract_powerflow_result(net, origin=DataOrigin.PUBLIC_BENCHMARK)


def compute_feeder_loss_residual(
    *,
    substation_injected_mw: float,
    metered_customer_mw: float,
    technical_loss_i2r_mw: float,
    feeder_id: str = "ieee33-feeder",
    origin: DataOrigin = DataOrigin.PUBLIC_BENCHMARK,
    alert_threshold_pct: float = 2.0,
) -> FeederLossResidual:
    """Compute unexplained Non-Technical Loss (NTL) after subtracting I^2R losses."""
    if substation_injected_mw <= 0:
        raise ValueError("substation_injected_mw must be positive.")

    unexplained = substation_injected_mw - metered_customer_mw - technical_loss_i2r_mw
    ntl_ratio = (unexplained / substation_injected_mw) * 100.0

    return FeederLossResidual(
        feeder_id=feeder_id,
        origin=origin,
        substation_injected_mw=round(substation_injected_mw, 5),
        metered_customer_mw=round(metered_customer_mw, 5),
        technical_loss_i2r_mw=round(technical_loss_i2r_mw, 5),
        unexplained_ntl_mw=round(unexplained, 5),
        ntl_ratio_pct=round(ntl_ratio, 2),
        suspected_theft_or_unmetered=ntl_ratio > alert_threshold_pct,
    )


def solve_topology_contingency(
    snapshot: TopologySnapshot,
    generators: Sequence[GeneratorAsset | RenewableGeneratorAsset],
    *,
    tripped_asset_id: str,
    total_demand_mw: float = 214.5,
) -> tuple[PowerFlowResult, list[dict[str, object]]]:
    """Build a pandapower AC model from TopologySnapshot and solve an N-1 outage."""
    net = pp.create_empty_network(sn_mva=100.0, f_hz=50.0)

    bus_idx_map: dict[str, int] = {}
    bus_ids: list[str] = []
    for b in snapshot.buses:
        idx = pp.create_bus(net, vn_kv=b.nominal_voltage_kv, name=b.asset_id)
        bus_idx_map[b.asset_id] = idx
        bus_ids.append(b.asset_id)

    # Attach slack grid at primary 110kV hub (bus-birembo-110 or first 110kV bus)
    slack_bus_id = next(
        (b.asset_id for b in snapshot.buses if b.asset_id == "bus-birembo-110"),
        snapshot.buses[0].asset_id,
    )
    pp.create_ext_grid(net, bus=bus_idx_map[slack_bus_id], vm_pu=1.0, name="slack-grid")

    # Add generators (except if tripped)
    for gen in generators:
        if gen.asset_id == tripped_asset_id or gen.bus_id not in bus_idx_map:
            continue
        if gen.operational_state != OperationalState.IN_SERVICE:
            continue
        p_mw = (
            gen.rated_mw * 0.7
            if isinstance(gen, GeneratorAsset)
            else gen.installed_capacity_mw * 0.85
        )
        pp.create_sgen(net, bus=bus_idx_map[gen.bus_id], p_mw=p_mw, q_mvar=0.0, name=gen.asset_id)

    # Distribute demand across 30kV load buses (or non-slack buses if no 30kV buses)
    load_buses = [b for b in snapshot.buses if b.nominal_voltage_kv <= 35.0]
    if not load_buses:
        load_buses = [b for b in snapshot.buses if b.asset_id != slack_bus_id]
    if load_buses:
        per_bus_mw = total_demand_mw / len(load_buses)
        for lb in load_buses:
            pp.create_load(
                net,
                bus=bus_idx_map[lb.asset_id],
                p_mw=per_bus_mw,
                q_mvar=per_bus_mw * 0.2,
                name=f"load-{lb.asset_id}",
            )

    # Add transformers
    for tx in snapshot.transformers:
        in_svc = (
            tx.asset_id != tripped_asset_id and tx.operational_state == OperationalState.IN_SERVICE
        )
        hv_bus = (
            tx.from_bus_id if tx.primary_voltage_kv >= tx.secondary_voltage_kv else tx.to_bus_id
        )
        lv_bus = tx.to_bus_id if hv_bus == tx.from_bus_id else tx.from_bus_id
        pp.create_transformer_from_parameters(
            net,
            hv_bus=bus_idx_map[hv_bus],
            lv_bus=bus_idx_map[lv_bus],
            sn_mva=tx.rated_mva,
            vn_hv_kv=max(tx.primary_voltage_kv, tx.secondary_voltage_kv),
            vn_lv_kv=min(tx.primary_voltage_kv, tx.secondary_voltage_kv),
            vk_percent=10.0,
            vkr_percent=0.5,
            pfe_kw=25.0,
            i0_percent=0.1,
            in_service=in_svc,
            name=tx.asset_id,
        )

    # Add transmission lines
    line_ids: list[str] = []
    line_names: list[str] = []
    line_ratings_mva: dict[str, float] = {}
    for ln in snapshot.lines:
        in_svc = (
            ln.asset_id != tripped_asset_id and ln.operational_state == OperationalState.IN_SERVICE
        )
        max_i_ka = ln.thermal_rating_mva / (math.sqrt(3) * ln.voltage_kv)
        pp.create_line_from_parameters(
            net,
            from_bus=bus_idx_map[ln.from_bus_id],
            to_bus=bus_idx_map[ln.to_bus_id],
            length_km=ln.length_km,
            r_ohm_per_km=0.12,
            x_ohm_per_km=0.39,
            c_nf_per_km=10.0,
            max_i_ka=max_i_ka,
            in_service=in_svc,
            name=ln.asset_id,
        )
        line_ids.append(ln.asset_id)
        line_names.append(ln.name)
        line_ratings_mva[ln.asset_id] = ln.thermal_rating_mva

    try:
        pp.runpp(net, algorithm="nr", calculate_voltage_angles=True)
    except pp.LoadflowNotConverged:
        return _extract_powerflow_result(
            net,
            origin=DataOrigin.CALIBRATED_SIMULATION,
            line_ids=line_ids,
            line_names=line_names,
            bus_ids=bus_ids,
        ), []

    pf_result = _extract_powerflow_result(
        net,
        origin=DataOrigin.CALIBRATED_SIMULATION,
        line_ids=line_ids,
        line_names=line_names,
        bus_ids=bus_ids,
    )

    highlighted: list[dict[str, object]] = []
    for br in sorted(pf_result.branches, key=lambda b: b.loading_pct, reverse=True):
        if not br.in_service:
            continue
        rating = line_ratings_mva.get(br.line_id, 100.0)
        headroom = round(max(0.0, rating * (1.0 - br.loading_pct / 100.0)), 1)
        status = (
            "CRITICAL_OVERLOAD"
            if br.loading_pct >= 95.0
            else ("WARNING_HIGH_LOAD" if br.loading_pct >= 75.0 else "NORMAL_STABLE")
        )
        if br.loading_pct >= 50.0 or len(highlighted) < 2:
            highlighted.append(
                {
                    "line_id": br.line_id,
                    "name": br.name,
                    "loading_pct": br.loading_pct,
                    "status": status,
                    "thermal_headroom_mva": headroom,
                }
            )

    return pf_result, highlighted
