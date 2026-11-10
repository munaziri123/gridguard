/**
 * Sidebar Navigation & View Switcher Component
 * Coordinates screen routing, active button indicators, and keyboard shortcuts.
 */

export class NavigationComponent {
  constructor(onTabChange) {
    this.onTabChange = onTabChange;
    this.tabs = ['overview', 'map-view', 'assets', 'alarms', 'audit'];
    this.currentTab = 'overview';

    this.alarmBadgeEl = document.getElementById('badge-alarm-count');
    this.init();
  }

  init() {
    this.tabs.forEach(tabId => {
      const btn = document.getElementById(`tab-btn-${tabId}`);
      if (btn) {
        btn.addEventListener('click', () => this.switchTab(tabId));
      }
    });

    // Keyboard navigation: 1-5 keys switch views directly
    window.addEventListener('keydown', (e) => {
      if (e.target.tagName === 'INPUT' || e.target.tagName === 'TEXTAREA') return;
      const keyMap = {
        '1': 'overview',
        '2': 'map-view',
        '3': 'assets',
        '4': 'alarms',
        '5': 'audit',
      };
      if (keyMap[e.key]) {
        this.switchTab(keyMap[e.key]);
      }
    });
  }

  switchTab(tabId) {
    if (!this.tabs.includes(tabId)) return;
    this.currentTab = tabId;

    this.tabs.forEach(t => {
      const viewEl = document.getElementById(`view-${t}`);
      const btn = document.getElementById(`tab-btn-${t}`);
      if (viewEl) {
        if (t === tabId) {
          viewEl.classList.remove('hidden');
          viewEl.classList.add('flex');
        } else {
          viewEl.classList.add('hidden');
          viewEl.classList.remove('flex');
        }
      }
      if (btn) {
        if (t === tabId) {
          btn.classList.add('bg-slate-800', 'text-white', 'border-l-2', 'border-emerald-400');
          btn.classList.remove('text-slate-400', 'hover:bg-slate-800/60');
        } else {
          btn.classList.remove('bg-slate-800', 'text-white', 'border-l-2', 'border-emerald-400');
          btn.classList.add('text-slate-400', 'hover:bg-slate-800/60');
        }
      }
    });

    if (this.onTabChange) {
      this.onTabChange(tabId);
    }
  }

  updateAlarmCount(count) {
    if (!this.alarmBadgeEl) return;
    this.alarmBadgeEl.textContent = count;
    if (count > 0) {
      this.alarmBadgeEl.className = 'text-xs px-2 py-0.5 rounded-full bg-rose-500/20 text-rose-300 font-bold mono animate-pulse';
    } else {
      this.alarmBadgeEl.className = 'text-xs px-2 py-0.5 rounded-full bg-slate-800 text-slate-400 font-bold mono';
    }
  }
}

