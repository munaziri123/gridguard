/**
 * Diurnal Load & Telemetry Chart Component (Chart.js)
 * Visualizes 24-hour calibrated SCADA telemetry with multi-range and signal toggles.
 */

export class TelemetryChartComponent {
  constructor(canvasId, onRangeChange) {
    this.canvasId = canvasId;
    this.chart = null;
    this.currentWindow = '24h';
    this.onRangeChange = onRangeChange;

    this.visibleSignals = {
      mw: true,
      freq: true,
      mvar: false,
      benchmark: true,
    };

    this.setupControls();
  }

  setupControls() {
    // Window range buttons (1h, 6h, 12h, 24h)
    const ranges = ['1h', '6h', '12h', '24h'];
    ranges.forEach(r => {
      const btn = document.getElementById(`btn-chart-range-${r}`);
      if (btn) {
        btn.addEventListener('click', () => {
          this.setWindow(r);
        });
      }
    });

    // Signal toggles
    const toggles = [
      { id: 'btn-chart-toggle-mw', key: 'mw' },
      { id: 'btn-chart-toggle-freq', key: 'freq' },
      { id: 'btn-chart-toggle-mvar', key: 'mvar' },
      { id: 'btn-chart-toggle-benchmark', key: 'benchmark' },
    ];

    toggles.forEach(t => {
      const btn = document.getElementById(t.id);
      if (btn) {
        btn.addEventListener('click', () => {
          this.visibleSignals[t.key] = !this.visibleSignals[t.key];
          this.updateButtonState(btn, this.visibleSignals[t.key]);
          if (this.chart) {
            this.chart.update();
          }
        });
      }
    });
  }

  updateButtonState(btn, isActive) {
    if (isActive) {
      btn.classList.add('bg-slate-700', 'text-white');
      btn.classList.remove('bg-slate-900', 'text-slate-400');
    } else {
      btn.classList.remove('bg-slate-700', 'text-white');
      btn.classList.add('bg-slate-900', 'text-slate-400');
    }
  }

  setWindow(range) {
    this.currentWindow = range;
    const ranges = ['1h', '6h', '12h', '24h'];
    ranges.forEach(r => {
      const btn = document.getElementById(`btn-chart-range-${r}`);
      if (btn) {
        if (r === range) {
          btn.classList.add('bg-sky-500/20', 'text-sky-300', 'border-sky-500/50');
          btn.classList.remove('bg-slate-800', 'text-slate-400');
        } else {
          btn.classList.remove('bg-sky-500/20', 'text-sky-300', 'border-sky-500/50');
          btn.classList.add('bg-slate-800', 'text-slate-400');
        }
      }
    });

    if (this.onRangeChange) {
      this.onRangeChange(range);
    }
  }

  init() {
    const canvas = document.getElementById(this.canvasId);
    if (!canvas) return;

    const ctx = canvas.getContext('2d');
    this.chart = new Chart(ctx, {
      type: 'line',
      data: {
        labels: [],
        datasets: [
          {
            label: 'Active Power (MW)',
            data: [],
            borderColor: '#38bdf8',
            backgroundColor: 'rgba(56, 189, 248, 0.08)',
            borderWidth: 2.2,
            tension: 0.3,
            fill: true,
            yAxisID: 'yMW',
            hidden: !this.visibleSignals.mw,
            pointRadius: 0,
            pointHoverRadius: 4,
          },
          {
            label: 'Grid Frequency (Hz)',
            data: [],
            borderColor: '#34d399',
            backgroundColor: 'transparent',
            borderWidth: 2,
            borderDash: [4, 4],
            tension: 0.2,
            yAxisID: 'yHz',
            hidden: !this.visibleSignals.freq,
            pointRadius: 0,
            pointHoverRadius: 4,
          },
          {
            label: 'Reactive Power (MVAR)',
            data: [],
            borderColor: '#fbbf24',
            backgroundColor: 'transparent',
            borderWidth: 1.8,
            tension: 0.3,
            yAxisID: 'yMW',
            hidden: !this.visibleSignals.mvar,
            pointRadius: 0,
            pointHoverRadius: 4,
          },
          {
            label: 'RURA 24h Benchmark (MW)',
            data: [],
            borderColor: '#64748b',
            backgroundColor: 'transparent',
            borderWidth: 1.5,
            borderDash: [2, 3],
            tension: 0.1,
            yAxisID: 'yMW',
            hidden: !this.visibleSignals.benchmark,
            pointRadius: 0,
            pointHoverRadius: 3,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: {
          mode: 'index',
          intersect: false,
        },
        plugins: {
          legend: { display: false },
          tooltip: {
            backgroundColor: '#0f172a',
            borderColor: '#334155',
            borderWidth: 1,
            titleFont: { family: 'JetBrains Mono', size: 12 },
            bodyFont: { family: 'JetBrains Mono', size: 11 },
            padding: 10,
          },
        },
        scales: {
          x: {
            grid: { color: 'rgba(51, 65, 85, 0.25)' },
            ticks: {
              color: '#94a3b8',
              font: { family: 'JetBrains Mono', size: 10 },
              maxTicksLimit: 12,
            },
          },
          yMW: {
            type: 'linear',
            position: 'left',
            grid: { color: 'rgba(51, 65, 85, 0.25)' },
            ticks: {
              color: '#38bdf8',
              font: { family: 'JetBrains Mono', size: 10 },
              callback: val => `${val} MW`,
            },
            suggestedMin: 180,
            suggestedMax: 245,
          },
          yHz: {
            type: 'linear',
            position: 'right',
            grid: { drawOnChartArea: false },
            ticks: {
              color: '#34d399',
              font: { family: 'JetBrains Mono', size: 10 },
              callback: val => `${val.toFixed(2)} Hz`,
            },
            suggestedMin: 49.85,
            suggestedMax: 50.15,
          },
        },
      },
    });
  }

  render(telemetrySeries) {
    if (!telemetrySeries || telemetrySeries.length === 0) return;
    if (!this.chart) this.init();

    this.chart.data.labels = telemetrySeries.map(p => p.time);
    this.chart.data.datasets[0].data = telemetrySeries.map(p => p.mw);
    this.chart.data.datasets[1].data = telemetrySeries.map(p => p.freq);
    this.chart.data.datasets[2].data = telemetrySeries.map(p => p.mvar || p.mw * 0.28);
    this.chart.data.datasets[3].data = telemetrySeries.map(p => p.benchmark_mw || p.mw);

    this.chart.data.datasets[0].hidden = !this.visibleSignals.mw;
    this.chart.data.datasets[1].hidden = !this.visibleSignals.freq;
    this.chart.data.datasets[2].hidden = !this.visibleSignals.mvar;
    this.chart.data.datasets[3].hidden = !this.visibleSignals.benchmark;

    this.chart.update('none');
  }
}
