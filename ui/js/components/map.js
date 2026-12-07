/**
 * Offline grid network map (pure SVG).
 *
 * No map tiles, no API keys, no CDN: it works on an air-gapped control-room
 * network. Positions come from asset coordinates, so this is a network
 * schematic, not a survey-grade map. Following ISA-101, normal equipment is
 * neutral; colour appears only for abnormal (not in service) assets.
 *
 * Public interface (unchanged from the Leaflet version):
 *   new GridMapComponent(containerId, onSelectSubstation)
 *   init(), render(topology), flyToSubstation(id), resize()
 */

const NS = 'http://www.w3.org/2000/svg';
const KM_PER_DEG_LAT = 110.57;
const KM_PER_DEG_LNG = 111.32;
const NICE_KM = [0.5, 1, 2, 5, 10, 20, 50, 100];
const NODE_PX = 7;
const FALLBACK_ABNORMAL = '#ff8c00';

const PRESETS = [
  { id: 'btn-map-preset-national', center: [-1.94, 30.0], zoom: 9 },
  { id: 'btn-map-preset-kigali', center: [-1.93, 30.06], zoom: 12 },
  { id: 'btn-map-preset-kivu', center: [-2.05, 29.35], zoom: 11 },
  { id: 'btn-map-preset-north', center: [-1.78, 30.06], zoom: 11 },
  { id: 'btn-map-preset-east', center: [-1.95, 30.43], zoom: 12 },
];
const LAYERS = [
  { id: 'btn-layer-all', filter: 'ALL' },
  { id: 'btn-layer-110', filter: '110kV' },
  { id: 'btn-layer-220', filter: '220kV' },
];

const CSS = `
.gg-map{position:relative;background:#0b1220;touch-action:none;user-select:none;overflow:hidden}
.gg-map svg{width:100%;height:100%;display:block;cursor:grab}
.gg-map svg.gg-panning{cursor:grabbing}
.gg-map [data-node]{cursor:pointer;outline:none}
.gg-map [data-node]:focus-visible .gg-ring{stroke:#38bdf8;stroke-width:3}
.gg-map .gg-label{fill:#e2e8f0;font-family:Inter,system-ui,sans-serif;font-weight:600;paint-order:stroke;stroke:#0b1220;stroke-width:3px;pointer-events:none}
.gg-map .gg-ui{position:absolute;font:500 11px Inter,system-ui,sans-serif;color:#cbd5e1;background:rgba(11,18,32,.92);border:1px solid #1e293b;border-radius:6px;padding:8px 10px}
.gg-map .gg-legend{top:10px;left:10px;line-height:1.7}
.gg-map .gg-legend i{display:inline-block;width:22px;margin-right:8px;vertical-align:middle;border-top:3px solid #cbd5e1}
.gg-map .gg-tip{pointer-events:none;display:none;z-index:5;max-width:260px}
.gg-map .gg-ctl{right:10px;bottom:10px;display:flex;flex-direction:column;gap:4px;padding:4px;background:none;border:0}
.gg-map .gg-ctl button{width:32px;height:32px;border-radius:6px;border:1px solid #334155;background:#0f172a;color:#e2e8f0;font-size:16px;cursor:pointer}
.gg-map .gg-ctl button:hover{background:#1e293b}
.gg-map .gg-scale{left:10px;bottom:10px}
.gg-map .gg-scale div{height:6px;border:1px solid #94a3b8;border-top:0;margin-bottom:3px}
`;

function svgEl(name, attrs, parent) {
  const node = document.createElementNS(NS, name);
  for (const [key, value] of Object.entries(attrs || {})) node.setAttribute(key, value);
  if (parent) parent.appendChild(node);
  return node;
}

function htmlEl(tag, className, text, parent) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  if (parent) parent.appendChild(node);
  return node;
}

function shortName(sub) {
  const base = String(sub.id || sub.name || '').replace(/^sub-/, '').replace(/-/g, ' ');
  return base.replace(/\b\w/g, (c) => c.toUpperCase());
}

export class GridMapComponent {
  constructor(containerId, onSelectSubstation) {
    this.containerId = containerId;
    this.onSelectSubstation = onSelectSubstation;
    this.container = null;
    this.svg = null;
    this.topology = null;
    this.filterVoltage = 'ALL';
    this.selectedId = null;
    this.view = null; // { cx, cy, w } in km
    this.fit = null;
    this.origin = null;
    this.nodes = [];
    this.setupButtons();
  }

  setupButtons() {
    for (const preset of PRESETS) {
      const btn = document.getElementById(preset.id);
      if (btn) btn.addEventListener('click', () => this.flyTo(preset.center, preset.zoom));
    }
    for (const layer of LAYERS) {
      const btn = document.getElementById(layer.id);
      if (!btn) continue;
      btn.addEventListener('click', () => {
        this.filterVoltage = layer.filter;
        for (const other of LAYERS) {
          const ob = document.getElementById(other.id);
          if (!ob) continue;
          const active = other.filter === layer.filter;
          ob.classList.toggle('bg-sky-500/20', active);
          ob.classList.toggle('text-sky-300', active);
          ob.classList.toggle('border-sky-500/50', active);
          ob.classList.toggle('bg-slate-800', !active);
          ob.classList.toggle('text-slate-400', !active);
          ob.setAttribute('aria-pressed', String(active));
        }
        if (this.topology) this.render(this.topology);
      });
    }
  }

  init() {
    if (this.svg) return;
    this.container = document.getElementById(this.containerId);
    if (!this.container) return;

    if (!document.getElementById('gg-map-style')) {
      const style = htmlEl('style', '', CSS, document.head);
      style.id = 'gg-map-style';
    }
    this.container.classList.add('gg-map');
    this.svg = svgEl('svg', { role: 'img', 'aria-label': 'Rwanda transmission network schematic' });
    this.layerLines = svgEl('g', {}, this.svg);
    this.layerNodes = svgEl('g', {}, this.svg);
    this.layerLabels = svgEl('g', {}, this.svg);
    this.container.appendChild(this.svg);

    this.legend = htmlEl('div', 'gg-ui gg-legend', undefined, this.container);
    this.tip = htmlEl('div', 'gg-ui gg-tip', undefined, this.container);
    this.scale = htmlEl('div', 'gg-ui gg-scale', undefined, this.container);
    const ctl = htmlEl('div', 'gg-ui gg-ctl', undefined, this.container);
    for (const [label, aria, action] of [
      ['+', 'Zoom in', () => this.zoomBy(0.7)],
      ['\u2212', 'Zoom out', () => this.zoomBy(1.4)],
      ['\u2316', 'Reset view', () => this.reset()],
    ]) {
      const b = htmlEl('button', '', label, ctl);
      b.type = 'button';
      b.setAttribute('aria-label', aria);
      b.addEventListener('click', action);
    }

    this.bindPanZoom();
    if (typeof ResizeObserver !== 'undefined') {
      new ResizeObserver(() => this.applyView()).observe(this.container);
    }
  }

  bindPanZoom() {
    let drag = null;
    this.svg.addEventListener('pointerdown', (e) => {
      if (e.target.closest('[data-node]')) return;
      drag = { x: e.clientX, y: e.clientY };
      this.svg.setPointerCapture(e.pointerId);
      this.svg.classList.add('gg-panning');
    });
    this.svg.addEventListener('pointermove', (e) => {
      if (!drag || !this.view) return;
      const kmPerPx = this.view.w / this.container.getBoundingClientRect().width;
      this.view.cx -= (e.clientX - drag.x) * kmPerPx;
      this.view.cy -= (e.clientY - drag.y) * kmPerPx;
      drag = { x: e.clientX, y: e.clientY };
      this.applyView();
    });
    const end = () => {
      drag = null;
      this.svg.classList.remove('gg-panning');
    };
    this.svg.addEventListener('pointerup', end);
    this.svg.addEventListener('pointercancel', end);
    this.svg.addEventListener(
      'wheel',
      (e) => {
        e.preventDefault();
        this.zoomBy(e.deltaY < 0 ? 0.8 : 1.25, e.clientX, e.clientY);
      },
      { passive: false },
    );
  }

  project(lat, lng) {
    const { lat0, lng0 } = this.origin;
    const x = (lng - lng0) * KM_PER_DEG_LNG * Math.cos((lat0 * Math.PI) / 180);
    return { x, y: -(lat - lat0) * KM_PER_DEG_LAT };
  }

  render(topology) {
    if (!this.svg) this.init();
    if (!this.svg || !topology) return;
    this.topology = topology;

    const located = (topology.substations || []).filter(
      (s) => Number.isFinite(s.lat) && Number.isFinite(s.lng),
    );
    const missing = (topology.substations || []).length - located.length;
    if (!this.origin && located.length) {
      const lats = located.map((s) => s.lat);
      const lngs = located.map((s) => s.lng);
      this.origin = {
        lat0: (Math.min(...lats) + Math.max(...lats)) / 2,
        lng0: (Math.min(...lngs) + Math.max(...lngs)) / 2,
      };
    }
    if (!this.origin) return;

    this.layerLines.replaceChildren();
    this.layerNodes.replaceChildren();
    this.layerLabels.replaceChildren();
    this.nodes = [];
    const positions = new Map();
    for (const s of located) positions.set(s.id, this.project(s.lat, s.lng));

    if (!this.fit) {
      const xs = [...positions.values()].map((p) => p.x);
      const ys = [...positions.values()].map((p) => p.y);
      const w = Math.max(Math.max(...xs) - Math.min(...xs), (Math.max(...ys) - Math.min(...ys)) * 1.6, 10);
      this.fit = { cx: (Math.min(...xs) + Math.max(...xs)) / 2, cy: (Math.min(...ys) + Math.max(...ys)) / 2, w: w * 1.35 };
      this.view = { ...this.fit };
    }

    const abnormal = getComputedStyle(document.documentElement).getPropertyValue('--hmi-high').trim() || FALLBACK_ABNORMAL;
    this.abnormal = abnormal;

    for (const line of topology.lines || []) {
      const a = positions.get(line.from_sub_id);
      const b = positions.get(line.to_sub_id);
      if (!a || !b) continue;
      const is220 = line.voltage_kv >= 220;
      if ((this.filterVoltage === '110kV' && is220) || (this.filterVoltage === '220kV' && !is220)) continue;
      const out = line.status !== 'in_service';
      const path = svgEl('line', {
        x1: a.x, y1: a.y, x2: b.x, y2: b.y,
        stroke: out ? abnormal : is220 ? '#e2e8f0' : '#94a3b8',
        'stroke-width': is220 ? 4 : 2.5,
        'stroke-dasharray': out ? '8 6' : 'none',
        'stroke-linecap': 'round',
        'vector-effect': 'non-scaling-stroke',
      }, this.layerLines);
      const hit = svgEl('line', {
        x1: a.x, y1: a.y, x2: b.x, y2: b.y,
        stroke: 'transparent', 'stroke-width': 14, 'vector-effect': 'non-scaling-stroke',
      }, this.layerLines);
      const text = `${line.name} \u00b7 ${line.voltage_kv} kV \u00b7 ${line.length_km} km \u00b7 ${line.rating_mva} MVA \u00b7 ${out ? 'NOT IN SERVICE' : 'In service'}`;
      hit.addEventListener('pointerenter', (e) => this.showTip(text, e));
      hit.addEventListener('pointermove', (e) => this.showTip(text, e));
      hit.addEventListener('pointerleave', () => this.hideTip());
      path.dataset.line = line.id;
    }

    for (const sub of located) {
      const p = positions.get(sub.id);
      const out = sub.status !== 'in_service';
      const g = svgEl('g', { 'data-node': sub.id, tabindex: 0, role: 'button', 'aria-label': `${sub.name}, ${sub.voltage_kv} kV, ${out ? 'not in service' : 'in service'}` }, this.layerNodes);
      svgEl('circle', { class: 'gg-hit', cx: p.x, cy: p.y, fill: 'transparent' }, g);
      const ring = svgEl('circle', { class: 'gg-ring', cx: p.x, cy: p.y, fill: out ? this.abnormal : '#0b1220', stroke: out ? '#ffffff' : '#e2e8f0' }, g);
      ring.setAttribute('stroke-width', sub.id === this.selectedId ? 3.5 : 2);
      const label = svgEl('text', { class: 'gg-label' }, this.layerLabels);
      label.textContent = shortName(sub);
      const tip = `${sub.name} \u00b7 ${sub.voltage_kv} kV \u00b7 ${out ? 'NOT IN SERVICE' : 'In service'}`;
      g.addEventListener('pointerenter', (e) => { this.hover = sub.id; this.showTip(tip, e); this.updateLabels(); });
      g.addEventListener('pointerleave', () => { this.hover = null; this.hideTip(); this.updateLabels(); });
      const select = () => { this.selectedId = sub.id; this.render(this.topology); this.onSelectSubstation?.(sub.id); };
      g.addEventListener('click', select);
      g.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); select(); } });
      this.nodes.push({ sub, p, g, label, ring, hit: g.firstChild });
    }

    this.drawLegend(missing);
    this.applyView();
  }

  drawLegend(missing) {
    this.legend.replaceChildren();
    const rows = [['#e2e8f0', '220 kV line', 4], ['#94a3b8', '110 kV line', 2.5], [this.abnormal, 'Not in service', 3]];
    for (const [color, text, weight] of rows) {
      const row = htmlEl('div', '', undefined, this.legend);
      const swatch = htmlEl('i', '', undefined, row);
      swatch.style.borderTop = `${weight}px ${text === 'Not in service' ? 'dashed' : 'solid'} ${color}`;
      row.append(text);
    }
    htmlEl('div', '', 'Schematic from asset coordinates. No basemap.', this.legend).style.color = '#94a3b8';
    if (missing > 0) {
      htmlEl('div', '', `${missing} substation(s) have no coordinates and are not shown.`, this.legend).style.color = this.abnormal;
    }
  }

  applyView() {
    if (!this.svg || !this.view) return;
    const rect = this.container.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const h = (this.view.w * rect.height) / rect.width;
    this.svg.setAttribute('viewBox', `${this.view.cx - this.view.w / 2} ${this.view.cy - h / 2} ${this.view.w} ${h}`);
    const kmPerPx = this.view.w / rect.width;
    for (const n of this.nodes) {
      n.ring.setAttribute('r', NODE_PX * kmPerPx);
      n.hit.setAttribute('r', 16 * kmPerPx);
      n.label.setAttribute('x', n.p.x + 12 * kmPerPx);
      n.label.setAttribute('y', n.p.y + 4 * kmPerPx);
      n.label.setAttribute('font-size', 12 * kmPerPx);
      n.label.style.strokeWidth = `${3 * kmPerPx}px`;
    }
    this.kmPerPx = kmPerPx;
    this.viewBox = { x: this.view.cx - this.view.w / 2, y: this.view.cy - h / 2 };
    this.updateLabels();
    this.updateScale();
  }

  updateLabels() {
    if (!this.viewBox) return;
    const placed = [];
    const ordered = [...this.nodes].sort((a, b) => (b.sub.voltage_kv - a.sub.voltage_kv) || a.sub.id.localeCompare(b.sub.id));
    for (const n of ordered) {
      const sx = (n.p.x - this.viewBox.x) / this.kmPerPx;
      const sy = (n.p.y - this.viewBox.y) / this.kmPerPx;
      const forced = n.sub.id === this.hover || n.sub.id === this.selectedId;
      const clear = !placed.some((q) => Math.abs(q.x - sx) < 110 && Math.abs(q.y - sy) < 16);
      const show = forced || clear;
      n.label.style.display = show ? '' : 'none';
      if (show) placed.push({ x: sx, y: sy });
    }
  }

  updateScale() {
    if (!this.kmPerPx) return;
    const fits = NICE_KM.filter((km) => km / this.kmPerPx <= 140);
    const km = fits.length ? fits[fits.length - 1] : NICE_KM[0];
    this.scale.replaceChildren();
    htmlEl('div', '', undefined, this.scale).style.width = `${km / this.kmPerPx}px`;
    this.scale.append(`${km} km`);
  }

  showTip(text, event) {
    const rect = this.container.getBoundingClientRect();
    this.tip.textContent = text;
    this.tip.style.display = 'block';
    this.tip.style.left = `${Math.min(event.clientX - rect.left + 14, rect.width - 270)}px`;
    this.tip.style.top = `${Math.max(event.clientY - rect.top - 10, 4)}px`;
  }

  hideTip() {
    if (this.tip) this.tip.style.display = 'none';
  }

  zoomBy(factor, clientX, clientY) {
    if (!this.view || !this.fit) return;
    const rect = this.container.getBoundingClientRect();
    const px = clientX === undefined ? 0.5 : (clientX - rect.left) / rect.width;
    const py = clientY === undefined ? 0.5 : (clientY - rect.top) / rect.height;
    const aspect = rect.height / rect.width;
    const w = Math.min(Math.max(this.view.w * factor, 1), this.fit.w * 3);
    const wx = this.view.cx + (px - 0.5) * this.view.w;
    const wy = this.view.cy + (py - 0.5) * this.view.w * aspect;
    this.view = { cx: wx - (px - 0.5) * w, cy: wy - (py - 0.5) * w * aspect, w };
    this.applyView();
  }

  animateTo(target) {
    const from = { ...this.view };
    const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    if (reduce) { this.view = target; this.applyView(); return; }
    const start = performance.now();
    const step = (now) => {
      const t = Math.min((now - start) / 500, 1);
      const e = 1 - (1 - t) ** 3;
      this.view = { cx: from.cx + (target.cx - from.cx) * e, cy: from.cy + (target.cy - from.cy) * e, w: from.w + (target.w - from.w) * e };
      this.applyView();
      if (t < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }

  flyTo(center, zoom) {
    if (!this.fit || !this.origin) return;
    const p = this.project(center[0], center[1]);
    this.animateTo({ cx: p.x, cy: p.y, w: Math.max(this.fit.w / 2 ** (zoom - 9), 4) });
  }

  flyToSubstation(subId) {
    const n = this.nodes.find((item) => item.sub.id === subId);
    if (n && this.fit) this.animateTo({ cx: n.p.x, cy: n.p.y, w: Math.max(this.fit.w / 6, 6) });
  }

  reset() {
    if (this.fit) this.animateTo({ ...this.fit });
  }

  resize() {
    this.applyView();
  }
}