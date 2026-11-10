/**
 * Screen 4: SCADA Protection Alarms & Event Disturbance Console Component
 * Displays correlated disturbance groups, deterministic evidence clusters, and alarm acknowledgements.
 */

export class AlarmsComponent {
  constructor(containerId, badgeCountId, onAcknowledge) {
    this.container = document.getElementById(containerId);
    this.badgeCount = document.getElementById(badgeCountId);
    this.onAcknowledge = onAcknowledge;

    this.currentSeverity = 'ALL';
    this.alarmsData = [];
    this.correlatedGroups = [];

    this.setupFilters();
  }

  setupFilters() {
    const filters = [
      { id: 'btn-alarm-filter-all', severity: 'ALL' },
      { id: 'btn-alarm-filter-critical', severity: 'CRITICAL' },
      { id: 'btn-alarm-filter-warning', severity: 'WARNING' },
      { id: 'btn-alarm-filter-advisory', severity: 'ADVISORY' },
    ];

    filters.forEach(f => {
      const btn = document.getElementById(f.id);
      if (btn) {
        btn.addEventListener('click', () => {
          this.currentSeverity = f.severity;
          filters.forEach(other => {
            const ob = document.getElementById(other.id);
            if (ob) {
              if (other.severity === f.severity) {
                ob.classList.add('bg-amber-500/20', 'text-amber-300', 'border-amber-500/50');
                ob.classList.remove('bg-slate-800', 'text-slate-400');
              } else {
                ob.classList.remove('bg-amber-500/20', 'text-amber-300', 'border-amber-500/50');
                ob.classList.add('bg-slate-800', 'text-slate-400');
              }
            }
          });
          this.renderList();
        });
      }
    });
  }

  render(alarmsResponse) {
    if (!alarmsResponse) return;
    this.correlatedGroups = alarmsResponse.correlated_groups || [];
    this.alarmsData = alarmsResponse.alarms || [];

    if (this.badgeCount) {
      const unackCount = this.alarmsData.filter(a => a.status === 'UNACKNOWLEDGED').length;
      this.badgeCount.textContent = unackCount;
    }

    this.renderList();
  }

  renderList() {
    if (!this.container) return;

    const filtered = this.alarmsData.filter(a => {
      if (this.currentSeverity !== 'ALL' && a.severity !== this.currentSeverity) return false;
      return true;
    });

    // 1. Correlated Disturbance Cluster Summary
    const clusterHtml = this.correlatedGroups.map(group => `
      <div class="p-4 rounded-xl border border-amber-500/40 bg-amber-500/5 mb-4">
        <div class="flex items-center justify-between mb-2">
          <div class="flex items-center gap-2">
            <span class="h-2 w-2 rounded-full bg-amber-400 animate-ping"></span>
            <span class="text-xs font-bold uppercase tracking-wider text-amber-300">
              Correlated Disturbance Group: ${group.group_id}
            </span>
          </div>
          <span class="text-xs font-semibold px-2.5 py-0.5 rounded bg-amber-500/20 text-amber-300 mono">
            ${group.event_ids.length} Linked Events (${group.window_seconds}s Window)
          </span>
        </div>
        <p class="text-xs text-slate-300 leading-relaxed">
          Deterministic correlation engine detected temporal and topological co-occurrence across Kigali Ring.
        </p>
        <div class="mt-3 flex items-center justify-between text-[11px] pt-2 border-t border-amber-500/20 text-slate-400">
          <span class="mono">Linked IDs: ${group.event_ids.join(', ')}</span>
          <span class="text-amber-400 font-semibold">
            ${group.root_cause === null ? '[SAFETY POLICY] Root Cause Un-inferred' : group.root_cause}
          </span>
        </div>
      </div>
    `).join('');

    // 2. Individual Alarms List
    const alarmsHtml = filtered.map(a => `
      <div class="p-4 rounded-xl bg-slate-900/80 border ${this.getSeverityBorderClass(a.severity)} hover:border-slate-600 transition space-y-3">
        <div class="flex items-center justify-between">
          <div class="flex items-center gap-3">
            <span class="px-2 py-0.5 rounded text-[11px] font-bold mono ${this.getSeverityBadgeClass(a.severity)}">
              ${a.severity}
            </span>
            <span class="text-sm font-bold text-white">${a.substation}</span>
            <span class="text-xs text-slate-400 mono">${a.timestamp}</span>
          </div>
          <div class="flex items-center gap-2">
            <span class="text-xs mono text-slate-400">${a.source}</span>
            <span class="px-2 py-0.5 rounded text-[10px] font-bold mono ${a.status === 'ACKNOWLEDGED' ? 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/20' : 'bg-rose-500/20 text-rose-300 border border-rose-500/40 animate-pulse'}">
              ${a.status}
            </span>
          </div>
        </div>

        <p class="text-xs text-slate-300 font-mono">
          ${a.description}
        </p>

        <div class="flex items-center justify-between pt-2 border-t border-slate-800/80 text-[11px]">
          <span class="text-slate-400 mono">Evidence Token: <code class="bg-slate-800 px-1.5 py-0.5 rounded text-sky-300">${a.evidence_id}</code></span>
          <div class="flex items-center gap-2">
            ${a.status === 'UNACKNOWLEDGED' ? `
              <button class="btn-ack-alarm px-3 py-1 rounded bg-amber-500/20 hover:bg-amber-500/30 text-amber-300 hover:text-amber-200 border border-amber-500/40 font-semibold text-xs transition" data-alarm-id="${a.alarm_id}">
                Acknowledge Alarm
              </button>
            ` : `
              <span class="text-emerald-400 text-xs font-semibold flex items-center gap-1">
                <svg class="h-3.5 w-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7"/></svg>
                Audited in Ledger
              </span>
            `}
          </div>
        </div>
      </div>
    `).join('');

    this.container.innerHTML = `
      ${clusterHtml}
      <div class="space-y-3">
        ${alarmsHtml || '<div class="p-6 text-center text-slate-500 text-xs">No active alarms in this category.</div>'}
      </div>
    `;

    // Attach click listeners to Acknowledge buttons
    this.container.querySelectorAll('.btn-ack-alarm').forEach(btn => {
      btn.addEventListener('click', (e) => {
        const alarmId = e.currentTarget.getAttribute('data-alarm-id');
        if (this.onAcknowledge && alarmId) {
          this.onAcknowledge(alarmId);
        }
      });
    });
  }

  getSeverityBorderClass(sev) {
    switch (sev) {
      case 'CRITICAL': return 'border-rose-500/50';
      case 'WARNING': return 'border-amber-500/40';
      case 'ADVISORY': return 'border-sky-500/30';
      default: return 'border-slate-800';
    }
  }

  getSeverityBadgeClass(sev) {
    switch (sev) {
      case 'CRITICAL': return 'bg-rose-500/20 text-rose-300 border border-rose-500/40';
      case 'WARNING': return 'bg-amber-500/20 text-amber-300 border border-amber-500/40';
      case 'ADVISORY': return 'bg-sky-500/20 text-sky-300 border border-sky-500/40';
      default: return 'bg-slate-800 text-slate-300';
    }
  }
}
