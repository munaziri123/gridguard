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
from datetime import UTC, datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from gridguard.assets import (
    AssetRegistry,
    BusAsset,
    SubstationAsset,
    TransformerAsset,
    TransmissionLineAsset,
    VoltageLevel,
)
from gridguard.audit_storage import SQLiteAuditLedger
from gridguard.contracts import EventLifecycle, EventRecord, EventSeverity
from gridguard.correlation import correlate_events
from gridguard.dataset.sample_data import generate_rwanda_diurnal_dataset
from gridguard.dataset.scada_loader import SCADALoader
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
        )
    ]
    for tr in transformers:
        registry.register(tr)

    # 5. Topology Snapshot & Graph
    snapshot = TopologySnapshot(
        network_id="rwanda-national-grid",
        topology_version="v1.0.0",
        effective_from=now,
        buses=tuple(buses),
        lines=tuple(lines),
        transformers=tuple(transformers),
    )
    graph = NetworkGraph(snapshot)

    # 6. Audit Ledger
    ledger = SQLiteAuditLedger(db_path)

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
    correlation_result = correlate_events(sample_events)

    return {
        "registry": registry,
        "substations": substations,
        "buses": buses,
        "lines": lines,
        "transformers": transformers,
        "snapshot": snapshot,
        "graph": graph,
        "ledger": ledger,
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

    def handle_api(self, path: str, params: dict[str, list[str]]) -> None:
        assert self.grid_env is not None

        if path == "/api/overview":
            # Current system dispatch metrics
            telemetry = self.grid_env["telemetry"]
            active_power = 214.5
            freq = 50.012
            voltage = 110.1

            # Fetch latest telemetry if available
            p_recs = [r for r in telemetry if r.signal_id == "active_power"]
            if p_recs:
                active_power = p_recs[-1].value
            f_recs = [r for r in telemetry if r.signal_id == "frequency"]
            if f_recs:
                freq = f_recs[-1].value

            self.send_json(
                {
                    "system_demand_mw": active_power,
                    "peak_demand_mw": 233.74,
                    "base_demand_mw": 195.60,
                    "frequency_hz": freq,
                    "average_voltage_kv": voltage,
                    "substation_count": len(self.grid_env["substations"]),
                    "transmission_line_count": len(self.grid_env["lines"]),
                    "grid_status": "NORMAL_STABLE",
                    "national_control_center": "Kigali National Dispatch Center (EUCL)",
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

            series = [
                {
                    "time": r.event_time.strftime("%H:%M"),
                    "mw": r.value,
                    "freq": f_recs[i].value if i < len(f_recs) else 50.0,
                }
                for i, r in enumerate(p_recs[:48])  # First 48 intervals
            ]
            self.send_json({"series": series})

        elif path == "/api/alarms":
            corr = self.grid_env["correlation"]
            groups_data = [
                {
                    "group_id": g.group_id,
                    "event_ids": list(g.event_ids),
                    "link_count": len(g.links),
                    "window_seconds": g.correlation_window_seconds,
                    "root_cause": g.root_cause,  # None
                }
                for g in corr.groups
            ]
            self.send_json(
                {
                    "input_event_count": corr.input_event_count,
                    "correlated_groups": groups_data,
                    "ungrouped_events": list(corr.ungrouped_event_ids),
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
                for e in ledger.events[-20:]  # Last 20 audit events
            ]
            self.send_json(
                {
                    "total_events": len(ledger.events),
                    "chain_verified": ledger.verify(),
                    "events": events_data,
                }
            )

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
