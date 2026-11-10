/**
 * Main Application Orchestrator
 * Boots all modular components, wires cross-component interactions, and manages polling.
 */

import { GridApiClient } from './api.js';
import { AlarmsComponent } from './components/alarms.js';
import { AssetExplorerComponent } from './components/asset_explorer.js';
import { AuditTableComponent } from './components/audit.js';
import { TelemetryChartComponent } from './components/chart.js';
import { ContingencyModalComponent } from './components/contingency.js';
import { HeaderMetricsComponent } from './components/header.js';
import { GridMapComponent } from './components/map.js';
import { NavigationComponent } from './components/nav.js';
import { OverviewComponent } from './components/overview.js';
import { SubstationDrawerComponent } from './components/substation_drawer.js';

class DispatcherApp {
  constructor() {
    this.api = new GridApiClient();

    // 1. Navigation & Header
    this.nav = new NavigationComponent((tabId) => this.onTabChanged(tabId));
    this.header = new HeaderMetricsComponent();

    // 2. Substation Drawer
    this.drawer = new SubstationDrawerComponent('substation-drawer');

    // 3. Modals
    this.contingency = new ContingencyModalComponent(
      'contingency-modal',
      (tripAsset) => this.api.simulateContingency(tripAsset)
    );

    // 4. Screen Components
    this.overview = new OverviewComponent('view-overview');
    this.map = new GridMapComponent('map', (subId) => this.inspectSubstation(subId));
    this.chart = new TelemetryChartComponent('diurnalChart', (window) => this.fetchDiurnalTelemetry(window));
    this.assets = new AssetExplorerComponent(
      'assets-table-body',
      'assets-total-count-badge',
      (subId) => this.inspectSubstation(subId)
    );
    this.alarms = new AlarmsComponent(
      'alarms-container',
      'badge-alarm-count',
      (alarmId) => this.acknowledgeAlarm(alarmId)
    );
    this.audit = new AuditTableComponent(
      'audit-table-body',
      'badge-audit-verify',
      () => this.api.verifyAuditLedger()
    );

    this.cachedTopology = null;
    this.setupGlobalEvents();
  }

  setupGlobalEvents() {
    window.addEventListener('gridguard:navigate-tab', (e) => {
      const tab = e.detail?.tab;
      if (tab) this.nav.switchTab(tab);
    });
  }

  init() {
    this.refreshAll();
    // 5-second automatic real-time SCADA polling
    setInterval(() => this.pollFastTelemetry(), 5000);
  }

  onTabChanged(tabId) {
    if (tabId === 'map-view') {
      setTimeout(() => {
        this.map.init();
        if (this.cachedTopology) {
          this.map.render(this.cachedTopology);
        }
        this.map.resize();
      }, 100);
    } else if (tabId === 'assets') {
      this.fetchAssets();
    }
  }

  async refreshAll() {
    try {
      const [overview, topology, diurnal, alarms, audit, assets] = await Promise.all([
        this.api.getOverview(),
        this.api.getTopology(),
        this.api.getDiurnalTelemetry(this.chart.currentWindow),
        this.api.getAlarms(),
        this.api.getAuditLedger(),
        this.api.getAssets(),
      ]);

      this.cachedTopology = topology;

      // Render all components
      this.header.render(overview);
      this.overview.render(overview);
      this.map.render(topology);
      this.chart.render(diurnal.series);
      this.alarms.render(alarms);
      this.audit.render(audit);
      this.assets.render(assets);

      const unackCount = (alarms.alarms || []).filter(a => a.status === 'UNACKNOWLEDGED').length;
      this.nav.updateAlarmCount(unackCount);
    } catch (err) {
      console.error('[GridGuard] Error synchronizing telemetry cycle:', err);
    }
  }

  async pollFastTelemetry() {
    try {
      const [overview, alarms] = await Promise.all([
        this.api.getOverview(),
        this.api.getAlarms(),
      ]);
      this.header.render(overview);
      this.overview.render(overview);
      this.alarms.render(alarms);

      const unackCount = (alarms.alarms || []).filter(a => a.status === 'UNACKNOWLEDGED').length;
      this.nav.updateAlarmCount(unackCount);
    } catch (err) {
      console.error('[GridGuard] Error in fast telemetry polling:', err);
    }
  }

  async fetchDiurnalTelemetry(window) {
    try {
      const res = await this.api.getDiurnalTelemetry(window);
      this.chart.render(res.series);
    } catch (err) {
      console.error('[GridGuard] Error fetching diurnal telemetry:', err);
    }
  }

  async fetchAssets() {
    try {
      const res = await this.api.getAssets();
      this.assets.render(res);
    } catch (err) {
      console.error('[GridGuard] Error fetching assets:', err);
    }
  }

  async inspectSubstation(subId) {
    try {
      const subData = await this.api.getSubstation(subId);
      this.drawer.open(subData);
      if (this.nav.currentTab === 'map-view') {
        this.map.flyToSubstation(subId);
      }
    } catch (err) {
      console.error(`[GridGuard] Error loading substation ${subId}:`, err);
    }
  }

  async acknowledgeAlarm(alarmId) {
    try {
      await this.api.acknowledgeAlarm(alarmId, 'dispatcher-kigali-01', 'Acknowledged from SCADA operations console');
      const [alarms, audit] = await Promise.all([
        this.api.getAlarms(),
        this.api.getAuditLedger(),
      ]);
      this.alarms.render(alarms);
      this.audit.render(audit);
      const unackCount = (alarms.alarms || []).filter(a => a.status === 'UNACKNOWLEDGED').length;
      this.nav.updateAlarmCount(unackCount);
    } catch (err) {
      console.error(`[GridGuard] Error acknowledging alarm ${alarmId}:`, err);
    }
  }
}

// Bootstrap application on DOM load
document.addEventListener('DOMContentLoaded', () => {
  const app = new DispatcherApp();
  app.init();
});
