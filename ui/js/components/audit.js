/**
 * Screen 5: Cryptographic Audit Ledger & Data Quality Console Component
 * Renders tamper-evident SHA-256 hash chains, on-demand verification, and data export.
 */

export class AuditTableComponent {
  constructor(tableBodyId, badgeVerifyId, onTriggerVerify) {
    this.tableBody = document.getElementById(tableBodyId);
    this.badgeVerify = document.getElementById(badgeVerifyId);
    this.onTriggerVerify = onTriggerVerify;

    this.btnVerifyNow = document.getElementById('btn-audit-verify-now');
    this.btnExportJson = document.getElementById('btn-audit-export-json');
    this.btnExportCsv = document.getElementById('btn-audit-export-csv');

    this.cachedAuditData = null;
    this.setupActions();
  }

  setupActions() {
    if (this.btnVerifyNow) {
      this.btnVerifyNow.addEventListener('click', async () => {
        if (this.badgeVerify) {
          this.badgeVerify.textContent = 'RUNNING SHA-256 CRYPTOGRAPHIC PROOF...';
          this.badgeVerify.className = 'text-xs mono px-3 py-1.5 rounded-lg bg-sky-500/10 text-sky-400 border border-sky-500/30 font-bold animate-pulse';
        }
        if (this.onTriggerVerify) {
          const res = await this.onTriggerVerify();
          this.displayVerificationResult(res);
        }
      });
    }

    if (this.btnExportJson) {
      this.btnExportJson.addEventListener('click', () => {
        if (!this.cachedAuditData) return;
        const blob = new Blob([JSON.stringify(this.cachedAuditData, null, 2)], { type: 'application/json' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `gridguard_audit_ledger_${Date.now()}.json`;
        a.click();
        URL.revokeObjectURL(url);
      });
    }

    if (this.btnExportCsv) {
      this.btnExportCsv.addEventListener('click', () => {
        window.open('/api/telemetry/diurnal?window=24h', '_blank');
      });
    }
  }

  displayVerificationResult(res) {
    if (!this.badgeVerify || !res) return;
    if (res.verified) {
      this.badgeVerify.innerHTML = `
        <span class="flex items-center gap-1.5">
          <svg class="h-3.5 w-3.5 text-emerald-400" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7"/></svg>
          SHA-256 HASH-CHAIN VERIFIED (${res.total_events} BLOCKS)
        </span>
      `;
      this.badgeVerify.className = 'text-xs mono px-3 py-1.5 rounded-lg bg-emerald-500/10 text-emerald-400 border border-emerald-500/30 font-bold';
    } else {
      this.badgeVerify.textContent = 'HASH CHAIN INTEGRITY BREACH DETECTED!';
      this.badgeVerify.className = 'text-xs mono px-3 py-1.5 rounded-lg bg-rose-500/20 text-rose-300 border border-rose-500/50 font-bold animate-pulse';
    }
  }

  render(auditResponse) {
    if (!auditResponse || !auditResponse.events) return;
    this.cachedAuditData = auditResponse;

    if (this.badgeVerify && !this.btnVerifyNow) {
      if (auditResponse.chain_verified) {
        this.badgeVerify.textContent = 'SHA-256 VERIFIED';
        this.badgeVerify.className = 'text-xs mono px-3 py-1.5 rounded-lg bg-emerald-500/10 text-emerald-400 border border-emerald-500/30 font-bold';
      } else {
        this.badgeVerify.textContent = 'CHAIN TAMPER DETECTED';
        this.badgeVerify.className = 'text-xs mono px-3 py-1.5 rounded-lg bg-rose-500/20 text-rose-300 border border-rose-500/40 font-bold';
      }
    }

    const totalEventsEl = document.getElementById('audit-total-events-badge');
    if (totalEventsEl && auditResponse.total_events !== undefined) {
      totalEventsEl.textContent = `${auditResponse.total_events} Records`;
    }

    if (!this.tableBody) return;

    this.tableBody.innerHTML = auditResponse.events.map(ev => `
      <tr class="hover:bg-slate-800/40 transition">
        <td class="p-3 font-bold text-sky-400">#${ev.sequence}</td>
        <td class="p-3">
          <span class="px-2 py-0.5 rounded text-[11px] font-semibold bg-slate-800 text-slate-300 border border-slate-700">
            ${ev.event_type}
          </span>
        </td>
        <td class="p-3 text-slate-400">${ev.actor_id}</td>
        <td class="p-3 text-slate-400 text-[11px]">${ev.correlation_id || '--'}</td>
        <td class="p-3">
          <span class="text-emerald-400 bg-emerald-950/40 px-1.5 py-0.5 rounded border border-emerald-500/20 text-[11px]">
            ${ev.event_hash}
          </span>
        </td>
        <td class="p-3 text-slate-500 text-[11px]">${ev.previous_hash}</td>
        <td class="p-3 text-slate-400 text-[10px]">${ev.occurred_at ? ev.occurred_at.substring(11, 19) : '--'}</td>
      </tr>
    `).join('');
  }
}
