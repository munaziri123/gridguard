/**
 * Screen 3: Asset Inventory & Equipment Explorer Component
 * Renders full Stage 2 physical grid asset catalog with live search and multi-kind filtering.
 */

export class AssetExplorerComponent {
  constructor(tableBodyId, countBadgeId, onInspectAsset) {
    this.tableBody = document.getElementById(tableBodyId);
    this.countBadge = document.getElementById(countBadgeId);
    this.searchInput = document.getElementById('input-asset-search');
    this.onInspectAsset = onInspectAsset;

    this.currentKind = 'ALL';
    this.currentVoltage = 'ALL';
    this.searchQuery = '';
    this.assetsData = [];

    this.setupListeners();
  }

  setupListeners() {
    if (this.searchInput) {
      this.searchInput.addEventListener('input', (e) => {
        this.searchQuery = e.target.value.toLowerCase().trim();
        this.applyFilters();
      });
    }

    // Kind filter pills
    const kinds = [
      { id: 'btn-asset-filter-all', kind: 'ALL' },
      { id: 'btn-asset-filter-sub', kind: 'substation' },
      { id: 'btn-asset-filter-line', kind: 'transmission_line' },
      { id: 'btn-asset-filter-trafo', kind: 'transformer' },
      { id: 'btn-asset-filter-bus', kind: 'bus' },
      { id: 'btn-asset-filter-breaker', kind: 'breaker' },
      { id: 'btn-asset-filter-feeder', kind: 'feeder' },
      { id: 'btn-asset-filter-gen', kind: 'renewable_generator' },
    ];

    kinds.forEach(k => {
      const btn = document.getElementById(k.id);
      if (btn) {
        btn.addEventListener('click', () => {
          this.currentKind = k.kind;
          kinds.forEach(other => {
            const ob = document.getElementById(other.id);
            if (ob) {
              if (other.kind === k.kind) {
                ob.classList.add('bg-emerald-500/20', 'text-emerald-300', 'border-emerald-500/50');
                ob.classList.remove('bg-slate-800', 'text-slate-400');
              } else {
                ob.classList.remove('bg-emerald-500/20', 'text-emerald-300', 'border-emerald-500/50');
                ob.classList.add('bg-slate-800', 'text-slate-400');
              }
            }
          });
          this.applyFilters();
        });
      }
    });
  }

  render(assetsResponse) {
    if (!assetsResponse || !assetsResponse.assets) return;
    this.assetsData = assetsResponse.assets;
    this.applyFilters();
  }

  applyFilters() {
    if (!this.tableBody) return;

    const filtered = this.assetsData.filter(a => {
      // Kind filter
      if (this.currentKind !== 'ALL') {
        if (this.currentKind === 'renewable_generator') {
          if (a.kind !== 'renewable_generator' && a.kind !== 'generator') return false;
        } else if (a.kind !== this.currentKind) {
          return false;
        }
      }

      // Search query
      if (this.searchQuery) {
        const matchesId = a.asset_id.toLowerCase().includes(this.searchQuery);
        const matchesName = a.name.toLowerCase().includes(this.searchQuery);
        const matchesSub = (a.substation_id || '').toLowerCase().includes(this.searchQuery);
        if (!matchesId && !matchesName && !matchesSub) return false;
      }

      return true;
    });

    if (this.countBadge) {
      this.countBadge.textContent = `${filtered.length} Assets`;
    }

    if (filtered.length === 0) {
      this.tableBody.innerHTML = `
        <tr>
          <td colspan="7" class="p-8 text-center text-slate-500">
            No assets match current search criteria.
          </td>
        </tr>
      `;
      return;
    }

    this.tableBody.innerHTML = filtered.map(a => `
      <tr class="hover:bg-slate-800/40 transition">
        <td class="p-3 mono font-semibold text-slate-200">${a.asset_id}</td>
        <td class="p-3 text-slate-300 font-medium">${a.name}</td>
        <td class="p-3">
          <span class="px-2 py-0.5 rounded text-[11px] font-semibold mono uppercase ${this.getKindBadgeClass(a.kind)}">
            ${a.kind.replace('_', ' ')}
          </span>
        </td>
        <td class="p-3 mono text-slate-400 text-xs">${a.substation_id || 'SYSTEM BULK'}</td>
        <td class="p-3 mono text-sky-400 font-medium">${a.voltage}</td>
        <td class="p-3 mono text-amber-300 font-medium">${a.rating}</td>
        <td class="p-3">
          <div class="flex items-center gap-2">
            <span class="px-2 py-0.5 rounded text-[10px] font-bold ${a.status === 'in_service' ? 'bg-emerald-500/10 text-emerald-400' : 'bg-rose-500/10 text-rose-400'}">
              ${a.status.toUpperCase()}
            </span>
            <button class="btn-inspect-asset px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-300 hover:text-white text-xs font-medium transition" data-sub-id="${a.substation_id || a.asset_id}">
              Inspect
            </button>
          </div>
        </td>
      </tr>
    `).join('');

    // Attach inspect click handlers
    this.tableBody.querySelectorAll('.btn-inspect-asset').forEach(btn => {
      btn.addEventListener('click', (e) => {
        const subId = e.currentTarget.getAttribute('data-sub-id');
        if (this.onInspectAsset && subId) {
          this.onInspectAsset(subId);
        }
      });
    });
  }

  getKindBadgeClass(kind) {
    switch (kind) {
      case 'substation': return 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/30';
      case 'transmission_line': return 'bg-sky-500/10 text-sky-400 border border-sky-500/30';
      case 'transformer': return 'bg-amber-500/10 text-amber-400 border border-amber-500/30';
      case 'bus': return 'bg-indigo-500/10 text-indigo-400 border border-indigo-500/30';
      case 'breaker': return 'bg-rose-500/10 text-rose-400 border border-rose-500/30';
      case 'feeder': return 'bg-teal-500/10 text-teal-400 border border-teal-500/30';
      case 'renewable_generator':
      case 'generator': return 'bg-purple-500/10 text-purple-400 border border-purple-500/30';
      default: return 'bg-slate-800 text-slate-400';
    }
  }
}

