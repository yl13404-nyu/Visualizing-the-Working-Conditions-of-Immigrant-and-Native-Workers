// Entry point: loads data from the Flask API, owns the shared selection
// state and wires the three views together.
//
// Selections in Views 1 and 2 are sets: a plain click selects one item (or
// clears it if it was the only one selected); Ctrl/⌘-click adds or removes an
// item. An empty set means "all".
/* global d3 */
import { api } from './common.js';
import { View1 } from './view1.js';
import { View2 } from './view2.js';
import { View3 } from './view3.js';

const state = {
  edu: new Set(), // education codes 1-6; empty = all levels
  sector: new Set(), // industry codes; empty = all industries
  year: 2024,
  lockAxes: false,
};

let meta;
let view1;
let view2;
let view3;
let playTimer = null;

const $ = (id) => document.getElementById(id);
const MULTI = '__multi';

/** New selection after a click: Ctrl/⌘ toggles, a plain click selects one. */
function nextSelection(current, code, event) {
  const next = new Set(current);
  if (event && (event.ctrlKey || event.metaKey)) {
    if (next.has(code)) next.delete(code);
    else next.add(code);
    return next;
  }
  return current.size === 1 && current.has(code) ? new Set() : new Set([code]);
}

async function init() {
  const [m, v3] = await Promise.all([api.meta(), api.view3()]);
  meta = m;
  const ALL_EDU = meta.views_1_2.all_edu_code;
  const ALL_SECTOR = meta.views_1_2.all_sector_code;
  const eduOrder = meta.edu_levels.map((e) => e.code);
  const sectorOrder = meta.sectors.map((s) => s.code);
  const eduName = (c) => meta.edu_levels.find((e) => e.code === c).label;
  const sectorName = (c) => meta.sectors.find((s) => s.code === c).short;
  const ordered = (set, order) => [...set].sort((a, b) => order.indexOf(a) - order.indexOf(b));
  const names = (set, order, nameOf, allLabel) =>
    (set.size ? ordered(set, order).map(nameOf).join(' + ') : allLabel);

  // ---------------------------------------------------------------- controls
  const eduSel = $('edu-select');
  eduSel.innerHTML = meta.edu_levels.map((e) => `<option value="${e.code}">${e.label}</option>`).join('') +
    `<option value="${MULTI}" hidden></option>`;
  const sectorSel = $('sector-select');
  const sectorsSorted = [meta.sectors[0], ...meta.sectors.slice(1).sort((a, b) => a.short.localeCompare(b.short))];
  sectorSel.innerHTML = sectorsSorted.map((s) => `<option value="${s.code}">${s.short}</option>`).join('') +
    `<option value="${MULTI}" hidden></option>`;

  /** Reflect a set in a single-value <select> ("Multiple (n)" when n > 1). */
  function syncSelect(sel, set, allValue) {
    const multi = sel.querySelector(`option[value="${MULTI}"]`);
    if (set.size > 1) {
      multi.textContent = `Multiple (${set.size})`;
      sel.value = MULTI;
    } else {
      sel.value = String(set.size ? [...set][0] : allValue);
    }
  }

  // ------------------------------------------------------------------- views
  view1 = new View1($('view1'), meta, {
    onSelectEdu: (code, ev) => setFilter({ edu: nextSelection(state.edu, code, ev) }),
  });
  view2 = new View2($('view2'), meta, {
    onSelectSector: (code, ev) => setFilter({ sector: nextSelection(state.sector, code, ev) }),
  });
  view3 = new View3($('view3'), $('year-slider'), $('year-box'), meta, v3.rows, {
    onSelectYear: (year, opts) => { stopPlay(); setYear(year, opts); },
  });
  state.year = meta.domains.years[1];

  async function setFilter(patch, animate = true) {
    Object.assign(state, patch);
    syncSelect(eduSel, state.edu, ALL_EDU);
    syncSelect(sectorSel, state.sector, ALL_SECTOR);
    const eduText = names(state.edu, eduOrder, eduName, 'All education levels');
    const sectorText = names(state.sector, sectorOrder, sectorName, 'All industries');
    $('view1-sub').innerHTML = `2020–2024 average · Industry: <b>${sectorText}</b>` +
      (state.edu.size ? ` · highlighted: <b>${eduText}</b>` : '');
    $('view2-sub').innerHTML = `2020–2024 average · Education: <b>${eduText}</b>` +
      (state.sector.size ? ` · highlighted: <b>${sectorText}</b>` : '');

    const token = (setFilter.token = (setFilter.token || 0) + 1);
    document.body.classList.add('loading');
    try {
      const [v1, v2] = await Promise.all([
        api.view1(ordered(state.sector, sectorOrder)),
        api.view2(ordered(state.edu, eduOrder)),
      ]);
      if (token !== setFilter.token) return; // a newer selection superseded this one
      view1.render(v1.rows, state, animate);
      view2.render(v2.rows, state, animate);
      $('filter-error').textContent = '';
    } catch (err) {
      if (token === setFilter.token) $('filter-error').textContent = err.message;
    } finally {
      if (token === setFilter.token) document.body.classList.remove('loading');
    }
  }

  eduSel.addEventListener('change', () => {
    const v = Number(eduSel.value);
    setFilter({ edu: v === ALL_EDU ? new Set() : new Set([v]) });
  });
  sectorSel.addEventListener('change', () => {
    const v = sectorSel.value;
    setFilter({ sector: v === ALL_SECTOR ? new Set() : new Set([v]) });
  });
  $('clear-btn').addEventListener('click', () => setFilter({ edu: new Set(), sector: new Set() }));
  $('lock-axes').addEventListener('change', (e) => setFilter({ lockAxes: e.target.checked }));
  // View 3: show / hide the immigrant ÷ native ratio lines and their axes
  $('show-ratio').addEventListener('change', (e) => {
    $('view3-card').classList.toggle('hide-ratio', !e.target.checked);
  });

  // -------------------------------------------------------------- year/time
  const years = v3.rows.map((r) => r.year);
  function setYear(year, opts = {}) {
    if (year === state.year && !opts.force) return;
    state.year = year;
    view3.setYear(year, opts);
  }
  const step = (dir) => {
    const i = years.indexOf(state.year);
    setYear(years[Math.max(0, Math.min(years.length - 1, i + dir))]);
  };
  $('year-prev').addEventListener('click', () => { stopPlay(); step(-1); });
  $('year-next').addEventListener('click', () => { stopPlay(); step(1); });
  $('year-play').addEventListener('click', () => (playTimer ? stopPlay() : startPlay()));

  function startPlay() {
    if (state.year === years[years.length - 1]) setYear(years[0]);
    $('year-play').textContent = '❚❚ Pause';
    playTimer = d3.interval(() => {
      if (state.year === years[years.length - 1]) return stopPlay();
      step(1);
      return undefined;
    }, 900);
  }
  function stopPlay() {
    playTimer?.stop();
    playTimer = null;
    $('year-play').textContent = '▶ Play';
  }

  // ------------------------------------------------------------ first paint
  await setFilter({}, false);
  view3.render(state.year);

  let resizeTimer;
  window.addEventListener('resize', () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      view1.resize();
      view2.resize();
      view3.resize();
    }, 150);
  });
}

init().catch((err) => {
  console.error(err);
  document.querySelector('main').insertAdjacentHTML('afterbegin',
    `<div class="card wide" style="color:#b00020">Failed to load data: ${err.message}.
     Is the Python backend running (python backend/app.py)?</div>`);
});
