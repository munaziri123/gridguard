/**
 * Top Dispatch Header Metrics Component
 * Displays national frequency, real-time demand, grid voltage, and ledger status.
 */

export class HeaderMetricsComponent {
  constructor() {
    this.freqEl = document.getElementById('metric-freq');
    this.mwEl = document.getElementById('metric-mw');
    this.kvEl = document.getElementById('metric-kv');
    this.statusBadgeEl = document.getElementById('badge-audit-verify');
    this.clockEl = document.getElementById('header-clock');
    this.contingencyBtn = document.getElementById('btn-header-contingency');

    this.initClock();
    this.setupListeners();
  }

  initClock() {
    this.updateClock();
    setInterval(() => this.updateClock(), 1000);
  }

  updateClock() {
    if (!this.clockEl) return;
    const now = new Date();
    // Central Africa Time (CAT is UTC+2)
    const catHours = (now.getUTCHours() + 2) % 24;
    const catStr = `${String(catHours).padStart(2, '0')}:${String(now.getUTCMinutes()).padStart(2, '0')}:${String(now.getUTCSeconds()).padStart(2, '0')} CAT`;
    this.clockEl.textContent = catStr;
  }

  setupListeners() {
    if (this.contingencyBtn) {
      this.contingencyBtn.addEventListener('click', () => {
        window.dispatchEvent(new CustomEvent('gridguard:open-contingency-modal'));
      });
    }
  }

  render(data) {
    if (!data) return;

    if (this.freqEl && data.frequency_hz !== undefined) {
      this.freqEl.textContent = data.frequency_hz.toFixed(3);
      const dev = Math.abs(data.frequency_hz - 50.0);
      if (dev > 0.15) {
        this.freqEl.className = 'text-2xl font-bold mono text-rose-500 animate-pulse';
      } else if (dev > 0.05) {
        this.freqEl.className = 'text-2xl font-bold mono text-amber-400';
      } else {
        this.freqEl.className = 'text-2xl font-bold mono text-emerald-400';
      }
    }

    if (this.mwEl && data.system_demand_mw !== undefined) {
      this.mwEl.textContent = data.system_demand_mw.toFixed(2);
    }

    if (this.kvEl && data.average_voltage_kv !== undefined) {
      this.kvEl.textContent = data.average_voltage_kv.toFixed(1);
    }

    const subCountEl = document.getElementById('card-sub-count');
    if (subCountEl && data.substation_count !== undefined) {
      subCountEl.textContent = `${data.substation_count} Substations`;
    }

    const lineCountEl = document.getElementById('card-line-count');
    if (lineCountEl && data.transmission_line_count !== undefined) {
      lineCountEl.textContent = `${data.transmission_line_count} Circuits`;
    }

    const reserveEl = document.getElementById('metric-spinning-reserve');
    if (reserveEl && data.spinning_reserve_mw !== undefined) {
      reserveEl.textContent = `${data.spinning_reserve_mw.toFixed(1)} MW (${data.reserve_margin_pct || 22.5}%)`;
    }

    const rocofEl = document.getElementById('metric-rocof');
    if (rocofEl && data.rocof_hz_per_sec !== undefined) {
      rocofEl.textContent = `${data.rocof_hz_per_sec.toFixed(3)} Hz/s`;
    }
  }
}
