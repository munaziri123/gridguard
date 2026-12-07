/**
 * Data-origin banner.
 *
 * Shows, at all times, where the data on screen comes from. It fails safe:
 * unless the server explicitly declares a known origin in /api/overview
 * (field `data_origin`), the banner says the origin is NOT declared and the
 * console must be treated as non-operational. It never infers origin from
 * other fields.
 */

const ORIGINS = {
  real_utility: { tag: 'REAL UTILITY DATA', text: 'Declared by server' },
  public_benchmark: { tag: 'PUBLIC BENCHMARK', text: 'Not live grid data. Not for operational use' },
  calibrated_simulation: { tag: 'SIMULATION', text: 'Not live grid data. Not for operational use' },
  synthetic: { tag: 'SYNTHETIC', text: 'Not live grid data. Not for operational use' },
};
const UNDECLARED = {
  tag: 'DATA ORIGIN NOT DECLARED',
  text: 'Treat as non-operational until the server declares its data source',
};
const REFRESH_MS = 60_000;

function ensureBanner() {
  let banner = document.getElementById('gg-origin-banner');
  if (banner) return banner;
  banner = document.createElement('div');
  banner.id = 'gg-origin-banner';
  banner.setAttribute('role', 'status');
  banner.setAttribute('aria-live', 'polite');
  const tag = document.createElement('span');
  tag.className = 'gg-origin-tag';
  const text = document.createElement('span');
  text.className = 'gg-origin-text';
  banner.append(tag, text);
  document.body.prepend(banner);
  document.body.classList.add('gg-has-banner');
  return banner;
}

function render(origin) {
  const banner = ensureBanner();
  const known = Object.hasOwn(ORIGINS, origin) ? ORIGINS[origin] : UNDECLARED;
  banner.dataset.origin = known === UNDECLARED ? 'undeclared' : origin;
  banner.querySelector('.gg-origin-tag').textContent = known.tag;
  banner.querySelector('.gg-origin-text').textContent = known.text;
}

async function refresh() {
  try {
    const res = await fetch('/api/overview', { cache: 'no-store' });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    render(typeof data.data_origin === 'string' ? data.data_origin : null);
  } catch {
    // Server unreachable or malformed: never leave a stale "good" state on screen.
    render(null);
  }
}

render(null);
refresh();
setInterval(refresh, REFRESH_MS);