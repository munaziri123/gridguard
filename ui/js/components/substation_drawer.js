/**
 * Substation Single-Line Diagram & Telemetry Drawer Component
 * Slides out to reveal substation electrical bay layout, transformers, breakers, and feeders.
 */

export class SubstationDrawerComponent {
  constructor(drawerId, onClose) {
    this.drawerEl = document.getElementById(drawerId);
    this.closeBtn = document.getElementById('btn-close-substation-drawer');
    this.onClose = onClose;

    this.titleEl = document.getElementById('drawer-sub-name');
    this.idEl = document.getElementById('drawer-sub-id');
    this.voltageEl = document.getElementById('drawer-sub-voltage');
    this.statusEl = document.getElementById('drawer-sub-status');
    this.coordsEl = document.getElementById('drawer-sub-coords');

    this.telemetryMwEl = document.getElementById('drawer-telemetry-mw');
    this.telemetryMvarEl = document.getElementById('drawer-telemetry-mvar');
    this.telemetryKvEl = document.getElementById('drawer-telemetry-kv');
    this.telemetryPfEl = document.getElementById('drawer-telemetry-pf');

    this.busesContainer = document.getElementById('drawer-buses-container');
    this.trafosContainer = document.getElementById('drawer-trafos-container');
    this.breakersContainer = document.getElementById('drawer-breakers-container');
    this.feedersContainer = document.getElementById('drawer-feeders-container');
    this.linesContainer = document.getElementById('drawer-lines-container');

    this.setupListeners();
  }

  setupListeners() {
    if (this.closeBtn) {
      this.closeBtn.addEventListener('click', () => this.close());
    }
  }

  open(subData) {
    if (!this.drawerEl || !subData) return;

    const sub = subData.substation;
    const telem = subData.telemetry || {};

    if (this.titleEl) this.titleEl.textContent = sub.name;
    if (this.idEl) this.idEl.textContent = sub.id;
    if (this.voltageEl) this.voltageEl.textContent = `${sub.voltage_kv} kV`;
    if (this.statusEl) {
      this.statusEl.textContent = sub.status.toUpperCase();
      this.statusEl.className = sub.status === 'in_service'
        ? 'px-2 py-0.5 rounded text-[11px] font-bold bg-emerald-500/10 text-emerald-400 border border-emerald-500/30'
        : 'px-2 py-0.5 rounded text-[11px] font-bold bg-rose-500/10 text-rose-400 border border-rose-500/30';
    }
    if (this.coordsEl && sub.latitude && sub.longitude) {
      this.coordsEl.textContent = `${sub.latitude.toFixed(4)}, ${sub.longitude.toFixed(4)}`;
    }

    // Live Telemetry
    if (this.telemetryMwEl) this.telemetryMwEl.textContent = `${(telem.total_active_load_mw || 0).toFixed(1)} MW`;
    if (this.telemetryMvarEl) this.telemetryMvarEl.textContent = `${(telem.total_reactive_load_mvar || 0).toFixed(1)} MVAR`;
    if (this.telemetryKvEl) this.telemetryKvEl.textContent = `${(telem.bus_voltage_kv || 0).toFixed(2)} kV`;
    if (this.telemetryPfEl) this.telemetryPfEl.textContent = (telem.power_factor || 0.96).toFixed(3);

    // Buses
    if (this.busesContainer) {
      this.busesContainer.innerHTML = (subData.buses || []).map(b => `
        <div class="p-2.5 rounded-lg bg-slate-900/80 border border-slate-800">
          <div class="flex items-center justify-between text-xs mb-1">
            <span class="font-semibold text-slate-200">${b.name}</span>
            <span class="mono text-sky-400 font-bold">${b.voltage_kv} kV</span>
          </div>
          <div class="text-[11px] text-slate-400 mono">${b.id}</div>
          <div class="mt-2 ${b.voltage_kv >= 110 ? 'sld-bus-110' : 'sld-bus-30'}"></div>
        </div>
      `).join('');
    }

    // Transformers
    if (this.trafosContainer) {
      this.trafosContainer.innerHTML = (subData.transformers || []).map(t => `
        <div class="p-2.5 rounded-lg bg-slate-900/80 border border-slate-800 flex items-center justify-between">
          <div>
            <div class="text-xs font-semibold text-slate-200">${t.name}</div>
            <div class="text-[10px] text-slate-400 mono">Ratio: ${t.pri_kv}kV / ${t.sec_kv}kV</div>
          </div>
          <div class="text-right">
            <div class="text-xs font-bold text-amber-400 mono">${t.rating_mva} MVA</div>
            <span class="text-[10px] text-emerald-400">IN_SERVICE</span>
          </div>
        </div>
      `).join('');
    }

    // Circuit Breakers
    if (this.breakersContainer) {
      this.breakersContainer.innerHTML = (subData.circuit_breakers || []).map(cb => `
        <div class="p-2.5 rounded-lg bg-slate-900/80 border border-slate-800 flex items-center justify-between">
          <div class="flex items-center gap-2.5">
            <div class="${cb.is_closed ? 'sld-breaker-closed' : 'sld-breaker-open'}"></div>
            <div>
              <div class="text-xs font-semibold text-slate-200">${cb.name}</div>
              <div class="text-[10px] text-slate-400 mono">${cb.id}</div>
            </div>
          </div>
          <div class="text-right">
            <span class="text-[11px] font-bold mono ${cb.is_closed ? 'text-emerald-400' : 'text-rose-400'}">
              ${cb.is_closed ? 'CLOSED' : 'OPEN'}
            </span>
            <div class="text-[10px] text-slate-400 mono">${cb.rated_amps}A</div>
          </div>
        </div>
      `).join('');
    }

    // Outgoing Feeders
    if (this.feedersContainer) {
      this.feedersContainer.innerHTML = (subData.feeders || []).map(f => `
        <div class="p-2.5 rounded-lg bg-slate-900/80 border border-slate-800 flex items-center justify-between">
          <div>
            <div class="text-xs font-semibold text-slate-200">${f.name}</div>
            <div class="text-[10px] text-slate-400 mono">${f.voltage_kv}kV Radial Feeder</div>
          </div>
          <div class="text-right">
            <div class="text-xs font-bold text-sky-400 mono">${f.rated_amps} A</div>
            <span class="text-[10px] text-emerald-400">ENERGIZED</span>
          </div>
        </div>
      `).join('');
    }

    // Connected Transmission Lines
    if (this.linesContainer) {
      this.linesContainer.innerHTML = (subData.connected_lines || []).map(l => `
        <div class="p-2.5 rounded-lg bg-slate-900/80 border border-slate-800 flex items-center justify-between">
          <div>
            <div class="text-xs font-semibold text-slate-200">${l.name}</div>
            <div class="text-[10px] text-slate-400 mono">Remote: ${l.remote_sub} (${l.length_km} km)</div>
          </div>
          <div class="text-right">
            <div class="text-xs font-bold text-indigo-400 mono">${l.rating_mva} MVA</div>
            <span class="text-[10px] text-emerald-400">IN SERVICE</span>
          </div>
        </div>
      `).join('');
    }

    this.drawerEl.classList.remove('drawer-closed');
    this.drawerEl.classList.add('drawer-open');
  }

  close() {
    if (!this.drawerEl) return;
    this.drawerEl.classList.remove('drawer-open');
    this.drawerEl.classList.add('drawer-closed');
    if (this.onClose) this.onClose();
  }
}

