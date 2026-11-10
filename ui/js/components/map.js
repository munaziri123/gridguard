/**
 * GIS Transmission Map Component (Leaflet.js)
 * Visualizes Rwanda's 110kV/220kV bulk grid with region navigation and substation inspection.
 */

export class GridMapComponent {
  constructor(containerId, onSelectSubstation) {
    this.containerId = containerId;
    this.map = null;
    this.onSelectSubstation = onSelectSubstation;

    this.layers = {
      substations: null,
      lines: null,
    };

    this.filterVoltage = 'ALL';
    this.cachedTopology = null;
    this.setupPresetButtons();
  }

  setupPresetButtons() {
    const presets = [
      { id: 'btn-map-preset-national', center: [-1.94, 30.0], zoom: 9 },
      { id: 'btn-map-preset-kigali', center: [-1.93, 30.06], zoom: 12 },
      { id: 'btn-map-preset-kivu', center: [-2.05, 29.35], zoom: 11 },
      { id: 'btn-map-preset-north', center: [-1.78, 30.06], zoom: 11 },
      { id: 'btn-map-preset-east', center: [-1.95, 30.43], zoom: 12 },
    ];

    presets.forEach(p => {
      const btn = document.getElementById(p.id);
      if (btn) {
        btn.addEventListener('click', () => {
          if (this.map) {
            this.map.flyTo(p.center, p.zoom, { duration: 1.2 });
          }
        });
      }
    });

    // Layer filter toggles
    const layerBtns = [
      { id: 'btn-layer-all', filter: 'ALL' },
      { id: 'btn-layer-110', filter: '110kV' },
      { id: 'btn-layer-220', filter: '220kV' },
    ];

    layerBtns.forEach(lb => {
      const btn = document.getElementById(lb.id);
      if (btn) {
        btn.addEventListener('click', () => {
          this.filterVoltage = lb.filter;
          layerBtns.forEach(other => {
            const ob = document.getElementById(other.id);
            if (ob) {
              if (other.filter === lb.filter) {
                ob.classList.add('bg-sky-500/20', 'text-sky-300', 'border-sky-500/50');
                ob.classList.remove('bg-slate-800', 'text-slate-400');
              } else {
                ob.classList.remove('bg-sky-500/20', 'text-sky-300', 'border-sky-500/50');
                ob.classList.add('bg-slate-800', 'text-slate-400');
              }
            }
          });
          if (this.cachedTopology) {
            this.render(this.cachedTopology);
          }
        });
      }
    });
  }

  init() {
    if (this.map) return;

    this.map = L.map(this.containerId, {
      zoomControl: false,
      attributionControl: false,
    }).setView([-1.94, 30.0], 9);

    L.control.zoom({ position: 'bottomright' }).addTo(this.map);

    // Dark SCADA Basemap Tiles (CARTO Dark Matter)
    L.tileLayer('https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png', {
      maxZoom: 18,
      subdomains: 'abcd',
    }).addTo(this.map);

    this.layers.lines = L.layerGroup().addTo(this.map);
    this.layers.substations = L.layerGroup().addTo(this.map);
  }

  render(topologyData) {
    if (!this.map) this.init();
    this.cachedTopology = topologyData;

    this.layers.lines.clearLayers();
    this.layers.substations.clearLayers();

    // 1. Draw Transmission Lines
    topologyData.lines.forEach(line => {
      if (line.from_lat && line.to_lat) {
        const latlngs = [
          [line.from_lat, line.from_lng],
          [line.to_lat, line.to_lng],
        ];

        const isDeenergized = line.status === 'out_of_service';
        const is220 = line.voltage_kv >= 220.0;

        if (this.filterVoltage === '110kV' && is220) return;
        if (this.filterVoltage === '220kV' && !is220) return;

        const lineColor = isDeenergized ? '#64748b' : (is220 ? '#818cf8' : '#38bdf8');
        const lineWeight = is220 ? 4.5 : 3.2;
        const lineDash = isDeenergized ? '6, 6' : null;

        const polyline = L.polyline(latlngs, {
          color: lineColor,
          weight: lineWeight,
          opacity: 0.85,
          dashArray: lineDash,
        }).addTo(this.layers.lines);

        polyline.bindPopup(`
          <div class="p-1 font-sans text-xs text-slate-800">
            <div class="font-bold text-sm text-slate-900 border-b pb-1 mb-1.5">${line.name}</div>
            <div class="space-y-1">
              <div>Nominal Voltage: <b class="mono font-semibold">${line.voltage_kv} kV</b></div>
              <div>Thermal Capacity: <b class="mono font-semibold">${line.rating_mva} MVA</b></div>
              <div>Circuit Length: <b class="mono font-semibold">${line.length_km} km</b></div>
              <div>Operational Status: <b style="color: ${isDeenergized ? '#ef4444' : '#10b981'}">${line.status.toUpperCase()}</b></div>
            </div>
          </div>
        `);
      }
    });

    // 2. Draw Substations
    topologyData.substations.forEach(sub => {
      const isOnline = sub.status === 'in_service';
      const markerColor = isOnline ? '#10b981' : '#ef4444';

      const marker = L.circleMarker([sub.lat, sub.lng], {
        radius: 9,
        fillColor: markerColor,
        color: '#ffffff',
        weight: 2,
        opacity: 1,
        fillOpacity: 0.95,
      }).addTo(this.layers.substations);

      marker.on('click', () => {
        if (this.onSelectSubstation) {
          this.onSelectSubstation(sub.id);
        }
      });

      marker.bindTooltip(`
        <div class="font-sans text-xs font-semibold px-1 py-0.5">
          ${sub.name} <span class="mono text-slate-400">(${sub.voltage_kv}kV)</span>
        </div>
      `, { permanent: false, direction: 'top' });

      marker.bindPopup(`
        <div class="p-2 font-sans text-xs text-slate-800">
          <div class="font-bold text-sm text-slate-900 border-b pb-1 mb-1.5">${sub.name}</div>
          <div class="space-y-1 text-slate-600">
            <div>Asset ID: <code class="bg-slate-100 px-1 py-0.5 rounded mono">${sub.id}</code></div>
            <div>Busbar Voltage: <b class="mono font-semibold text-slate-900">${sub.voltage_kv} kV</b></div>
            <div>GIS Coordinates: <span class="mono">${sub.lat.toFixed(4)}, ${sub.lng.toFixed(4)}</span></div>
            <div>Status: <b style="color: ${isOnline ? '#10b981' : '#ef4444'}">${sub.status.toUpperCase()}</b></div>
          </div>
          <button id="btn-popup-inspect-${sub.id}" class="mt-2.5 w-full py-1 px-2 rounded bg-slate-900 text-white font-medium text-[11px] hover:bg-slate-800 transition">
            Inspect Single-Line Diagram
          </button>
        </div>
      `);

      marker.on('popupopen', () => {
        const btn = document.getElementById(`btn-popup-inspect-${sub.id}`);
        if (btn) {
          btn.addEventListener('click', () => {
            if (this.onSelectSubstation) {
              this.onSelectSubstation(sub.id);
            }
          });
        }
      });
    });
  }

  flyToSubstation(subId) {
    if (!this.cachedTopology || !this.map) return;
    const sub = this.cachedTopology.substations.find(s => s.id === subId);
    if (sub) {
      this.map.flyTo([sub.lat, sub.lng], 13, { duration: 1.0 });
    }
  }

  resize() {
    if (this.map) {
      this.map.invalidateSize();
    }
  }
}
