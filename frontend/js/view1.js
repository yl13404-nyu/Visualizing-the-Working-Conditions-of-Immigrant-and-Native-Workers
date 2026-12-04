// View 1 — mean weekly hours and median hourly wage by education level,
// native-born vs immigrant. Filtered by the selected industries; clicking an
// education level filters View 2 (Ctrl/⌘-click selects several).
//
// Scales: the plot is split into two bands that share one set of gridlines.
// Hours (left axis) use the upper band and wages (right axis) the lower band,
// so the two metrics never cross each other — a crossing between lines on
// different axes would only be an artefact of the chosen ranges.
/* global d3 */
import { SERIES, comparisonTable, markPath, tooltip, widthOf } from './common.js';

const M = { top: 30, right: 54, bottom: 56, left: 58 };
const HEIGHT = 600;
// The hours band (top) uses 3 or 4 gridline intervals, whichever gives the
// tighter range; the wage band (bottom) always uses 3. Both axes share the
// same N = hours intervals + 3 gridlines.
const HOUR_BANDS = [3, 4];
const WAGE_BAND = 3;
const HOUR_STEPS = [0.5, 1, 2, 2.5, 4, 5, 10];
const WAGE_STEPS = [2, 2.5, 5, 10, 15, 20, 25, 30, 50];
const EPS = 1e-9;

/** Tightest {k, s, top, bottom}: k intervals of a nice step s covering [lo, hi]. */
function hoursBand(lo, hi) {
  let best = null;
  for (const k of HOUR_BANDS) {
    for (const s of HOUR_STEPS) {
      const top = Math.ceil(hi / s - EPS) * s;
      const bottom = top - k * s;
      if (bottom <= lo + EPS) {
        if (!best || k * s < best.k * best.s - EPS) best = { k, s, top, bottom };
        break; // larger steps only widen the range for this k
      }
    }
  }
  return best || { k: 4, s: 20, top: Math.ceil(hi / 20) * 20, bottom: Math.ceil(hi / 20) * 20 - 80 };
}

/** Smallest nice step whose WAGE_BAND intervals from a multiple of it cover [lo, hi]. */
function wageBand(lo, hi) {
  for (const s of WAGE_STEPS) {
    const bottom = Math.max(0, Math.floor(lo / s + EPS) * s);
    if (bottom + WAGE_BAND * s >= hi - EPS) return { s, bottom, top: bottom + WAGE_BAND * s };
  }
  return { s: 100, bottom: 0, top: 300 };
}

const ticksOf = (bottom, s, k) => d3.range(k + 1).map((i) => +(bottom + i * s).toFixed(2));

/** Break an axis label onto one line per word (for narrow layouts). */
function wrapWords(texts) {
  texts.each(function wrap() {
    const t = d3.select(this);
    // keep "<" with the next word: join with a no-break space, split on plain spaces only
    const words = t.text().replace('< ', '< ').split(/ +/);
    if (words.length < 2) return;
    t.text(null);
    words.forEach((w, i) => t.append('tspan').attr('x', 0).attr('dy', i === 0 ? '0.71em' : '1.1em').text(w));
  });
}

export class View1 {
  constructor(el, meta, { onSelectEdu }) {
    this.el = el;
    this.meta = meta;
    this.onSelectEdu = onSelectEdu;
    this.edu = meta.edu_levels.filter((e) => e.code !== meta.views_1_2.all_edu_code);

    this.svg = d3.select(el).append('svg');
    const g = (this.g = this.svg.append('g').attr('transform', `translate(${M.left},${M.top})`));
    this.gGrid = g.append('g').attr('class', 'gridline');
    this.gBands = g.append('g');
    this.gX = g.append('g').attr('class', 'axis x no-domain');
    this.gYL = g.append('g').attr('class', 'axis no-domain');
    this.gYR = g.append('g').attr('class', 'axis no-domain');
    this.gSpines = g.append('g');
    this.gLines = g.append('g');
    this.gMarks = g.append('g');
    this.gEnd = g.append('g');
    // horizontal axis titles: hours above the top-left corner, wage just
    // above the band divider on the right, next to the top of its own axis
    this.titleL = g.append('text').attr('class', 'axis-title halo').attr('text-anchor', 'start')
      .text('Mean weekly hours (solid ●)');
    this.titleR = g.append('text').attr('class', 'axis-title halo').attr('text-anchor', 'end')
      .text('Median hourly wage, 2024 $ (dashed ■)');

    this.x = d3.scalePoint().domain(this.edu.map((e) => e.code)).padding(0.5);
    this.yH = d3.scaleLinear();
    this.yW = d3.scaleLinear();
  }

  render(rows, state, animate = true) {
    this.rows = rows;
    this.state = state;
    const W = widthOf(this.el);
    const iw = W - M.left - M.right;
    const ih = HEIGHT - M.top - M.bottom;
    this.svg.attr('viewBox', `0 0 ${W} ${HEIGHT}`);
    this.x.range([0, iw]);

    // scales ---------------------------------------------------------------
    // Locked axes use two fixed hours ranges: one for selections that include
    // Mining (far longer hours), one for everything else. A mixed
    // multi-selection (Mining + others) can fall between the two, so the
    // locked range is widened to the data when needed.
    const { domains } = this.meta;
    const dataHours = d3.extent(rows.flatMap((r) => [r.nat_mean_hours, r.imm_mean_hours]));
    const dataWages = d3.extent(rows.flatMap((r) => [r.nat_median_wage, r.imm_median_wage]));
    const withMining = [...state.sector].some((c) => (domains.view2_separate || []).includes(c));
    const union = (a, b) => [Math.min(a[0], b[0]), Math.max(a[1], b[1])];
    const padded = (e, p) => [e[0] - p, e[1] + p];
    const hours = state.lockAxes
      ? union(withMining ? domains.view1_hours_separate : domains.view1_hours, padded(dataHours, 0.2))
      : padded(dataHours, 0.2);
    const wages = state.lockAxes ? union(domains.view1_wage, padded(dataWages, 1)) : padded(dataWages, 1);
    const h = hoursBand(hours[0], hours[1]);
    const w = wageBand(wages[0], wages[1]);
    const N = h.k + WAGE_BAND; // gridline intervals shared by both axes
    this.yH.domain([h.top - N * h.s, h.top]).range([ih, 0]);
    this.yW.domain([w.bottom, w.bottom + N * w.s]).range([ih, 0]);
    h.ticks = ticksOf(h.bottom, h.s, h.k);
    w.ticks = ticksOf(w.bottom, w.s, WAGE_BAND);
    const mid = (ih * h.k) / N; // boundary between the hours band and the wage band

    const t = d3.transition().duration(animate ? 600 : 0);

    // gridlines (shared), band divider and axes ---------------------------
    const gridY = d3.range(N + 1).map((i) => (ih * i) / N);
    this.gGrid.selectAll('line').data(gridY).join('line')
      .attr('x1', 0).attr('x2', iw).attr('y1', (y) => y).attr('y2', (y) => y)
      .style('stroke', (y) => (Math.abs(y - mid) < 0.5 ? 'var(--ink-3)' : null))
      .style('stroke-dasharray', (y) => (Math.abs(y - mid) < 0.5 ? '4 3' : null));

    const hourFmt = (d) => `${+d.toFixed(1)} h`;
    this.gYL.transition(t).call(d3.axisLeft(this.yH).tickValues(h.ticks).tickFormat(hourFmt));
    this.gYR.attr('transform', `translate(${iw},0)`).transition(t)
      .call(d3.axisRight(this.yW).tickValues(w.ticks).tickFormat((d) => `$${d}`));
    this.gSpines.selectAll('line').data([[0, 0, mid], [iw, mid, ih]]).join('line')
      .attr('class', 'band-spine')
      .attr('x1', (d) => d[0]).attr('x2', (d) => d[0]).attr('y1', (d) => d[1]).attr('y2', (d) => d[2]);
    this.titleL.attr('x', -M.left + 2).attr('y', -12);
    this.titleR.attr('x', iw + M.right - 2).attr('y', mid - 8);

    const label = (code) => this.edu.find((e) => e.code === code).short;
    this.gX.attr('transform', `translate(0,${ih})`).call(d3.axisBottom(this.x).tickSize(0).tickPadding(10).tickFormat(label));
    this.gX.selectAll('.tick text')
      .attr('class', (d) => `x-label${state.edu.has(d) ? ' selected' : ''}`)
      .on('click', (ev, d) => this.onSelectEdu(d, ev));
    if (this.x.step() < 96) this.gX.selectAll('.tick text').call(wrapWords);

    // clickable education columns ---------------------------------------
    const bw = this.x.step();
    this.gBands.selectAll('rect').data(rows, (r) => r.edu_group).join('rect')
      .attr('class', (r) => `band${state.edu.has(r.edu_group) ? ' selected' : ''}`)
      .attr('x', (r) => this.x(r.edu_group) - bw / 2).attr('width', bw)
      .attr('y', -8).attr('height', ih + 36)
      .on('click', (ev, r) => this.onSelectEdu(r.edu_group, ev))
      .on('mouseenter', (ev, r) => tooltip.show(ev, `<h4>${r.edu_label}</h4><div class="sub">${r.sector_label}</div>${comparisonTable(r)}`))
      .on('mousemove', (ev) => tooltip.move(ev))
      .on('mouseleave', () => tooltip.hide());

    // lines ----------------------------------------------------------------
    const yOf = (s) => (s.metric === 'wage' ? this.yW : this.yH);
    const lineFor = (s) => d3.line().x((r) => this.x(r.edu_group)).y((r) => yOf(s)(r[s.field]))
      .defined((r) => r[s.field] != null);

    this.gLines.selectAll('path').data(SERIES, (s) => s.key).join('path')
      .attr('class', (s) => `series ${s.group} ${s.metric}`)
      .transition(t).attr('d', (s) => lineFor(s)(rows));

    // marks ----------------------------------------------------------------
    const marks = SERIES.flatMap((s) => rows.map((r) => ({ s, r, key: `${s.key}-${r.edu_group}` })));
    this.gMarks.selectAll('path').data(marks, (d) => d.key).join('path')
      .attr('class', (d) => `mark ${d.s.group}${d.r.low_sample ? ' low' : ''}`)
      .attr('d', (d) => markPath(d.s.metric, state.edu.has(d.r.edu_group) ? 90 : 46))
      .style('pointer-events', 'none')
      .transition(t)
      .attr('transform', (d) => `translate(${this.x(d.r.edu_group)},${yOf(d.s)(d.r[d.s.field])})`);

    // direct end labels (right of last point) — avoid relying on legend only;
    // skipped when the last column is too narrow to hold them.
    const last = rows[rows.length - 1];
    const ends = bw / 2 > 52 ? SERIES.map((s) => ({ s, y: yOf(s)(last[s.field]) })) : [];
    ends.sort((a, b) => a.y - b.y);
    for (let i = 1; i < ends.length; i += 1) ends[i].y = Math.max(ends[i].y, ends[i - 1].y + 12);
    this.gEnd.selectAll('text').data(ends, (d) => d.s.key).join('text')
      .attr('class', 'axis-title')
      .attr('text-anchor', 'start')
      .style('fill', (d) => (d.s.group === 'nat' ? 'var(--nat)' : 'var(--imm)'))
      .style('font-weight', 500)
      .text((d) => `${d.s.group === 'nat' ? 'Nat.' : 'Imm.'} ${d.s.metric === 'wage' ? '$' : 'h'}`)
      .transition(t)
      .attr('x', this.x(last.edu_group) + 10)
      .attr('y', (d) => d.y + 4);
  }

  resize() {
    if (this.rows) this.render(this.rows, this.state, false);
  }
}
