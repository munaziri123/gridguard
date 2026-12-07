/**
 * N-1 Contingency Advisory Simulator Component
 * Provides interactive read-only disturbance simulation and dispatcher security advisory.
 */

export class ContingencyModalComponent {
  constructor(modalId, onSimulate) {
    this.modalEl = document.getElementById(modalId);
    this.closeBtn = document.getElementById('btn-close-contingency-modal');
    this.runBtn = document.getElementById('btn-run-contingency');
    this.assetSelect = document.getElementById('select-contingency-asset');
    this.resultsContainer = document.getElementById('contingency-results-container');
    this.onSimulate = onSimulate;

    this.setupListeners();
  }

  setupListeners() {
    if (this.closeBtn) {
      this.closeBtn.addEventListener('click', () => this.close());
    }

    if (this.modalEl) {
      this.modalEl.addEventListener('click', (e) => {
        if (e.target === this.modalEl) this.close();
      });
    }

    if (this.runBtn) {
      this.runBtn.addEventListener('click', async () => {
        const assetId = this.assetSelect ? this.assetSelect.value : 'line-karongi-mont-kigali-1';
        this.runBtn.textContent = 'EVALUATING TOPOLOGICAL REDISTRIBUTION...';
        this.runBtn.disabled = true;

        if (this.onSimulate) {
          try {
            const result = await this.onSimulate(assetId);
            this.renderResults(result);
          } catch (err) {
            console.error('Contingency evaluation failed:', err);
          } finally {
            this.runBtn.textContent = 'Run Contingency Evaluation';
            this.runBtn.disabled = false;
          }
        }
      });
    }

    // Global event listener to open modal from anywhere
    window.addEventListener('gridguard:open-contingency-modal', (e) => {
      const defaultAsset = e.detail?.defaultAsset;
      this.open(defaultAsset);
    });
  }

  open(defaultAsset) {
    if (!this.modalEl) return;
    if (defaultAsset && this.assetSelect) {
      this.assetSelect.value = defaultAsset;
    }
    this.modalEl.classList.remove('hidden');
    this.modalEl.classList.add('flex');
  }

  close() {
    if (!this.modalEl) return;
    this.modalEl.classList.add('hidden');
    this.modalEl.classList.remove('flex');
  }

  renderResults(res) {
    if (!this.resultsContainer || !res) return;

    const overloadedHtml = (res.overloaded_circuits || []).map(c => `
      <div class="p-3 rounded-lg bg-amber-500/10 border border-amber-500/30 flex items-center justify-between text-xs">
        <div>
          <div class="font-bold text-amber-200">${c.name}</div>
          <div class="text-[11px] text-slate-400 mono">${c.line_id}</div>
        </div>
        <div class="text-right">
          <div class="font-bold text-amber-400 mono">${c.loading_pct}% Loading</div>
          <span class="text-[10px] text-slate-300 mono">${c.thermal_headroom_mva} MVA Headroom</span>
        </div>
      </div>
    `).join('') || '<div class="p-3 text-xs text-emerald-400 bg-emerald-500/10 rounded-lg border border-emerald-500/20">All parallel circuits within safe thermal operating limits (&lt;80%).</div>';

    this.resultsContainer.innerHTML = `
      <div class="space-y-4 animate-fadeIn">
        <div class="p-4 rounded-xl bg-slate-900 border border-slate-800 space-y-3">
          <div class="flex items-center justify-between">
            <span class="text-xs font-semibold text-slate-400 uppercase tracking-wider">Topological Connectivity</span>
            <span class="px-2.5 py-1 rounded text-xs font-bold mono ${res.grid_remains_synchronous ? 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/30' : 'bg-rose-500/20 text-rose-300 border border-rose-500/40'}">
              ${res.grid_remains_synchronous ? 'SYNCHRONOUS (1 COMPONENT)' : 'ISLANDING DETECTED'}
            </span>
          </div>
          <div class="grid grid-cols-2 gap-3 text-xs mono">
            <div class="p-2.5 rounded bg-slate-950 border border-slate-800/80">
              <span class="text-slate-400 block text-[10px]">Total Islands Formed</span>
              <span class="text-white font-bold text-base">${res.islands_count} Island(s)</span>
            </div>
            <div class="p-2.5 rounded bg-slate-950 border border-slate-800/80">
              <span class="text-slate-400 block text-[10px]">Estimated Frequency Dev</span>
              <span class="text-amber-400 font-bold text-base">${res.frequency_impact_hz !== null && res.frequency_impact_hz !== undefined ? `${res.frequency_impact_hz} Hz` : 'N/A (AC solver pending)'}</span>
            </div>
          </div>
        </div>

        <div>
          <h4 class="text-xs font-bold uppercase tracking-wider text-slate-400 mb-2">Parallel Branch Loading Shifts</h4>
          <div class="space-y-2">
            ${overloadedHtml}
          </div>
        </div>

        <div class="p-3.5 rounded-lg bg-sky-500/10 border border-sky-500/30 text-xs text-sky-200 leading-relaxed font-sans">
          <b class="text-sky-300 block mb-1">Dispatcher Operational Advisory:</b>
          ${res.advisory}
        </div>
      </div>
    `;
  }
}

