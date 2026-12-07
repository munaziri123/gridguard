"""Production-grade automated test suite for Stage 4: Operator Interface & REST Server."""

from __future__ import annotations

import json
import threading
import urllib.request

import pytest

from gridguard.server import create_dispatcher_server


@pytest.fixture(scope="module")
def server_instance(tmp_path_factory):
    tmp_dir = tmp_path_factory.mktemp("stage4_server")
    db_path = tmp_dir / "test_audit.db"

    server = create_dispatcher_server(host="127.0.0.1", port=8888, db_path=db_path)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    yield "http://127.0.0.1:8888"

    server.shutdown()
    server.server_close()


def test_api_overview_endpoint(server_instance):
    url = f"{server_instance}/api/overview"
    with urllib.request.urlopen(url) as response:
        assert response.status == 200
        data = json.loads(response.read().decode("utf-8"))

        assert data["data_origin"] == "calibrated_simulation"
        assert data["is_real_utility"] is False
        assert data["generation_mix"] == []
        assert "system_demand_mw" in data
        assert data["peak_demand_mw"] == 233.74
        assert data["base_demand_mw"] == 195.60
        assert data["frequency_hz"] > 49.0
        assert data["substation_count"] == 6
        assert data["transmission_line_count"] == 6


def test_api_topology_endpoint(server_instance):
    url = f"{server_instance}/api/topology"
    with urllib.request.urlopen(url) as response:
        assert response.status == 200
        data = json.loads(response.read().decode("utf-8"))

        assert len(data["substations"]) == 6
        assert len(data["lines"]) == 6
        assert data["is_fully_connected"] is True

        # Check Birembo coordinates
        birembo = next(s for s in data["substations"] if s["id"] == "sub-birembo")
        assert birembo["lat"] == -1.916
        assert birembo["lng"] == 30.083


def test_api_telemetry_diurnal_endpoint(server_instance):
    url = f"{server_instance}/api/telemetry/diurnal"
    with urllib.request.urlopen(url) as response:
        assert response.status == 200
        data = json.loads(response.read().decode("utf-8"))

        assert "series" in data
        assert len(data["series"]) > 0
        point = data["series"][0]
        assert "time" in point
        assert "mw" in point
        assert "freq" in point


def test_api_alarms_endpoint(server_instance):
    url = f"{server_instance}/api/alarms"
    with urllib.request.urlopen(url) as response:
        assert response.status == 200
        data = json.loads(response.read().decode("utf-8"))

        assert data["input_event_count"] >= 2
        assert len(data["correlated_groups"]) >= 1
        group = data["correlated_groups"][0]
        assert group["root_cause"] is None  # Safety policy adherence


def test_api_audit_endpoint(server_instance):
    url = f"{server_instance}/api/audit"
    with urllib.request.urlopen(url) as response:
        assert response.status == 200
        data = json.loads(response.read().decode("utf-8"))

        assert data["chain_verified"] is True
        assert len(data["events"]) >= 2
        assert "event_hash" in data["events"][0]


def test_api_assets_endpoint(server_instance):
    url = f"{server_instance}/api/assets"
    with urllib.request.urlopen(url) as response:
        assert response.status == 200
        data = json.loads(response.read().decode("utf-8"))

        assert "assets" in data
        assert data["total"] > 15
        # Ensure diverse asset types exist
        kinds = {a["kind"] for a in data["assets"]}
        assert "substation" in kinds
        assert "transmission_line" in kinds
        assert "transformer" in kinds
        assert "breaker" in kinds
        assert "feeder" in kinds
        assert "renewable_generator" in kinds


def test_api_substation_endpoint(server_instance):
    url = f"{server_instance}/api/substation?id=sub-birembo"
    with urllib.request.urlopen(url) as response:
        assert response.status == 200
        data = json.loads(response.read().decode("utf-8"))

        assert data["substation"]["id"] == "sub-birembo"
        assert len(data["buses"]) >= 2
        assert len(data["transformers"]) >= 1
        assert len(data["circuit_breakers"]) >= 1
        assert len(data["feeders"]) >= 1
        assert "telemetry" in data


def test_api_contingency_endpoint(server_instance):
    url = f"{server_instance}/api/contingency/simulate?trip_asset=line-karongi-mont-kigali-1"
    with urllib.request.urlopen(url) as response:
        assert response.status == 200
        data = json.loads(response.read().decode("utf-8"))

        assert data["contingency_type"] == "N-1 Branch Outage (AC Power Flow)"
        assert data["tripped_asset"] == "line-karongi-mont-kigali-1"
        assert data["powerflow_solved"] is True
        assert data["max_line_loading_pct"] > 0.0
        assert data["frequency_impact_hz"] is None
        assert "islands_count" in data
        assert "overloaded_circuits" in data
        assert "advisory" in data


def test_api_telemetry_ingest_endpoint(server_instance):
    url = f"{server_instance}/api/telemetry/ingest"
    payload = json.dumps(
        {
            "measurement_id": "m-live-test-001",
            "asset": {
                "asset_id": "sub-birembo",
                "asset_type": "substation",
                "network_id": "rwanda-national-grid",
            },
            "signal_id": "active_power",
            "value": 210.5,
            "unit": "MW",
            "event_time": "2026-11-10T12:00:00Z",
            "ingested_at": "2026-11-10T12:00:01Z",
            "source_id": "test-feeder-meter",
            "quality": "valid",
            "trust": "trusted",
        }
    ).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req) as response:
        assert response.status == 200
        data = json.loads(response.read().decode("utf-8"))
        assert data["status"] in ("accepted", "accepted_with_findings")
        assert "audit_event_id" in data


def test_api_audit_verify_endpoint(server_instance):
    url = f"{server_instance}/api/audit/verify"
    with urllib.request.urlopen(url) as response:
        assert response.status == 200
        data = json.loads(response.read().decode("utf-8"))

        assert data["verified"] is True
        assert data["algorithm"] == "SHA-256"
        assert data["status"] == "TAMPER_FREE"


def test_api_alarm_ack_endpoint(server_instance):
    url = f"{server_instance}/api/alarms/ack"
    payload = json.dumps(
        {"event_id": "alm-001", "operator_id": "dispatcher-test-01", "note": "Acknowledge test"}
    ).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req) as response:
        assert response.status == 200
        data = json.loads(response.read().decode("utf-8"))

        assert data["status"] == "ACKNOWLEDGED"
        assert data["audit_recorded"] is True


def test_static_html_serving(server_instance):
    url = f"{server_instance}/index.html"
    with urllib.request.urlopen(url) as response:
        assert response.status == 200
        content = response.read().decode("utf-8")
        assert "GRIDGUARD AI" in content
        assert "Rwanda High-Voltage Electrical Topology Map" in content
        assert "leaflet.js" in content


def test_static_assets_serving(server_instance):
    static_files = [
        "/css/style.css",
        "/js/app.js",
        "/js/api.js",
        "/js/components/header.js",
        "/js/components/nav.js",
        "/js/components/overview.js",
        "/js/components/chart.js",
        "/js/components/map.js",
        "/js/components/substation_drawer.js",
        "/js/components/asset_explorer.js",
        "/js/components/alarms.js",
        "/js/components/audit.js",
        "/js/components/contingency.js",
    ]
    for path in static_files:
        url = f"{server_instance}{path}"
        with urllib.request.urlopen(url) as response:
            assert response.status == 200
            content = response.read().decode("utf-8")
            assert len(content) > 50
