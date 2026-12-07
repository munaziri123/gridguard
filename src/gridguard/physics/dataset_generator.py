"""Physics-grounded NTL & low-observability dataset generator for GRIDGUARD AI.

Generates deterministic, Kirchhoff-verified AC power-flow scenarios on the
IEEE 33-bus distribution benchmark (pandapower case33bw) with:
- Real external smart-meter load profile ingestion (CSV) or heterogeneous
  diurnal bus archetypes (residential, commercial, industrial) with
  weekday/weekend and ambient-temperature coupling.
- Three realistic Non-Technical Loss (NTL) attack modes:
  1. ``illegal_tap``: unmetered load tapped onto the bus.
  2. ``fractional_tamper``: tampered meter reports only a fraction of true load.
  3. ``peak_bypass``: meter bypassed during evening peak hours (18:00-22:00).
- Realistic class-1/2 meter measurement noise and partial-observability masking.
"""

from __future__ import annotations

import csv
import json
import math
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import numpy as np
import pandapower as pp
import pandapower.networks as pn
from pydantic import Field, StrictBool, StrictFloat, StrictInt, model_validator
from tqdm.auto import tqdm

from gridguard.contracts import ContractModel
from gridguard.dataset.provenance import (
    ConfidentialityLevel,
    DataOrigin,
    DatasetManifest,
    calculate_sha256,
)


class NTLAttackMode(StrEnum):
    """Realistic electricity theft / metering tampering mechanisms."""

    NONE = "none"
    ILLEGAL_TAP = "illegal_tap"
    FRACTIONAL_TAMPER = "fractional_tamper"
    PEAK_BYPASS = "peak_bypass"


class NTLDatasetConfig(ContractModel):
    """Configuration for deterministic physics-grounded NTL dataset generation."""

    num_scenarios: Annotated[StrictInt, Field(ge=1, le=200_000)] = 1000
    seed: StrictInt = 42
    min_load_scale: Annotated[StrictFloat, Field(gt=0.0, le=2.0)] = 0.55
    max_load_scale: Annotated[StrictFloat, Field(gt=0.0, le=3.0)] = 1.35
    ntl_probability: Annotated[StrictFloat, Field(ge=0.0, le=1.0)] = 0.5
    mask_probability: Annotated[StrictFloat, Field(ge=0.0, le=0.95)] = 0.65
    meter_noise_std: Annotated[StrictFloat, Field(ge=0.0, le=0.1)] = 0.01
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
    hour_of_day: Annotated[StrictFloat, Field(ge=0.0, lt=24.0)]
    is_weekend: StrictBool
    ambient_temp_c: float
    has_ntl: StrictBool
    attack_modes: tuple[NTLAttackMode, ...]
    substation_p_mw: float
    technical_loss_mw: float
    total_billed_true_p_mw: float
    total_ntl_mw: float
    bus_vm_pu: tuple[float, ...]
    true_bus_p_mw: tuple[float, ...]
    metered_p_mw: tuple[float | None, ...]
    ntl_p_mw: tuple[float, ...]
    observed_mask: tuple[bool, ...]


def load_normalized_profiles_csv(csv_path: str | Path) -> np.ndarray:
    """Load real smart-meter load profiles from CSV (rows=timesteps, cols=feeders/meters).

    Each column is normalized by its mean so it can scale IEEE benchmark buses
    while preserving real diurnal, weekend, and stochastic human consumption shapes.
    """
    path = Path(csv_path)
    if not path.is_file():
        raise FileNotFoundError(f"Load profile CSV not found: {csv_path}")

    rows: list[list[float]] = []
    with open(path, encoding="utf-8") as f:
        reader = csv.reader(f)
        header = next(reader, None)
        if header is None:
            raise ValueError("Load profile CSV is empty.")
        for row in reader:
            if not row:
                continue
            vals = [float(x) for x in row]
            rows.append(vals)

    if not rows:
        raise ValueError("Load profile CSV contains no data rows.")

    arr = np.asarray(rows, dtype=np.float64)
    col_means = np.maximum(arr.mean(axis=0), 1e-6)
    return np.clip(arr / col_means, 0.1, 3.0)


def _diurnal_multiplier(hour: float, is_weekend: bool, bus_idx: int) -> float:
    """Realistic consumer-class diurnal curve (residential, commercial, industrial)."""
    sector = bus_idx % 3
    if sector == 0:  # Residential: strong evening peak (18:00-22:00), morning bump
        evening = 0.55 * math.exp(-(((hour - 20.0) / 2.6) ** 2))
        morning = 0.22 * math.exp(-(((hour - 7.5) / 2.0) ** 2))
        base = 0.62 if not is_weekend else 0.70
        return base + evening + morning
    if sector == 1:  # Commercial: daytime plateau (08:00-17:30), lower on weekends
        daytime = (
            0.65 * (1.0 / (1.0 + math.exp(-(hour - 7.5)))) * (1.0 / (1.0 + math.exp(hour - 18.0)))
        )
        weekend_factor = 0.55 if is_weekend else 1.0
        return (0.45 + daytime) * weekend_factor
    # Industrial / agricultural baseload: steady with daytime shift
    shift = 0.25 * math.exp(-(((hour - 13.0) / 4.5) ** 2))
    return (0.82 + shift) * (0.85 if is_weekend else 1.0)


def generate_ieee33_ntl_dataset(
    output_dir: str | Path,
    *,
    config: NTLDatasetConfig | None = None,
    external_profiles_csv: str | Path | None = None,
    show_progress: bool = False,
) -> tuple[Path, Path, DatasetManifest]:
    """Generate a Kirchhoff-verified IEEE 33-bus NTL dataset and provenance manifest.

    If ``external_profiles_csv`` is provided, real normalized load-profile rows are
    sampled; otherwise heterogeneous residential/commercial/industrial diurnal curves
    with temperature coupling are used.
    """
    cfg = config or NTLDatasetConfig()
    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    ext_profiles = (
        load_normalized_profiles_csv(external_profiles_csv)
        if external_profiles_csv is not None
        else None
    )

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

    net = pn.case33bw()
    with open(data_path, mode="w", encoding="utf-8") as f:
        iterator = tqdm(
            range(cfg.num_scenarios),
            disable=not show_progress,
            desc="Solving IEEE-33 AC power flow",
        )
        for idx in iterator:
            hour = float((idx * 0.25) % 24.0)  # 15-minute sequential progression
            day_idx = (idx // 96) % 7
            is_weekend = day_idx >= 5
            ambient_temp_c = round(
                21.0
                + 5.5 * math.sin((hour - 9.0) / 24.0 * 2.0 * math.pi)
                + float(rng.normal(0, 0.8)),
                2,
            )
            temp_factor = 1.0 + max(0.0, ambient_temp_c - 24.0) * 0.015

            if ext_profiles is not None:
                row_idx = idx % ext_profiles.shape[0]
                profile_row = ext_profiles[row_idx]
                col_indices = np.arange(len(base_p)) % ext_profiles.shape[1]
                multipliers = profile_row[col_indices] * temp_factor
            else:
                multipliers = np.array(
                    [
                        _diurnal_multiplier(hour, is_weekend, b_i)
                        * float(rng.normal(1.0, 0.05))
                        * temp_factor
                        for b_i in range(len(base_p))
                    ],
                    dtype=np.float64,
                )

            scale_clip = np.clip(multipliers, cfg.min_load_scale, cfg.max_load_scale)
            physical_p = base_p * scale_clip
            physical_q = base_q * scale_clip

            has_ntl = bool(rng.random() < cfg.ntl_probability)
            billed_true_p = physical_p.copy()
            ntl_p = np.zeros_like(physical_p)
            attack_modes: list[NTLAttackMode] = []

            if has_ntl:
                n_thieves = min(
                    int(rng.integers(cfg.min_ntl_buses, cfg.max_ntl_buses + 1)),
                    len(base_p),
                )
                thief_indices = rng.choice(len(base_p), size=n_thieves, replace=False)
                for t_i in thief_indices:
                    mode = rng.choice(
                        [
                            NTLAttackMode.ILLEGAL_TAP,
                            NTLAttackMode.FRACTIONAL_TAMPER,
                            NTLAttackMode.PEAK_BYPASS,
                        ]
                    )
                    if mode == NTLAttackMode.ILLEGAL_TAP:
                        tap_mw = float(physical_p[t_i] * rng.uniform(0.25, 1.1))
                        physical_p[t_i] += tap_mw
                        physical_q[t_i] += tap_mw * 0.25
                        ntl_p[t_i] = tap_mw
                        attack_modes.append(NTLAttackMode.ILLEGAL_TAP)
                    elif mode == NTLAttackMode.FRACTIONAL_TAMPER:
                        tamper_alpha = float(rng.uniform(0.25, 0.7))
                        reported = physical_p[t_i] * tamper_alpha
                        ntl_p[t_i] = physical_p[t_i] - reported
                        billed_true_p[t_i] = reported
                        attack_modes.append(NTLAttackMode.FRACTIONAL_TAMPER)
                    else:  # PEAK_BYPASS: active during evening peak (18:00-22:00)
                        if 18.0 <= hour <= 22.0:
                            bypass_mw = float(physical_p[t_i] * rng.uniform(0.4, 0.9))
                            physical_p[t_i] += bypass_mw
                            physical_q[t_i] += bypass_mw * 0.25
                            ntl_p[t_i] = bypass_mw
                            attack_modes.append(NTLAttackMode.PEAK_BYPASS)

                if float(ntl_p.sum()) == 0.0:
                    has_ntl = False
                    attack_modes = [NTLAttackMode.NONE]
            else:
                attack_modes = [NTLAttackMode.NONE]

            net.load["p_mw"] = physical_p
            net.load["q_mvar"] = physical_q

            try:
                pp.runpp(net, algorithm="nr", init="flat")
            except pp.LoadflowNotConverged:
                continue

            if not net.converged:
                continue

            substation_p = float(net.res_ext_grid["p_mw"].sum())
            tech_loss_p = float(net.res_line["pl_mw"].sum())
            total_billed_true = float(billed_true_p.sum())
            total_ntl = float(ntl_p.sum())

            # Enforce Kirchhoff active-power conservation before accepting sample
            balance_err = abs(substation_p - (total_billed_true + total_ntl + tech_loss_p))
            if balance_err >= 1e-3:
                continue

            observed_mask = rng.random(len(base_p)) >= cfg.mask_probability
            noise = rng.normal(1.0, cfg.meter_noise_std, size=len(base_p)).clip(0.95, 1.05)
            metered_p: list[float | None] = [
                round(float(val * n_fac), 6) if obs else None
                for val, n_fac, obs in zip(billed_true_p, noise, observed_mask, strict=True)
            ]

            sample = NTLScenarioSample(
                scenario_id=idx,
                hour_of_day=round(hour, 4),
                is_weekend=is_weekend,
                ambient_temp_c=ambient_temp_c,
                has_ntl=has_ntl,
                attack_modes=tuple(attack_modes),
                substation_p_mw=round(substation_p, 6),
                technical_loss_mw=round(tech_loss_p, 6),
                total_billed_true_p_mw=round(total_billed_true, 6),
                total_ntl_mw=round(total_ntl, 6),
                bus_vm_pu=tuple(round(float(v), 6) for v in net.res_bus["vm_pu"].to_numpy()),
                true_bus_p_mw=tuple(round(float(v), 6) for v in physical_p),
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
            f"({ntl_count} with NTL injection across tap/tamper/peak-bypass modes), "
            f"mask_probability={cfg.mask_probability}, "
            f"external_profiles={ext_profiles is not None}."
        ),
        source_organization="IEEE 33-Bus Public Benchmark (pandapower case33bw)",
    )
    manifest_path = out_path / "manifest.json"
    manifest_path.write_text(manifest.model_dump_json(indent=2), encoding="utf-8")

    return data_path, topo_path, manifest
