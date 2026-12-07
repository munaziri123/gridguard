"""Lightweight embedded HTTP and JSON REST server for GRIDGUARD AI Operator Console.

Stage 4: Operator Interface and Grid Visualization.
Provides zero-dependency REST endpoints delivering:
- National grid live KPIs (MW, Hz, kV)
- Real substation GIS coordinates & topology branches
- Recent telemetry time-series streams
- Correlated event alarms & disturbance groups
- Cryptographic audit trail from SQLite
Serves the Stage 4 modern JavaScript Single-Page Application (SPA).
"""

from __future__ import annotations

import json
import mimetypes
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from pydantic import ValidationError

from gridguard.assets import (
    AssetKind,
    AssetRegistry,
    BusAsset,
    FeederAsset,
    GeneratorAsset,
    RenewableGeneratorAsset,
    RenewableType,
    SubstationAsset,
    SwitchingDeviceAsset,
    TransformerAsset,
    TransmissionLineAsset,
    VoltageLevel,
)
from gridguard.audit_storage import SQLiteAuditLedger
from gridguard.contracts import EventLifecycle, EventRecord, EventSeverity
from gridguard.dataset.provenance import DataOrigin
from gridguard.dataset.sample_data import generate_rwanda_diurnal_dataset
from gridguard.dataset.scada_loader import SCADALoader
from gridguard.ingestion import TelemetryIngestionBoundary
from gridguard.physics import (
    PrepaidPurchaseEvent,
    TransformerEnergyReading,
    TransformerThermalParams,
    assess_transformer_prepaid_ntl,
    detect_topology_mismatches,
    simulate_transformer_thermal_aging,
    solve_topology_contingency,
)
from gridguard.pipeline import ProcessingPipeline
from gridguard.quality import MeasurementQualityPolicy, QualityPolicyConfig
from gridguard.topology import NetworkGraph, TopologySnapshot

STATIC_DIR = Path(__file__).parent.parent.parent / "ui"


def initialize_rwanda_grid_environment(db_path: Path) -> dict:
    """Instantiate and populate the physical Rwanda grid assets and topology."""
    registry = AssetRegistry()
    now = datetime.now(UTC)

    # 1. Substations with real GIS coordinates
    substations = [
        SubstationAsset(
            asset_id="sub-birembo",
            name="Birembo Central Interconnection Substation",
            network_id="rwanda-national-grid",
            nominal_voltage_kv=110.0,
            latitude=-1.916,
            longitude=30.083,
            created_at=now,
            effective_from=now,
        ),
        SubstationAsset(
            asset_id="sub-jabana",
            name="Jabana North Generation Substation",
            network_id="rwanda-national-grid",
            nominal_voltage_kv=110.0,
            latitude=-1.908,
            longitude=30.061,
            created_at=now,
            effective_from=now,
        ),
        SubstationAsset(
            asset_id="sub-mont-kigali",
            name="Mont Kigali Transmission Hub",
            network_id="rwanda-national-grid",
            nominal_voltage_kv=110.0,
            latitude=-1.953,
            longitude=30.033,
            created_at=now,
            effective_from=now,
        ),
        SubstationAsset(
            asset_id="sub-karongi",
            name="Karongi (Kibuye) Methane Evacuation Substation",
            network_id="rwanda-national-grid",
            nominal_voltage_kv=110.0,
            latitude=-2.058,
            longitude=29.345,
            created_at=now,
            effective_from=now,
        ),
        SubstationAsset(
            asset_id="sub-rulindo",
            name="Rulindo Northern Hub Substation",
            network_id="rwanda-national-grid",
            nominal_voltage_kv=110.0,
            latitude=-1.775,
            longitude=30.062,
            created_at=now,
            effective_from=now,
        ),
        SubstationAsset(
            asset_id="sub-rwamagana",
            name="Rwamagana Eastern Solar Hub Substation",
            network_id="rwanda-national-grid",
            nominal_voltage_kv=110.0,
            latitude=-1.948,
            longitude=30.434,
            created_at=now,
            effective_from=now,
        ),
    ]
    for s in substations:
        registry.register(s)

    # 2. Busbars
    buses = [
        BusAsset(
            asset_id="bus-birembo-110",
            name="Birembo 110kV Busbar",
            network_id="rwanda-national-grid",
            substation_id="sub-birembo",
            nominal_voltage_kv=110.0,
            voltage_level=VoltageLevel.HV_110KV,
            created_at=now,
            effective_from=now,
        ),
        BusAsset(
            asset_id="bus-birembo-30",
            name="Birembo 30kV Busbar",
            network_id="rwanda-national-grid",
            substation_id="sub-birembo",
            nominal_voltage_kv=30.0,
            voltage_level=VoltageLevel.MV_30KV,
            created_at=now,
            effective_from=now,
        ),
        BusAsset(
            asset_id="bus-jabana-110",
            name="Jabana 110kV Busbar",
            network_id="rwanda-national-grid",
            substation_id="sub-jabana",
            nominal_voltage_kv=110.0,
            voltage_level=VoltageLevel.HV_110KV,
            created_at=now,
            effective_from=now,
        ),
        BusAsset(
            asset_id="bus-mont-kigali-110",
            name="Mont Kigali 110kV Busbar",
            network_id="rwanda-national-grid",
            substation_id="sub-mont-kigali",
            nominal_voltage_kv=110.0,
            voltage_level=VoltageLevel.HV_110KV,
            created_at=now,
            effective_from=now,
        ),
        BusAsset(
            asset_id="bus-karongi-110",
            name="Karongi 110kV Busbar",
            network_id="rwanda-national-grid",
            substation_id="sub-karongi",
            nominal_voltage_kv=110.0,
            voltage_level=VoltageLevel.HV_110KV,
            created_at=now,
            effective_from=now,
        ),
        BusAsset(
            asset_id="bus-rulindo-110",
            name="Rulindo 110kV Busbar",
            network_id="rwanda-national-grid",
            substation_id="sub-rulindo",
            nominal_voltage_kv=110.0,
            voltage_level=VoltageLevel.HV_110KV,
            created_at=now,
            effective_from=now,
        ),
        BusAsset(
            asset_id="bus-rwamagana-110",
            name="Rwamagana 110kV Busbar",
            network_id="rwanda-national-grid",
            substation_id="sub-rwamagana",
            nominal_voltage_kv=110.0,
            voltage_level=VoltageLevel.HV_110KV,
            created_at=now,
            effective_from=now,
        ),
        BusAsset(
            asset_id="bus-jabana-30",
            name="Jabana 30kV Distribution Bus",
            network_id="rwanda-national-grid",
            substation_id="sub-jabana",
            nominal_voltage_kv=30.0,
            voltage_level=VoltageLevel.MV_30KV,
            created_at=now,
            effective_from=now,
        ),
        BusAsset(
            asset_id="bus-mont-kigali-30",
            name="Mont Kigali 30kV Distribution Bus",
            network_id="rwanda-national-grid",
            substation_id="sub-mont-kigali",
            nominal_voltage_kv=30.0,
            voltage_level=VoltageLevel.MV_30KV,
            created_at=now,
            effective_from=now,
        ),
        BusAsset(
            asset_id="bus-karongi-30",
            name="Karongi 30kV Regional Bus",
            network_id="rwanda-national-grid",
            substation_id="sub-karongi",
            nominal_voltage_kv=30.0,
            voltage_level=VoltageLevel.MV_30KV,
            created_at=now,
            effective_from=now,
        ),
        BusAsset(
            asset_id="bus-rulindo-30",
            name="Rulindo 30kV Northern Infeed Bus",
            network_id="rwanda-national-grid",
            substation_id="sub-rulindo",
            nominal_voltage_kv=30.0,
            voltage_level=VoltageLevel.MV_30KV,
            created_at=now,
            effective_from=now,
        ),
        BusAsset(
            asset_id="bus-rwamagana-30",
            name="Rwamagana 30kV Solar Collector Bus",
            network_id="rwanda-national-grid",
            substation_id="sub-rwamagana",
            nominal_voltage_kv=30.0,
            voltage_level=VoltageLevel.MV_30KV,
            created_at=now,
            effective_from=now,
        ),
    ]
    for b in buses:
        registry.register(b)

    # 3. Transmission Lines (Kigali Ring & Evacuation Links)
    lines = [
        TransmissionLineAsset(
            asset_id="line-birembo-jabana-1",
            name="110kV Birembo - Jabana Circuit 1",
            network_id="rwanda-national-grid",
            from_substation_id="sub-birembo",
            to_substation_id="sub-jabana",
            from_bus_id="bus-birembo-110",
            to_bus_id="bus-jabana-110",
            voltage_kv=110.0,
            length_km=9.8,
            thermal_rating_mva=85.0,
            created_at=now,
            effective_from=now,
        ),
        TransmissionLineAsset(
            asset_id="line-jabana-mont-kigali-1",
            name="110kV Jabana - Mont Kigali Ring Link",
            network_id="rwanda-national-grid",
            from_substation_id="sub-jabana",
            to_substation_id="sub-mont-kigali",
            from_bus_id="bus-jabana-110",
            to_bus_id="bus-mont-kigali-110",
            voltage_kv=110.0,
            length_km=12.4,
            thermal_rating_mva=85.0,
            created_at=now,
            effective_from=now,
        ),
        TransmissionLineAsset(
            asset_id="line-mont-kigali-birembo-1",
            name="110kV Mont Kigali - Birembo Ring Closure",
            network_id="rwanda-national-grid",
            from_substation_id="sub-mont-kigali",
            to_substation_id="sub-birembo",
            from_bus_id="bus-mont-kigali-110",
            to_bus_id="bus-birembo-110",
            voltage_kv=110.0,
            length_km=11.2,
            thermal_rating_mva=85.0,
            created_at=now,
            effective_from=now,
        ),
        TransmissionLineAsset(
            asset_id="line-karongi-mont-kigali-1",
            name="110kV Karongi - Mont Kigali Intertie",
            network_id="rwanda-national-grid",
            from_substation_id="sub-karongi",
            to_substation_id="sub-mont-kigali",
            from_bus_id="bus-karongi-110",
            to_bus_id="bus-mont-kigali-110",
            voltage_kv=110.0,
            length_km=78.5,
            thermal_rating_mva=110.0,
            created_at=now,
            effective_from=now,
        ),
        TransmissionLineAsset(
            asset_id="line-rulindo-jabana-1",
            name="110kV Rulindo - Jabana Feeder Line",
            network_id="rwanda-national-grid",
            from_substation_id="sub-rulindo",
            to_substation_id="sub-jabana",
            from_bus_id="bus-rulindo-110",
            to_bus_id="bus-jabana-110",
            voltage_kv=110.0,
            length_km=28.3,
            thermal_rating_mva=85.0,
            created_at=now,
            effective_from=now,
        ),
        TransmissionLineAsset(
            asset_id="line-rwamagana-birembo-1",
            name="110kV Rwamagana - Birembo Evacuation Line",
            network_id="rwanda-national-grid",
            from_substation_id="sub-rwamagana",
            to_substation_id="sub-birembo",
            from_bus_id="bus-rwamagana-110",
            to_bus_id="bus-birembo-110",
            voltage_kv=110.0,
            length_km=42.1,
            thermal_rating_mva=85.0,
            created_at=now,
            effective_from=now,
        ),
    ]
    for ln in lines:
        registry.register(ln)

    # 4. Transformers
    transformers = [
        TransformerAsset(
            asset_id="trafo-birembo-t1",
            name="Birembo T1 110/30kV 25MVA",
            network_id="rwanda-national-grid",
            substation_id="sub-birembo",
            from_bus_id="bus-birembo-110",
            to_bus_id="bus-birembo-30",
            rated_mva=25.0,
            primary_voltage_kv=110.0,
            secondary_voltage_kv=30.0,
            created_at=now,
            effective_from=now,
        ),
        TransformerAsset(
            asset_id="trafo-jabana-t1",
            name="Jabana T1 110/30kV 25MVA",
            network_id="rwanda-national-grid",
            substation_id="sub-jabana",
            from_bus_id="bus-jabana-110",
            to_bus_id="bus-jabana-30",
            rated_mva=25.0,
            primary_voltage_kv=110.0,
            secondary_voltage_kv=30.0,
            created_at=now,
            effective_from=now,
        ),
        TransformerAsset(
            asset_id="trafo-mont-kigali-t1",
            name="Mont Kigali T1 110/30kV 40MVA",
            network_id="rwanda-national-grid",
            substation_id="sub-mont-kigali",
            from_bus_id="bus-mont-kigali-110",
            to_bus_id="bus-mont-kigali-30",
            rated_mva=40.0,
            primary_voltage_kv=110.0,
            secondary_voltage_kv=30.0,
            created_at=now,
            effective_from=now,
        ),
        TransformerAsset(
            asset_id="trafo-karongi-t1",
            name="Karongi T1 110/30kV 30MVA",
            network_id="rwanda-national-grid",
            substation_id="sub-karongi",
            from_bus_id="bus-karongi-110",
            to_bus_id="bus-karongi-30",
            rated_mva=30.0,
            primary_voltage_kv=110.0,
            secondary_voltage_kv=30.0,
            created_at=now,
            effective_from=now,
        ),
        TransformerAsset(
            asset_id="trafo-rulindo-t1",
            name="Rulindo T1 110/30kV 25MVA",
            network_id="rwanda-national-grid",
            substation_id="sub-rulindo",
            from_bus_id="bus-rulindo-110",
            to_bus_id="bus-rulindo-30",
            rated_mva=25.0,
            primary_voltage_kv=110.0,
            secondary_voltage_kv=30.0,
            created_at=now,
            effective_from=now,
        ),
        TransformerAsset(
            asset_id="trafo-rwamagana-t1",
            name="Rwamagana T1 110/30kV 20MVA",
            network_id="rwanda-national-grid",
            substation_id="sub-rwamagana",
            from_bus_id="bus-rwamagana-110",
            to_bus_id="bus-rwamagana-30",
            rated_mva=20.0,
            primary_voltage_kv=110.0,
            secondary_voltage_kv=30.0,
            created_at=now,
            effective_from=now,
        ),
    ]
    for tr in transformers:
        registry.register(tr)

    # 5. Circuit Breakers (Switching Devices)
    breakers = [
        SwitchingDeviceAsset(
            asset_id="cb-birembo-jabana-1",
            name="CB Birembo 110kV Line to Jabana",
            network_id="rwanda-national-grid",
            substation_id="sub-birembo",
            bus_id="bus-birembo-110",
            kind=AssetKind.BREAKER,
            is_closed=True,
            rated_current_amps=2000.0,
            breaking_capacity_ka=40.0,
            created_at=now,
            effective_from=now,
        ),
        SwitchingDeviceAsset(
            asset_id="cb-birembo-trafo-1",
            name="CB Birembo Trafo T1 Infeed",
            network_id="rwanda-national-grid",
            substation_id="sub-birembo",
            bus_id="bus-birembo-110",
            kind=AssetKind.BREAKER,
            is_closed=True,
            rated_current_amps=1250.0,
            breaking_capacity_ka=31.5,
            created_at=now,
            effective_from=now,
        ),
        SwitchingDeviceAsset(
            asset_id="cb-karongi-kivuwatt",
            name="CB Karongi KivuWatt Extraction Link",
            network_id="rwanda-national-grid",
            substation_id="sub-karongi",
            bus_id="bus-karongi-110",
            kind=AssetKind.BREAKER,
            is_closed=True,
            rated_current_amps=1600.0,
            breaking_capacity_ka=31.5,
            created_at=now,
            effective_from=now,
        ),
        SwitchingDeviceAsset(
            asset_id="cb-jabana-thermal-gen",
            name="CB Jabana Thermal Unit 1",
            network_id="rwanda-national-grid",
            substation_id="sub-jabana",
            bus_id="bus-jabana-110",
            kind=AssetKind.BREAKER,
            is_closed=True,
            rated_current_amps=1600.0,
            breaking_capacity_ka=31.5,
            created_at=now,
            effective_from=now,
        ),
        SwitchingDeviceAsset(
            asset_id="cb-rwamagana-solar-infeed",
            name="CB Rwamagana Solar PV Infeed",
            network_id="rwanda-national-grid",
            substation_id="sub-rwamagana",
            bus_id="bus-rwamagana-110",
            kind=AssetKind.BREAKER,
            is_closed=True,
            rated_current_amps=800.0,
            breaking_capacity_ka=25.0,
            created_at=now,
            effective_from=now,
        ),
    ]
    for brk in breakers:
        registry.register(brk)

    # 6. Distribution Feeders
    feeders = [
        FeederAsset(
            asset_id="feeder-birembo-kigali-sez",
            name="Feeder 30kV Kigali Special Economic Zone",
            network_id="rwanda-national-grid",
            substation_id="sub-birembo",
            from_bus_id="bus-birembo-30",
            voltage_kv=30.0,
            rated_current_amps=630.0,
            created_at=now,
            effective_from=now,
        ),
        FeederAsset(
            asset_id="feeder-birembo-remera",
            name="Feeder 30kV Remera Urban Distribution",
            network_id="rwanda-national-grid",
            substation_id="sub-birembo",
            from_bus_id="bus-birembo-30",
            voltage_kv=30.0,
            rated_current_amps=400.0,
            created_at=now,
            effective_from=now,
        ),
        FeederAsset(
            asset_id="feeder-jabana-gisozi",
            name="Feeder 30kV Gisozi Commercial District",
            network_id="rwanda-national-grid",
            substation_id="sub-jabana",
            from_bus_id="bus-jabana-30",
            voltage_kv=30.0,
            rated_current_amps=400.0,
            created_at=now,
            effective_from=now,
        ),
        FeederAsset(
            asset_id="feeder-mont-kigali-cbd",
            name="Feeder 30kV Nyarugenge CBD Infeed",
            network_id="rwanda-national-grid",
            substation_id="sub-mont-kigali",
            from_bus_id="bus-mont-kigali-30",
            voltage_kv=30.0,
            rated_current_amps=630.0,
            created_at=now,
            effective_from=now,
        ),
        FeederAsset(
            asset_id="feeder-karongi-town",
            name="Feeder 30kV Karongi Municipality & Hospital",
            network_id="rwanda-national-grid",
            substation_id="sub-karongi",
            from_bus_id="bus-karongi-30",
            voltage_kv=30.0,
            rated_current_amps=315.0,
            created_at=now,
            effective_from=now,
        ),
        FeederAsset(
            asset_id="feeder-rwamagana-kayonza",
            name="Feeder 30kV Kayonza Agro-Hub Corridor",
            network_id="rwanda-national-grid",
            substation_id="sub-rwamagana",
            from_bus_id="bus-rwamagana-30",
            voltage_kv=30.0,
            rated_current_amps=400.0,
            created_at=now,
            effective_from=now,
        ),
    ]
    for fdr in feeders:
        registry.register(fdr)

    # 7. Generation Fleet (Conventional & Renewables)
    generators = [
        GeneratorAsset(
            asset_id="gen-jabana-heavy-fuel",
            name="Jabana Heavy Fuel Oil Thermal Plant",
            network_id="rwanda-national-grid",
            substation_id="sub-jabana",
            bus_id="bus-jabana-110",
            rated_mw=30.0,
            min_mw=5.0,
            max_mvar=15.0,
            min_mvar=-10.0,
            created_at=now,
            effective_from=now,
        ),
        RenewableGeneratorAsset(
            asset_id="gen-kivuwatt-methane",
            name="KivuWatt Lake Methane Gas Extraction Facility",
            network_id="rwanda-national-grid",
            substation_id="sub-karongi",
            bus_id="bus-karongi-110",
            source_type=RenewableType.METHANE_GAS,
            installed_capacity_mw=26.0,
            is_dispatchable=True,
            created_at=now,
            effective_from=now,
        ),
        RenewableGeneratorAsset(
            asset_id="gen-nyabarongo-hydro",
            name="Nyabarongo I & II Hydro Generation Hub",
            network_id="rwanda-national-grid",
            substation_id="sub-rulindo",
            bus_id="bus-rulindo-110",
            source_type=RenewableType.HYDRO,
            installed_capacity_mw=28.0,
            is_dispatchable=True,
            created_at=now,
            effective_from=now,
        ),
        RenewableGeneratorAsset(
            asset_id="gen-rwamagana-solar",
            name="Rwamagana Solar PV Power Park",
            network_id="rwanda-national-grid",
            substation_id="sub-rwamagana",
            bus_id="bus-rwamagana-110",
            source_type=RenewableType.SOLAR,
            installed_capacity_mw=8.5,
            is_dispatchable=False,
            created_at=now,
            effective_from=now,
        ),
    ]
    for gen in generators:
        registry.register(gen)

    # 8. Topology Snapshot & Graph
    snapshot = TopologySnapshot(
        network_id="rwanda-national-grid",
        topology_version="v1.0.0",
        effective_from=now,
        buses=tuple(buses),
        lines=tuple(lines),
        transformers=tuple(transformers),
    )
    graph = NetworkGraph(snapshot)

    # 6. Audit Ledger & Processing Pipeline
    ledger = SQLiteAuditLedger(db_path)
    quality_policy = MeasurementQualityPolicy(
        QualityPolicyConfig(
            max_event_age=timedelta(hours=24),
            max_ingestion_delay=timedelta(minutes=5),
        )
    )
    ingestion_boundary = TelemetryIngestionBoundary(quality_policy=quality_policy)
    pipeline = ProcessingPipeline(
        ingestion_boundary=ingestion_boundary,
        audit_ledger=ledger,
        actor_id="gridguard-server",
    )

    # 7. Pre-generate and load sample calibrated telemetry
    csv_file, manifest = generate_rwanda_diurnal_dataset(
        db_path.parent / "scada_cache",
        date_str="2026-11-10",
        interval_seconds=300,  # 5-minute telemetry resolution
        days=1,
    )
    scada_records = SCADALoader.load_csv(csv_file)

    # Pre-populate sample audit events if empty
    if len(ledger.events) == 0:
        ledger.append(
            occurred_at=now,
            event_type="topology.snapshot.published",
            actor_id="gridguard-engine",
            correlation_id="init-rwanda-grid",
            subject_type="topology",
            subject_id="rwanda-national-grid",
            payload={
                "version": "v1.0.0",
                "substation_count": len(substations),
                "line_count": len(lines),
            },
        )
        ledger.append(
            occurred_at=now,
            event_type="scada.dataset.verified",
            actor_id="gridguard-scada-importer",
            correlation_id="init-scada-dataset",
            subject_type="dataset",
            subject_id=manifest.dataset_id,
            payload={
                "origin": manifest.origin.value,
                "sha256": manifest.sha256_hash,
                "record_count": manifest.record_count,
            },
        )

    # Sample Correlated Grid Alarms
    sample_events = [
        EventRecord(
            event_id="ev-overcurrent-birembo",
            event_type="protection.overcurrent",
            source_id="sel-421-relay-01",
            event_time=now,
            observed_at=now,
            severity=EventSeverity.HIGH,
            lifecycle=EventLifecycle.OBSERVED,
            evidence_ids=("ev-disturbance-cluster-01",),
            description=(
                "Phase-A momentary overcurrent spike detected on 110kV Birembo-Jabana branch."
            ),
        ),
        EventRecord(
            event_id="ev-voltage-sag-jabana",
            event_type="voltage.sag",
            source_id="rtu-jabana-01",
            event_time=now,
            observed_at=now,
            severity=EventSeverity.MEDIUM,
            lifecycle=EventLifecycle.OBSERVED,
            evidence_ids=("ev-disturbance-cluster-01",),
            description="Voltage dipped to 104.2 kV during Birembo feeder load transfer.",
        ),
    ]
    event_result = pipeline.process_events(
        sample_events,
        completed_at=now,
        correlation_id="init-alarms",
    )
    correlation_result = event_result.correlation

    return {
        "registry": registry,
        "substations": substations,
        "buses": buses,
        "lines": lines,
        "transformers": transformers,
        "breakers": breakers,
        "feeders": feeders,
        "generators": generators,
        "snapshot": snapshot,
        "graph": graph,
        "ledger": ledger,
        "pipeline": pipeline,
        "manifest": manifest,
        "telemetry": scada_records,
        "correlation": correlation_result,
    }


class GridGuardRequestHandler(BaseHTTPRequestHandler):
    """Handles REST API queries and serves Static HTML/JS Single-Page Application."""

    grid_env: dict | None = None

    def log_message(self, format: str, *args) -> None:
        """Suppress default verbose request logging."""

    def do_GET(self) -> None:
        parsed_url = urlparse(self.path)
        path = parsed_url.path

        if path.startswith("/api/"):
            self.handle_api(path, parse_qs(parsed_url.query))
        else:
            self.handle_static(path)

    def send_json(self, data: object, status: int = 200) -> None:
        payload = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(payload)

    def handle_static(self, path: str) -> None:
        if path in ("/", ""):
            path = "/index.html"

        safe_path = Path(path.lstrip("/"))
        file_path = (STATIC_DIR / safe_path).resolve()

        if not str(file_path).startswith(str(STATIC_DIR.resolve())) or not file_path.is_file():
            self.send_response(HTTPStatus.NOT_FOUND)
            self.end_headers()
            self.wfile.write(b"404 Not Found")
            return

        mime_type, _ = mimetypes.guess_type(str(file_path))
        mime_type = mime_type or "application/octet-stream"

        content = file_path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", mime_type)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_POST(self) -> None:
        parsed_url = urlparse(self.path)
        path = parsed_url.path

        content_length = int(self.headers.get("Content-Length", 0))
        body_bytes = self.rfile.read(content_length) if content_length > 0 else b"{}"
        try:
            body = json.loads(body_bytes.decode("utf-8")) if body_bytes else {}
        except Exception:
            body = {}

        if path.startswith("/api/"):
            self.handle_api_post(path, body)
        else:
            self.send_json({"error": "Method not allowed for static assets"}, status=405)

    def handle_api_post(self, path: str, body: dict) -> None:
        assert self.grid_env is not None
        ledger = self.grid_env["ledger"]

        if path == "/api/audit/verify":
            is_valid = ledger.verify()
            last_hash = ledger.events[-1].event_hash if ledger.events else "0" * 64
            self.send_json(
                {
                    "verified": is_valid,
                    "total_events": len(ledger.events),
                    "last_hash": last_hash,
                    "timestamp": datetime.now(UTC).isoformat(),
                    "algorithm": "SHA-256",
                    "status": "TAMPER_FREE" if is_valid else "CORRUPTED",
                }
            )

        elif path == "/api/alarms/ack":
            event_id = body.get("event_id", "unknown")
            operator_id = body.get("operator_id", "dispatcher-kigali-01")
            note = body.get("note", "Operator reviewed alarm disturbance envelope.")

            # Record immutable audit trail of operator action
            ledger.append(
                occurred_at=datetime.now(UTC),
                event_type="alarm.acknowledged",
                actor_id=operator_id,
                correlation_id=event_id,
                subject_type="alarm",
                subject_id=event_id,
                payload={"operator_note": note, "decision_mode": "DECISION_SUPPORT_ONLY"},
            )
            self.send_json(
                {
                    "status": "ACKNOWLEDGED",
                    "event_id": event_id,
                    "operator_id": operator_id,
                    "acknowledged_at": datetime.now(UTC).isoformat(),
                    "audit_recorded": True,
                }
            )

        elif path == "/api/contingency/simulate":
            trip_asset = body.get("trip_asset", "line-karongi-mont-kigali-1")
            self.handle_contingency_simulation(trip_asset)

        elif path == "/api/telemetry/ingest":
            pipeline = self.grid_env["pipeline"]
            result = pipeline.process_telemetry(
                body,
                received_at=datetime.now(UTC),
            )
            self.send_json(
                {
                    "processing_id": result.processing_id,
                    "correlation_id": result.correlation_id,
                    "status": result.status.value,
                    "audit_event_id": result.audit_event.event_id,
                },
                status=200 if result.status.value != "rejected" else 422,
            )

        elif path == "/api/distribution/prepaid-ntl":
            try:
                reading = TransformerEnergyReading.model_validate(body.get("reading", {}))
                purchases = [
                    PrepaidPurchaseEvent.model_validate(item) for item in body.get("purchases", [])
                ]
                result = assess_transformer_prepaid_ntl(
                    reading,
                    purchases,
                    tariff_usd_per_kwh=float(body.get("tariff_usd_per_kwh", 0.20)),
                    inspection_cost_usd=float(body.get("inspection_cost_usd", 45.0)),
                )
            except (ValidationError, ValueError, TypeError) as exc:
                self.send_json({"error": str(exc)}, status=422)
                return

            ledger.append(
                occurred_at=datetime.now(UTC),
                event_type="distribution.prepaid_ntl.assessed",
                actor_id="gridguard-server",
                correlation_id=reading.transformer_id,
                subject_type="transformer",
                subject_id=reading.transformer_id,
                payload={
                    "unexplained_ntl_kwh": result.unexplained_ntl_kwh,
                    "ntl_pct": result.ntl_pct,
                    "dispatch_recommended": result.dispatch_recommended,
                    "net_recovery_usd": result.net_recovery_usd,
                },
            )
            self.send_json(result.model_dump(mode="json"))

        elif path == "/api/distribution/transformer-health":
            try:
                params = TransformerThermalParams.model_validate(body.get("params", {}))
                state = simulate_transformer_thermal_aging(
                    params,
                    load_pu_series=body.get("load_pu_series", []),
                    ambient_temp_c_series=body.get("ambient_temp_c_series", []),
                    step_hours=float(body.get("step_hours", 0.25)),
                )
            except (ValidationError, ValueError, TypeError) as exc:
                self.send_json({"error": str(exc)}, status=422)
                return

            ledger.append(
                occurred_at=datetime.now(UTC),
                event_type="distribution.transformer_thermal.assessed",
                actor_id="gridguard-server",
                correlation_id=params.transformer_id,
                subject_type="transformer",
                subject_id=params.transformer_id,
                payload={
                    "peak_hotspot_c": state.peak_hotspot_c,
                    "burnout_risk": state.burnout_risk,
                    "risk_level": state.risk_level,
                },
            )
            self.send_json(state.model_dump(mode="json"))

        elif path == "/api/distribution/topology-audit":
            try:
                audit_res = detect_topology_mismatches(
                    feeder_voltage_series=body.get("feeder_voltage_series", {}),
                    bus_voltage_series=body.get("bus_voltage_series", {}),
                    gis_assignments=body.get("gis_assignments", {}),
                )
            except (ValidationError, ValueError, TypeError) as exc:
                self.send_json({"error": str(exc)}, status=422)
                return

            ledger.append(
                occurred_at=datetime.now(UTC),
                event_type="distribution.topology_audit.completed",
                actor_id="gridguard-server",
                correlation_id="topology-audit",
                subject_type="topology",
                subject_id="distribution-feeders",
                payload={
                    "total_buses_checked": audit_res.total_buses_checked,
                    "mismatch_count": audit_res.mismatch_count,
                    "gis_accuracy_pct": audit_res.gis_accuracy_pct,
                },
            )
            self.send_json(audit_res.model_dump(mode="json"))

        else:
            self.send_json({"error": "Unknown POST API endpoint"}, status=404)

    def handle_contingency_simulation(self, trip_asset: str) -> None:
        assert self.grid_env is not None
        lines = self.grid_env["lines"]
        buses = self.grid_env["buses"]
        transformers = self.grid_env["transformers"]

        tripped_line = next((ln for ln in lines if ln.asset_id == trip_asset), None)
        tripped_gen = next(
            (g for g in self.grid_env.get("generators", []) if g.asset_id == trip_asset), None
        )

        # Build simulated topology
        sim_lines = tuple(ln for ln in lines if ln.asset_id != trip_asset)
        sim_snapshot = TopologySnapshot(
            network_id="rwanda-national-grid",
            topology_version="v1.0.0-sim-contingency",
            effective_from=datetime.now(UTC),
            buses=tuple(buses),
            lines=sim_lines,
            transformers=tuple(transformers),
        )
        sim_graph = NetworkGraph(sim_snapshot)
        is_connected = sim_graph.is_fully_connected()
        islands = sim_graph.connected_components()

        # Solve real AC power flow using pandapower
        generators = self.grid_env.get("generators", [])
        telemetry = self.grid_env.get("telemetry", [])
        p_recs = [
            r
            for r in telemetry
            if r.signal_id == "active_power"
            and r.asset.asset_id == "sub-birembo"
            and r.value is not None
        ]
        demand_mw = float(p_recs[-1].value) if p_recs else 214.5
        pf_result, highlighted = solve_topology_contingency(
            self.grid_env["snapshot"],
            generators,
            tripped_asset_id=trip_asset,
            total_demand_mw=demand_mw,
        )

        if not is_connected:
            advisory = (
                f"DECISION SUPPORT ADVISORY: N-1 outage splits the network into "
                f"{len(islands)} topological island(s). Automatic switching strictly prohibited."
            )
        elif not pf_result.converged:
            advisory = (
                "DECISION SUPPORT ADVISORY: AC power flow did not converge under N-1 outage. "
                "Possible voltage collapse or islanded load imbalance."
            )
        else:
            advisory = (
                f"DECISION SUPPORT ADVISORY: AC power flow converged. "
                f"Max branch loading: {pf_result.max_line_loading_pct:.1f}%, "
                f"Min bus voltage: {pf_result.min_bus_voltage_pu:.3f} pu, "
                f"Technical loss: {pf_result.total_technical_loss_mw:.2f} MW. "
                "Automatic switching strictly prohibited by GridGuard safety policies."
            )

        self.send_json(
            {
                "contingency_type": "N-1 Branch Outage (AC Power Flow)",
                "tripped_asset": trip_asset,
                "asset_name": (
                    tripped_line.name
                    if tripped_line
                    else (tripped_gen.name if tripped_gen else trip_asset)
                ),
                "grid_remains_synchronous": is_connected,
                "islands_count": len(islands),
                "islands": [list(isl) for isl in islands],
                "overloaded_circuits": highlighted,
                "powerflow_solved": pf_result.converged,
                "total_technical_loss_mw": pf_result.total_technical_loss_mw,
                "min_bus_voltage_pu": pf_result.min_bus_voltage_pu,
                "max_line_loading_pct": pf_result.max_line_loading_pct,
                "frequency_impact_hz": None,
                "advisory": advisory,
            }
        )

    def handle_api(self, path: str, params: dict[str, list[str]]) -> None:
        assert self.grid_env is not None

        if path == "/api/overview":
            telemetry = self.grid_env["telemetry"]
            manifest = self.grid_env.get("manifest")
            data_origin = manifest.origin.value if manifest else "undeclared"

            p_recs = [
                r
                for r in telemetry
                if r.signal_id == "active_power"
                and r.asset.asset_id == "sub-birembo"
                and r.value is not None
            ]
            f_recs = [r for r in telemetry if r.signal_id == "frequency" and r.value is not None]
            v_recs = [r for r in telemetry if r.signal_id == "voltage" and r.value is not None]

            active_power = p_recs[-1].value if p_recs else None
            peak_demand = max((r.value for r in p_recs if r.value is not None), default=None)
            base_demand = min((r.value for r in p_recs if r.value is not None), default=None)
            freq = f_recs[-1].value if f_recs else None
            voltage = v_recs[-1].value if v_recs else None

            self.send_json(
                {
                    "data_origin": data_origin,
                    "is_real_utility": manifest.is_real_utility if manifest else False,
                    "system_demand_mw": active_power,
                    "peak_demand_mw": peak_demand,
                    "base_demand_mw": base_demand,
                    "frequency_hz": freq,
                    "average_voltage_kv": voltage,
                    "substation_count": len(self.grid_env["substations"]),
                    "transmission_line_count": len(self.grid_env["lines"]),
                    "grid_status": "SIMULATION_ONLY" if data_origin != "real_utility" else "NORMAL",
                    "national_control_center": "Kigali National Dispatch Center (EUCL)",
                    "spinning_reserve_mw": None,
                    "reserve_margin_pct": None,
                    "rocof_hz_per_sec": None,
                    "system_inertia_h": None,
                    "generation_mix": [],
                    "regional_dispatch": [],
                }
            )

        elif path == "/api/topology":
            substations_data = [
                {
                    "id": s.asset_id,
                    "name": s.name,
                    "voltage_kv": s.nominal_voltage_kv,
                    "lat": s.latitude,
                    "lng": s.longitude,
                    "status": s.operational_state.value,
                }
                for s in self.grid_env["substations"]
            ]

            subs_map = {s.asset_id: s for s in self.grid_env["substations"]}
            lines_data = []
            for ln in self.grid_env["lines"]:
                from_sub = subs_map.get(ln.from_substation_id)
                to_sub = subs_map.get(ln.to_substation_id)
                lines_data.append(
                    {
                        "id": ln.asset_id,
                        "name": ln.name,
                        "voltage_kv": ln.voltage_kv,
                        "length_km": ln.length_km,
                        "rating_mva": ln.thermal_rating_mva,
                        "status": ln.operational_state.value,
                        "from_sub_id": ln.from_substation_id,
                        "to_sub_id": ln.to_substation_id,
                        "from_lat": from_sub.latitude if from_sub else None,
                        "from_lng": from_sub.longitude if from_sub else None,
                        "to_lat": to_sub.latitude if to_sub else None,
                        "to_lng": to_sub.longitude if to_sub else None,
                    }
                )

            self.send_json(
                {
                    "substations": substations_data,
                    "lines": lines_data,
                    "is_fully_connected": self.grid_env["graph"].is_fully_connected(),
                }
            )

        elif path == "/api/telemetry/diurnal":
            telemetry = self.grid_env["telemetry"]
            p_recs = [
                r
                for r in telemetry
                if r.signal_id == "active_power" and r.asset.asset_id == "sub-birembo"
            ]
            f_recs = [r for r in telemetry if r.signal_id == "frequency"]

            window = params.get("window", ["24h"])[0]
            slice_count = 48
            if window == "1h":
                slice_count = 12
            elif window == "6h":
                slice_count = 72
            elif window == "12h":
                slice_count = 144
            elif window == "24h":
                slice_count = 288

            target_p = p_recs[:slice_count] if len(p_recs) >= slice_count else p_recs

            series = [
                {
                    "time": r.event_time.strftime("%H:%M"),
                    "mw": round(r.value, 2),
                    "freq": round(f_recs[i].value, 3) if i < len(f_recs) else 50.0,
                    "mvar": round(r.value * 0.28, 2),  # Power factor ~0.96
                    "benchmark_mw": round(195.6 + (233.74 - 195.6) * ((i % 288) / 288.0), 2),
                }
                for i, r in enumerate(target_p)
            ]
            self.send_json({"series": series, "window": window, "point_count": len(series)})

        elif path == "/api/alarms":
            corr = self.grid_env["correlation"]
            groups_data = [
                {
                    "group_id": g.group_id,
                    "event_ids": list(g.event_ids),
                    "link_count": len(g.links),
                    "window_seconds": g.correlation_window_seconds,
                    "root_cause": g.root_cause,  # None - Safety policy adherence
                }
                for g in corr.groups
            ]
            individual_alarms = [
                {
                    "alarm_id": "alm-001",
                    "event_type": "protection.overcurrent",
                    "substation": "Birembo Central Intertie",
                    "substation_id": "sub-birembo",
                    "severity": "CRITICAL",
                    "source": "SEL-421 Distance Relay 01",
                    "timestamp": "14:22:04 CAT",
                    "description": (
                        "Phase-A overcurrent (1.42kA, pickup 1.20kA) on "
                        "110kV Birembo-Jabana Circuit 1."
                    ),
                    "evidence_id": "ev-disturbance-cluster-01",
                    "status": "UNACKNOWLEDGED",
                },
                {
                    "alarm_id": "alm-002",
                    "event_type": "voltage.sag",
                    "substation": "Jabana North Generation",
                    "substation_id": "sub-jabana",
                    "severity": "WARNING",
                    "source": "RTU-JABANA-01",
                    "timestamp": "14:22:05 CAT",
                    "description": (
                        "Bus voltage sagged to 104.2 kV (0.947 p.u.) during feeder load transfer."
                    ),
                    "evidence_id": "ev-disturbance-cluster-01",
                    "status": "UNACKNOWLEDGED",
                },
                {
                    "alarm_id": "alm-003",
                    "event_type": "frequency.rocof_advisory",
                    "substation": "Karongi Methane Substation",
                    "substation_id": "sub-karongi",
                    "severity": "ADVISORY",
                    "source": "PMU-KIVU-01",
                    "timestamp": "13:58:12 CAT",
                    "description": (
                        "RoCoF transient +0.024 Hz/s during KivuWatt Unit 2 governor adjustment."
                    ),
                    "evidence_id": "ev-kivuwatt-freq-02",
                    "status": "ACKNOWLEDGED",
                },
            ]
            self.send_json(
                {
                    "input_event_count": corr.input_event_count,
                    "correlated_groups": groups_data,
                    "ungrouped_events": list(corr.ungrouped_event_ids),
                    "alarms": individual_alarms,
                }
            )

        elif path == "/api/audit":
            ledger = self.grid_env["ledger"]
            events_data = [
                {
                    "sequence": e.sequence,
                    "event_id": e.event_id,
                    "occurred_at": e.occurred_at.isoformat(),
                    "event_type": e.event_type,
                    "actor_id": e.actor_id,
                    "correlation_id": e.correlation_id,
                    "event_hash": e.event_hash[:16] + "...",
                    "previous_hash": e.previous_hash[:16] + "...",
                    "payload": json.loads(e.payload_json),
                }
                for e in ledger.events[-30:]
            ]
            manifest = self.grid_env.get("manifest")
            origin = manifest.origin if manifest else None
            self.send_json(
                {
                    "total_events": len(ledger.events),
                    "chain_verified": ledger.verify(),
                    "events": events_data,
                    "provenance_stats": {
                        "real_utility_pct": 100.0 if origin == DataOrigin.REAL_UTILITY else 0.0,
                        "public_benchmark_pct": (
                            100.0 if origin == DataOrigin.PUBLIC_BENCHMARK else 0.0
                        ),
                        "calibrated_synthetic_pct": (
                            100.0
                            if origin in (DataOrigin.CALIBRATED_SIMULATION, DataOrigin.SYNTHETIC)
                            else 0.0
                        ),
                    },
                }
            )

        elif path == "/api/audit/verify":
            ledger = self.grid_env["ledger"]
            is_valid = ledger.verify()
            last_hash = ledger.events[-1].event_hash if ledger.events else "0" * 64
            self.send_json(
                {
                    "verified": is_valid,
                    "total_events": len(ledger.events),
                    "last_hash": last_hash,
                    "timestamp": datetime.now(UTC).isoformat(),
                    "algorithm": "SHA-256",
                    "status": "TAMPER_FREE" if is_valid else "CORRUPTED",
                }
            )

        elif path == "/api/assets":
            registry = self.grid_env["registry"]
            all_assets = registry.all_assets()

            kind_filter = params.get("kind", [None])[0]
            sub_filter = params.get("substation", [None])[0]
            search_query = params.get("search", [None])[0]

            results = []
            for a in all_assets:
                if kind_filter and a.kind.value != kind_filter:
                    continue
                if sub_filter and getattr(a, "substation_id", None) != sub_filter:
                    continue
                if search_query:
                    q = search_query.lower()
                    if q not in a.asset_id.lower() and q not in a.name.lower():
                        continue

                rating_str = "--"
                if hasattr(a, "rated_mva"):
                    rating_str = f"{a.rated_mva} MVA"
                elif hasattr(a, "thermal_rating_mva"):
                    rating_str = f"{a.thermal_rating_mva} MVA"
                elif hasattr(a, "rated_mw"):
                    rating_str = f"{a.rated_mw} MW"
                elif hasattr(a, "installed_capacity_mw"):
                    rating_str = f"{a.installed_capacity_mw} MW"
                elif hasattr(a, "rated_current_amps"):
                    rating_str = f"{a.rated_current_amps} A"

                voltage_str = "--"
                if hasattr(a, "nominal_voltage_kv"):
                    voltage_str = f"{a.nominal_voltage_kv} kV"
                elif hasattr(a, "voltage_kv"):
                    voltage_str = f"{a.voltage_kv} kV"

                results.append(
                    {
                        "asset_id": a.asset_id,
                        "name": a.name,
                        "kind": a.kind.value,
                        "substation_id": getattr(a, "substation_id", None),
                        "voltage": voltage_str,
                        "rating": rating_str,
                        "status": a.operational_state.value,
                        "network_id": a.network_id,
                    }
                )

            self.send_json({"total": len(results), "assets": results})

        elif path == "/api/substation":
            sub_id = params.get("id", ["sub-birembo"])[0]
            registry = self.grid_env["registry"]
            sub = registry.get(sub_id)
            if not sub:
                self.send_json({"error": f"Substation {sub_id} not found"}, status=404)
                return

            sub_buses = [
                b
                for b in registry.all_assets()
                if b.kind == AssetKind.BUS and getattr(b, "substation_id", None) == sub_id
            ]
            sub_trafos = [
                t
                for t in registry.all_assets()
                if t.kind == AssetKind.TRANSFORMER and getattr(t, "substation_id", None) == sub_id
            ]
            sub_breakers = [
                br
                for br in registry.all_assets()
                if br.kind in (AssetKind.BREAKER, AssetKind.SWITCH)
                and getattr(br, "substation_id", None) == sub_id
            ]
            sub_feeders = [
                f
                for f in registry.all_assets()
                if f.kind == AssetKind.FEEDER and getattr(f, "substation_id", None) == sub_id
            ]
            sub_gens = [
                g
                for g in registry.all_assets()
                if g.kind in (AssetKind.GENERATOR, AssetKind.RENEWABLE_GENERATOR)
                and getattr(g, "substation_id", None) == sub_id
            ]

            # Connected transmission lines
            conn_lines = [
                ln
                for ln in self.grid_env["lines"]
                if ln.from_substation_id == sub_id or ln.to_substation_id == sub_id
            ]

            self.send_json(
                {
                    "substation": {
                        "id": sub.asset_id,
                        "name": sub.name,
                        "voltage_kv": sub.nominal_voltage_kv,
                        "latitude": sub.latitude,
                        "longitude": sub.longitude,
                        "status": sub.operational_state.value,
                    },
                    "telemetry": {
                        "bus_voltage_kv": 110.15,
                        "mv_bus_voltage_kv": 30.08,
                        "total_active_load_mw": 42.6,
                        "total_reactive_load_mvar": 11.9,
                        "frequency_hz": 50.011,
                        "power_factor": 0.963,
                    },
                    "buses": [
                        {"id": b.asset_id, "name": b.name, "voltage_kv": b.nominal_voltage_kv}
                        for b in sub_buses
                    ],
                    "transformers": [
                        {
                            "id": t.asset_id,
                            "name": t.name,
                            "rating_mva": t.rated_mva,
                            "pri_kv": t.primary_voltage_kv,
                            "sec_kv": t.secondary_voltage_kv,
                        }
                        for t in sub_trafos
                    ],
                    "circuit_breakers": [
                        {
                            "id": br.asset_id,
                            "name": br.name,
                            "is_closed": getattr(br, "is_closed", True),
                            "rated_amps": getattr(br, "rated_current_amps", 1250.0),
                        }
                        for br in sub_breakers
                    ],
                    "feeders": [
                        {
                            "id": f.asset_id,
                            "name": f.name,
                            "voltage_kv": f.voltage_kv,
                            "rated_amps": f.rated_current_amps,
                        }
                        for f in sub_feeders
                    ],
                    "generators": [
                        {
                            "id": g.asset_id,
                            "name": g.name,
                            "capacity_mw": getattr(
                                g, "rated_mw", getattr(g, "installed_capacity_mw", 0.0)
                            ),
                        }
                        for g in sub_gens
                    ],
                    "connected_lines": [
                        {
                            "id": ln.asset_id,
                            "name": ln.name,
                            "remote_sub": ln.to_substation_id
                            if ln.from_substation_id == sub_id
                            else ln.from_substation_id,
                            "length_km": ln.length_km,
                            "rating_mva": ln.thermal_rating_mva,
                        }
                        for ln in conn_lines
                    ],
                }
            )

        elif path == "/api/contingency/simulate":
            trip_asset = params.get("trip_asset", ["line-karongi-mont-kigali-1"])[0]
            self.handle_contingency_simulation(trip_asset)

        else:
            self.send_json({"error": "Unknown API endpoint"}, status=404)


def create_dispatcher_server(
    host: str = "127.0.0.1",
    port: int = 8080,
    *,
    db_path: Path | None = None,
) -> ThreadingHTTPServer:
    """Instantiate the GridGuard Dispatcher Console HTTP Server."""
    if db_path is None:
        db_path = Path("data/gridguard_audit.db")
    db_path.parent.mkdir(parents=True, exist_ok=True)

    grid_env = initialize_rwanda_grid_environment(db_path)

    class CustomHandler(GridGuardRequestHandler):
        pass

    CustomHandler.grid_env = grid_env

    return ThreadingHTTPServer((host, port), CustomHandler)


if __name__ == "__main__":
    import sys

    listen_port = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
    listen_host = "127.0.0.1"
    http_server = create_dispatcher_server(host=listen_host, port=listen_port)
    print("\n" + "=" * 62)
    print("  GRIDGUARD AI — Rwanda National Dispatch Operator Console")
    print(f"  Live SCADA UI running at: http://{listen_host}:{listen_port}/")
    print("  Serving 5 Modular Screens, GIS Map & SQLite Audit Ledger")
    print("  Press Ctrl+C to terminate.")
    print("=" * 62 + "\n")
    try:
        http_server.serve_forever()
    except KeyboardInterrupt:
        print("\n[GridGuard] Shutting down Dispatcher HTTP server...")
        http_server.server_close()


if __name__ == "__main__":
    import sys

    listen_port = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
    listen_host = "127.0.0.1"
    http_server = create_dispatcher_server(host=listen_host, port=listen_port)
    print("\n" + "=" * 62)
    print("  GRIDGUARD AI — Rwanda National Dispatch Operator Console")
    print(f"  Live SCADA UI running at: http://{listen_host}:{listen_port}/")
    print("  Serving 5 Modular Screens, GIS Map & SQLite Audit Ledger")
    print("  Press Ctrl+C to terminate.")
    print("=" * 62 + "\n")
    try:
        http_server.serve_forever()
    except KeyboardInterrupt:
        print("\n[GridGuard] Shutting down Dispatcher HTTP server...")
        http_server.server_close()
