/**
 * GRIDGUARD AI — REST API Service Client
 * Handles communication with the Python Dispatcher backend.
 */

export class GridApiClient {
  constructor(baseUrl = '') {
    this.baseUrl = baseUrl;
  }

  async getOverview() {
    const res = await fetch(`${this.baseUrl}/api/overview`);
    if (!res.ok) throw new Error(`Failed to fetch overview: ${res.statusText}`);
    return await res.json();
  }

  async getTopology() {
    const res = await fetch(`${this.baseUrl}/api/topology`);
    if (!res.ok) throw new Error(`Failed to fetch topology: ${res.statusText}`);
    return await res.json();
  }

  async getDiurnalTelemetry(window = '24h') {
    const res = await fetch(`${this.baseUrl}/api/telemetry/diurnal?window=${encodeURIComponent(window)}`);
    if (!res.ok) throw new Error(`Failed to fetch telemetry: ${res.statusText}`);
    return await res.json();
  }

  async getAlarms() {
    const res = await fetch(`${this.baseUrl}/api/alarms`);
    if (!res.ok) throw new Error(`Failed to fetch alarms: ${res.statusText}`);
    return await res.json();
  }

  async acknowledgeAlarm(eventId, operatorId = 'dispatcher-kigali-01', note = '') {
    const res = await fetch(`${this.baseUrl}/api/alarms/ack`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        event_id: eventId,
        operator_id: operatorId,
        note: note || 'Acknowledged via SCADA Dispatcher Console',
      }),
    });
    if (!res.ok) throw new Error(`Failed to acknowledge alarm: ${res.statusText}`);
    return await res.json();
  }

  async getAuditLedger() {
    const res = await fetch(`${this.baseUrl}/api/audit`);
    if (!res.ok) throw new Error(`Failed to fetch audit ledger: ${res.statusText}`);
    return await res.json();
  }

  async verifyAuditLedger() {
    const res = await fetch(`${this.baseUrl}/api/audit/verify`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
    });
    if (!res.ok) throw new Error(`Failed to verify audit ledger: ${res.statusText}`);
    return await res.json();
  }

  async getAssets(params = {}) {
    const query = new URLSearchParams(params).toString();
    const url = `${this.baseUrl}/api/assets${query ? `?${query}` : ''}`;
    const res = await fetch(url);
    if (!res.ok) throw new Error(`Failed to fetch assets: ${res.statusText}`);
    return await res.json();
  }

  async getSubstation(substationId) {
    const res = await fetch(`${this.baseUrl}/api/substation?id=${encodeURIComponent(substationId)}`);
    if (!res.ok) throw new Error(`Failed to fetch substation details: ${res.statusText}`);
    return await res.json();
  }

  async simulateContingency(tripAsset) {
    const res = await fetch(`${this.baseUrl}/api/contingency/simulate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ trip_asset: tripAsset }),
    });
    if (!res.ok) throw new Error(`Failed to simulate contingency: ${res.statusText}`);
    return await res.json();
  }
}
