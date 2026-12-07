/**
 * Screen 1: National Grid Dispatch Overview Component
 * Renders generation fuel mix breakdown, regional dispatch tables, and stability indicators.
 */

export class OverviewComponent {
  constructor(containerId) {
    this.container = document.getElementById(containerId);
    this.genMixContainer = document.getElementById('generation-mix-container');
    this.regionalTableBody = document.getElementById('regional-dispatch-body');
    this.intertiesContainer = document.getElementById('interties-container');
    this.setupActions();
  }

  setupActions() {
    const btnSimStress = document.getElementById('btn-overview-stress-sim');
    if (btnSimStress) {
      btnSimStress.addEventListener('click', () => {
        window.dispatchEvent(new CustomEvent('gridguard:open-contingency-modal', {
          detail: { defaultAsset: 'line-karongi-mont-kigali-1' }
        }));
      });
    }

    const btnJumpMap = document.getElementById('btn-overview-jump-map');
    if (btnJumpMap) {
      btnJumpMap.addEventListener('click', () => {
        window.dispatchEvent(new CustomEvent('gridguard:navigate-tab', { detail: { tab: 'map-view' } }));
      });
    }
  }

  render(overviewData) {
    if (!overviewData) return;

    // 1. Generation Fuel Mix
    if (this.genMixContainer && Array.isArray(overviewData.generation_mix)) {
      this.genMixContainer.innerHTML = overviewData.generation_mix.length
        ? overviewData.generation_mix.map(item => `
        <div class="space-y-1.5">
          <div class="flex items-center justify-between text-xs">
            <span class="flex items-center gap-2 text-slate-300 font-medium">
              <span class="h-2.5 w-2.5 rounded-full" style="background-color: ${item.color}"></span>
              ${item.fuel}
            </span>
            <div class="flex items-center gap-2">
              <span class="font-bold text-white mono">${item.mw.toFixed(1)} MW</span>
              <span class="text-slate-400 mono text-[11px]">(${item.pct.toFixed(1)}%)</span>
            </div>
          </div>
          <div class="w-full bg-slate-900 rounded-full h-2 overflow-hidden border border-slate-800">
            <div class="h-full rounded-full transition-all duration-500" style="width: ${item.pct}%; background-color: ${item.color}"></div>
          </div>
        </div>
      `).join('')
        : '<div class="p-3 text-xs text-slate-400 bg-slate-900/60 rounded-lg border border-slate-800">Generation fuel mix telemetry not available in current dataset.</div>';
    }

    // 2. Regional Dispatch Table
    if (this.regionalTableBody && Array.isArray(overviewData.regional_dispatch)) {
      this.regionalTableBody.innerHTML = overviewData.regional_dispatch.length
        ? overviewData.regional_dispatch.map(reg => `
        <tr class="hover:bg-slate-800/40 transition">
          <td class="p-3 font-semibold text-slate-200">${reg.region}</td>
          <td class="p-3 mono font-bold text-sky-400">${reg.load_mw.toFixed(1)} MW</td>
          <td class="p-3 mono text-indigo-300">${reg.voltage_kv.toFixed(1)} kV</td>
          <td class="p-3">
            <span class="px-2 py-0.5 rounded text-[11px] font-semibold bg-emerald-500/10 text-emerald-400 border border-emerald-500/20">
              ${reg.status}
            </span>
          </td>
        </tr>
      `).join('')
        : '<tr><td colspan="4" class="p-3 text-xs text-slate-400 text-center">Regional feeder telemetry not available in current dataset.</td></tr>';
    }

    // 3. Regional Interties Flow
    if (this.intertiesContainer && overviewData.interties) {
      this.intertiesContainer.innerHTML = overviewData.interties.map(tie => `
        <div class="flex items-center justify-between p-2.5 rounded-lg bg-slate-900/60 border border-slate-800/80">
          <div>
            <div class="text-xs font-semibold text-slate-200">${tie.name}</div>
            <div class="text-[10px] text-slate-400 mono">Direction: <span class="text-emerald-400">${tie.direction}</span></div>
          </div>
          <div class="text-right">
            <div class="text-xs font-bold text-sky-400 mono">+${tie.flow_mw.toFixed(1)} MW</div>
            <span class="text-[10px] text-emerald-400 font-medium">${tie.status}</span>
          </div>
        </div>
      `).join('');
    }
  }
}

