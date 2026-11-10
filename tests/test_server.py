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


def test_static_html_serving(server_instance):
    url = f"{server_instance}/index.html"
    with urllib.request.urlopen(url) as response:
        assert response.status == 200
        content = response.read().decode("utf-8")
        assert "GRIDGUARD AI" in content
        assert "Rwanda High-Voltage Electrical Topology Map" in content
        assert "leaflet.js" in content
