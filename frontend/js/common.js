// Shared helpers: API access, formatting, marks and the tooltip.
/* global d3 */

export async function getJSON(path) {
  const res = await fetch(path);
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.error || `${path}: HTTP ${res.status}`);
  }
  return res.json();
}

// Selections are arrays of codes; an empty array means "all".
export const api = {
  meta: () => getJSON('/api/meta'),
  view1: (sectors) => getJSON(`/api/view1?sector=${encodeURIComponent(sectors.join(',') || 'ALL')}`),
  view2: (edus) => getJSON(`/api/view2?edu=${encodeURIComponent(edus.join(',') || '0')}`),
  view3: () => getJSON('/api/view3'),
};

// ------------------------------------------------------------------ format
export const fmt = {
  hours: (v) => (v == null ? '—' : `${v.toFixed(1)} h`),
  hours2: (v) => (v == null ? '—' : `${v.toFixed(2)} h`),
  wage: (v) => (v == null ? '—' : `$${v.toFixed(2)}`),
  pct: (v) => (v == null ? '—' : `${(v * 100).toFixed(1)}%`),
  int: (v) => (v == null ? '—' : d3.format(',')(Math.round(v))),
  signed: (v, digits = 2, unit = '') =>
    v == null ? '—' : `${v > 0 ? '+' : v < 0 ? '−' : '±'}${Math.abs(v).toFixed(digits)}${unit}`,
};

// The four series of Views 1 and 3. Colour + fill encode nativity
// (native = hollow blue, immigrant = filled vermillion); line style + marker
// shape encode the metric (hours = solid/circle, wage = dashed/square), so no
// distinction relies on colour alone.
export const SERIES = [
  { key: 'nat_hours', group: 'nat', metric: 'hours', field: 'nat_mean_hours', label: 'Native-born · weekly hours' },
  { key: 'imm_hours', group: 'imm', metric: 'hours', field: 'imm_mean_hours', label: 'Immigrant · weekly hours' },
  { key: 'nat_wage', group: 'nat', metric: 'wage', field: 'nat_median_wage', label: 'Native-born · median wage' },
  { key: 'imm_wage', group: 'imm', metric: 'wage', field: 'imm_median_wage', label: 'Immigrant · median wage' },
];

export function markPath(metric, size = 46) {
  return d3.symbol(metric === 'wage' ? d3.symbolSquare : d3.symbolCircle, size)();
}

/** Width available to a chart container (falls back for hidden elements). */
export function widthOf(el, fallback = 600) {
  return Math.max(320, el.getBoundingClientRect().width || fallback);
}

// ----------------------------------------------------------------- tooltip
const tipEl = () => document.getElementById('tooltip');

/** How long the pointer must rest on a mark before its details appear (ms). */
const TOOLTIP_DELAY = 700;
let tipTimer = null;
let lastEvent = null;

export const tooltip = {
  show(event, html) {
    clearTimeout(tipTimer);
    lastEvent = event;
    tipTimer = setTimeout(() => {
      const el = tipEl();
      el.innerHTML = html;
      el.classList.add('show');
      this.place(lastEvent);
    }, TOOLTIP_DELAY);
  },
  move(event) {
    lastEvent = event;
    if (tipEl().classList.contains('show')) this.place(event);
  },
  place(event) {
    const el = tipEl();
    const pad = 14;
    const { innerWidth: W, innerHeight: H } = window;
    const r = el.getBoundingClientRect();
    let x = event.clientX + pad;
    let y = event.clientY + pad;
    if (x + r.width > W - 8) x = event.clientX - r.width - pad;
    if (y + r.height > H - 8) y = event.clientY - r.height - pad;
    el.style.left = `${Math.max(8, x)}px`;
    el.style.top = `${Math.max(8, y)}px`;
  },
  hide() {
    clearTimeout(tipTimer);
    tipTimer = null;
    tipEl().classList.remove('show');
  },
};

/** Native vs immigrant comparison table used by the View 1 / View 2 tooltips. */
export function comparisonTable(r) {
  const rows = [
    ['Mean weekly hours', fmt.hours2(r.nat_mean_hours), fmt.hours2(r.imm_mean_hours), fmt.signed(r.hours_gap, 2, ' h')],
    ['Median hourly wage', fmt.wage(r.nat_median_wage), fmt.wage(r.imm_median_wage), fmt.signed(r.wage_gap, 2).replace(/^([+−±])/, '$1$')],
    ['Wage IQR', `${fmt.wage(r.nat_p25_wage)}–${fmt.wage(r.nat_p75_wage)}`, `${fmt.wage(r.imm_p25_wage)}–${fmt.wage(r.imm_p75_wage)}`, ''],
    ['Working 50+ h/week', fmt.pct(r.nat_share_50plus_hours), fmt.pct(r.imm_share_50plus_hours), ''],
    ['Respondents (n)', fmt.int(r.nat_n), fmt.int(r.imm_n), ''],
  ];
  const body = rows.map((cells) => `<tr>${cells.map((c) => `<td>${c}</td>`).join('')}</tr>`).join('');
  return `<table>
    <tr><th></th><th class="nat">Native</th><th class="imm">Immigrant</th><th>Gap</th></tr>
    ${body}
  </table>
  <div class="tt-note">Immigrant share of employees: ${fmt.pct(r.imm_share)} · wage ratio ${r.wage_ratio?.toFixed(2) ?? '—'}${
    r.low_sample ? '<br><b>Small sample (&lt;100) — interpret with caution.</b>' : ''
  }</div>`;
}
