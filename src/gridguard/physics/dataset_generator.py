"""Physics-grounded NTL & low-observability dataset generator for GRIDGUARD AI.

Generates deterministic, Kirchhoff-verified AC power-flow scenarios on the
IEEE 33-bus distribution benchmark (pandapower case33bw) with controlled
Non-Technical Loss (NTL / theft) injections and partial-observability masking.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import numpy as np
import pandapower as pp
import pandapower.networks as pn
from pydantic import Field, StrictBool, StrictFloat, StrictInt, model_validator

from gridguard.contracts import ContractModel
from gridguard.dataset.provenance import (
    ConfidentialityLevel,
    DataOrigin,
    DatasetManifest,
    calculate_sha256,
)


class NTLDatasetConfig(ContractModel):
    """Configuration for deterministic physics-grounded NTL dataset generation."""

    num_scenarios: Annotated[StrictInt, Field(ge=1, le=200_000)] = 1000
    seed: StrictInt = 42
    min_load_scale: Annotated[StrictFloat, Field(gt=0.0, le=2.0)] = 0.55
    max_load_scale: Annotated[StrictFloat, Field(gt=0.0, le=3.0)] = 1.35
    ntl_probability: Annotated[StrictFloat, Field(ge=0.0, le=1.0)] = 0.5
    mask_probability: Annotated[StrictFloat, Field(ge=0.0, le=0.95)] = 0.65
    min_ntl_buses: Annotated[StrictInt, Field(ge=1, le=10)] = 1
    max_ntl_buses: Annotated[StrictInt, Field(ge=1, le=10)] = 3

    @model_validator(mode="after")
    def validate_ranges(self) -> NTLDatasetConfig:
        if self.max_load_scale <= self.min_load_scale:
            raise ValueError("max_load_scale must be greater than min_load_scale.")
        if self.max_ntl_buses < self.min_ntl_buses:
            raise ValueError("max_ntl_buses must be >= min_ntl_buses.")
        return self


class NTLScenarioSample(ContractModel):
    """Single Kirchhoff-verified AC power-flow snapshot with optional NTL."""

    scenario_id: Annotated[StrictInt, Field(ge=0)]
    has_ntl: StrictBool
    substation_p_mw: float
    technical_loss_mw: float
    total_legit_p_mw: float
    total_ntl_mw: float
    bus_vm_pu: tuple[float, ...]
    metered_p_mw: tuple[float | None, ...]
    ntl_p_mw: tuple[float, ...]
    observed_mask: tuple[bool, ...]


def generate_ieee33_ntl_dataset(
    output_dir: str | Path,
    *,
    config: NTLDatasetConfig | None = None,
) -> tuple[Path, Path, DatasetManifest]:
    """Generate a Kirchhoff-verified IEEE 33-bus NTL dataset and provenance manifest.

    Returns ``(data_jsonl_path, topology_json_path, DatasetManifest)``.
    Every written scenario is verified for AC convergence and active-power
    conservation (``|P_sub - (P_legit + P_ntl + P_loss)| < 1e-3 MW``).
    """
    cfg = config or NTLDatasetConfig()
    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    rng = np.random.default_rng(cfg.seed)
    base_net = pn.case33bw()
    n_buses = len(base_net.bus)
    base_p = base_net.load["p_mw"].to_numpy().copy()
    base_q = base_net.load["q_mvar"].to_numpy().copy()

    edges = base_net.line[
        ["from_bus", "to_bus", "r_ohm_per_km", "x_ohm_per_km", "length_km"]
    ].to_dict(orient="records")
    topo_path = out_path / "ieee33_topology.json"
    topo_path.write_text(
        json.dumps({"n_buses": n_buses, "edges": edges}, indent=2),
        encoding="utf-8",
    )

    data_path = out_path / f"ieee33_ntl_{cfg.num_scenarios}_seed{cfg.seed}.jsonl"
    written = 0
    ntl_count = 0
    t_start = datetime.now(UTC)

    with open(data_path, mode="w", encoding="utf-8") as f:
        for idx in range(cfg.num_scenarios):
            net = pn.case33bw()
            global_scale = float(rng.uniform(cfg.min_load_scale, cfg.max_load_scale))
            bus_noise = rng.normal(1.0, 0.12, size=len(base_p)).clip(0.3, 2.0)
            legit_p = base_p * global_scale * bus_noise
            legit_q = base_q * global_scale * bus_noise

            has_ntl = bool(rng.random() < cfg.ntl_probability)
            ntl_p = np.zeros_like(legit_p)
            if has_ntl:
                n_thieves = int(rng.integers(cfg.min_ntl_buses, cfg.max_ntl_buses + 1))
                n_thieves = min(n_thieves, len(base_p))
                thief_idx = rng.choice(len(base_p), size=n_thieves, replace=False)
                ntl_p[thief_idx] = legit_p[thief_idx] * rng.uniform(0.3, 1.5, size=n_thieves)

            net.load["p_mw"] = legit_p + ntl_p
            net.load["q_mvar"] = legit_q + ntl_p * 0.25

            try:
                pp.runpp(net, algorithm="nr")
            except pp.LoadflowNotConverged:
                continue

            if not net.converged:
                continue

            substation_p = float(net.res_ext_grid["p_mw"].sum())
            tech_loss_p = float(net.res_line["pl_mw"].sum())
            total_legit = float(legit_p.sum())
            total_ntl = float(ntl_p.sum())

            # Enforce Kirchhoff active-power conservation before accepting sample
            balance_err = abs(substation_p - (total_legit + total_ntl + tech_loss_p))
            if balance_err >= 1e-3:
                continue

            observed_mask = rng.random(len(base_p)) >= cfg.mask_probability
            metered_p: list[float | None] = [
                round(float(val), 6) if obs else None
                for val, obs in zip(legit_p, observed_mask, strict=True)
            ]

            sample = NTLScenarioSample(
                scenario_id=idx,
                has_ntl=has_ntl,
                substation_p_mw=round(substation_p, 6),
                technical_loss_mw=round(tech_loss_p, 6),
                total_legit_p_mw=round(total_legit, 6),
                total_ntl_mw=round(total_ntl, 6),
                bus_vm_pu=tuple(round(float(v), 6) for v in net.res_bus["vm_pu"].to_numpy()),
                metered_p_mw=tuple(metered_p),
                ntl_p_mw=tuple(round(float(v), 6) for v in ntl_p),
                observed_mask=tuple(bool(x) for x in observed_mask),
            )
            f.write(sample.model_dump_json() + "\n")
            written += 1
            if has_ntl:
                ntl_count += 1

    t_end = datetime.now(UTC)
    digest = calculate_sha256(data_path)
    manifest = DatasetManifest(
        dataset_id=f"ieee33-ntl-{cfg.num_scenarios}-seed{cfg.seed}",
        name=f"IEEE 33-Bus Physics-Verified NTL Dataset ({written} scenarios)",
        origin=DataOrigin.PUBLIC_BENCHMARK,
        confidentiality=ConfidentialityLevel.PUBLIC,
        is_real_utility=False,
        sha256_hash=digest,
        record_count=written,
        created_at=t_end,
        time_range_start=t_start,
        time_range_end=t_end,
        description=(
            f"Kirchhoff-verified IEEE 33-bus AC power-flow dataset: {written} scenarios "
            f"({ntl_count} with NTL injection), mask_probability={cfg.mask_probability}."
        ),
        source_organization="IEEE 33-Bus Public Benchmark (pandapower case33bw)",
    )
    manifest_path = out_path / "manifest.json"
    manifest_path.write_text(manifest.model_dump_json(indent=2), encoding="utf-8")

    return data_path, topo_path, manifest
