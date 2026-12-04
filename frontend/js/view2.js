// View 2 — dumbbell chart: native-born vs immigrant mean weekly hours per
// industry, sorted by the gap (immigrant − native). Filtered by the selected
// education levels; clicking an industry filters View 1 (Ctrl/⌘-click
// selects several).
//
// Mining (meta.domains.view2_separate) works far longer hours than every other
// industry, so it sits below a divider on its own axis. That axis keeps the
// same hours-per-pixel as the main axis (only shifted), so dumbbell lengths
// stay comparable, while the main axis can zoom in on the other 16 industries.
/* global d3 */
import { comparisonTable, fmt, tooltip, widthOf } from './common.js';

const M = { top: 48, right: 70, bottom: 32, left: 190 };
const M_NARROW = { ...M, right: 58, left: 150 };
const ROW_H = 28;
const SEP_GAP = 50; // space between the main rows and the separated rows

/** Even-hour domain around [lo, hi] with the given padding. */
const evenDomain = (lo, hi, pad) => [Math.floor((lo - pad) / 2) * 2, Math.ceil((hi + pad) / 2) * 2];

/** Domain of width >= span (even bounds) centred on [lo, hi]. */
function shiftedDomain(lo, hi, span) {
  const need = [lo - 0.5, hi + 0.5];
  const width = Math.max(span, Math.ceil((need[1] - need[0]) / 2) * 2 + 2);
  let start = Math.floor(((need[0] + need[1]) / 2 - width / 2) / 2) * 2;
  if (start + width < need[1]) start += 2;
  return [start, start + width];
}

export class View2 {
  constructor(el, meta, { onSelectSector }) {
    this.el = el;
    this.meta = meta;
    this.onSelectSector = onSelectSector;
    this.sepCodes = new Set(meta.domains.view2_separate || []);

    this.svg = d3.select(el).append('svg');
    const g = (this.g = this.svg.append('g').attr('transform', `translate(${M.left},${M.top})`));
    this.gGrid = g.append('g').attr('class', 'gridline');
    this.gGridS = g.append('g').attr('class', 'gridline');
    this.gXT = g.append('g').attr('class', 'axis');
    this.gXB = g.append('g').attr('class', 'axis');
    this.gXS = g.append('g').attr('class', 'axis');
    this.gDivider = g.append('g');
    this.gRows = g.append('g');
    this.gSep = g.append('g');
    this.title = g.append('text').attr('class', 'axis-title').attr('y', -32).text('Mean usual weekly hours');
    this.gapTitle = g.append('text').attr('class', 'axis-title').attr('text-anchor', 'end').attr('y', -10)
      .text('Gap');
    this.x = d3.scaleLinear(); // main axis
    this.xS = d3.scaleLinear(); // axis of the separated industries
    this.y = d3.scaleBand().paddingInner(0.1);
  }

  render(rows, state, animate = true) {
    this.rows = rows;
    this.state = state;
    const main = rows.filter((r) => !this.sepCodes.has(r.sector_code));
    const sep = rows.filter((r) => this.sepCodes.has(r.sector_code));

    const W = widthOf(this.el);
    const m = (this.m = W < 560 ? M_NARROW : M);
    this.g.attr('transform', `translate(${m.left},${m.top})`);
    const iw = W - m.left - m.right;
    const mainH = main.length * ROW_H;
    const sepTop = mainH + (sep.length ? SEP_GAP : 0);
    const ih = sepTop + sep.length * ROW_H;
    this.svg.attr('viewBox', `0 0 ${W} ${ih + m.top + m.bottom}`);
    this.gapTitle.attr('x', iw + m.right - 4);

    // scales ---------------------------------------------------------------
    const { domains } = this.meta;
    const cap = domains.view2_hours_max;
    const hoursOf = (rs) => rs.flatMap((r) => [r.nat_mean_hours, r.imm_mean_hours]);
    // small padding (0.15 h) so the axis ends at the next even hour, e.g. 43.8 h -> 44 h
    let [lo, hi] = state.lockAxes ? domains.view2_hours : evenDomain(d3.min(hoursOf(main)), d3.max(hoursOf(main)), 0.15);
    hi = Math.min(hi, cap);
    this.x.domain([lo, hi]).range([0, iw]);
    const sepExtent = state.lockAxes ? domains.view2_separate_hours : d3.extent(hoursOf(sep));
    const sDomain = sep.length ? shiftedDomain(sepExtent[0], sepExtent[1], hi - lo) : [lo, hi];
    this.xS.domain(sDomain).range([0, iw]);

    this.y.domain(main.map((r) => r.sector_code)).range([0, mainH]);
    const bh = this.y.bandwidth();
    const rowY = (r) => (this.sepCodes.has(r.sector_code)
      ? sepTop + sep.indexOf(r) * ROW_H + (ROW_H - bh) / 2
      : this.y(r.sector_code));
    const xOf = (r) => (this.sepCodes.has(r.sector_code) ? this.xS : this.x);
    const hiOf = (r) => xOf(r).domain()[1];
    const xc = (r, v) => xOf(r)(Math.min(v, hiOf(r))); // values beyond an axis sit on its edge

    // axes -----------------------------------------------------------------
    // one tick every 2 h when there is room, otherwise every 4 h
    const stepH = ((hi - lo) / 2) * 44 <= iw ? 2 : 4;
    const ticksFor = ([a, b]) => d3.range(Math.ceil(a / stepH) * stepH, b + 0.001, stepH);
    const hourFmt = (d) => `${d} h`;
    const t = d3.transition().duration(animate ? 700 : 0);
    this.gGrid.transition(t).call(d3.axisTop(this.x).tickValues(ticksFor([lo, hi])).tickSize(-mainH).tickFormat(''));
    this.gXT.transition(t).call(d3.axisTop(this.x).tickValues(ticksFor([lo, hi])).tickFormat(hourFmt));
    this.gXB.attr('transform', `translate(0,${mainH})`).transition(t)
      .call(d3.axisBottom(this.x).tickValues(ticksFor([lo, hi])).tickFormat(hourFmt));

    this.gGridS.style('display', sep.length ? null : 'none')
      .attr('transform', `translate(0,${ih})`).transition(t)
      .call(d3.axisBottom(this.xS).tickValues(ticksFor(sDomain)).tickSize(-(ih - sepTop)).tickFormat(''));
    this.gXS.style('display', sep.length ? null : 'none')
      .attr('transform', `translate(0,${ih})`).transition(t)
      .call(d3.axisBottom(this.xS).tickValues(ticksFor(sDomain)).tickFormat(hourFmt));

    // divider above the separated rows (explained in the card's hint text) --
    const divY = mainH + 32;
    this.gDivider.selectAll('line').data(sep.length ? [divY] : []).join('line')
      .attr('class', 'scale-divider')
      .attr('x1', -m.left).attr('x2', iw + m.right)
      .attr('y1', (y) => y).attr('y2', (y) => y);

    // rows -----------------------------------------------------------------
    const row = this.gRows.selectAll('g.row').data([...main, ...sep], (r) => r.sector_code).join((enter) => {
      const r = enter.append('g').attr('class', 'row').attr('transform', (d) => `translate(0,${rowY(d)})`);
      r.append('rect').attr('class', 'row-bg');
      r.append('text').attr('class', 'row-label').attr('text-anchor', 'end').attr('dy', '0.35em');
      r.append('line').attr('class', 'connector');
      r.append('circle').attr('class', 'mark nat').attr('r', 5);
      r.append('circle').attr('class', 'mark imm').attr('r', 5);
      r.append('text').attr('class', 'gap-label').attr('text-anchor', 'end').attr('dy', '0.35em');
      return r;
    });

    row.classed('selected', (r) => state.sector.has(r.sector_code))
      .on('click', (ev, r) => this.onSelectSector(r.sector_code, ev))
      .on('mouseenter', (ev, r) => tooltip.show(ev, `<h4>${r.sector_label}</h4><div class="sub">${r.edu_label}</div>${comparisonTable(r)}`))
      .on('mousemove', (ev) => tooltip.move(ev))
      .on('mouseleave', () => tooltip.hide());
    row.transition(t).attr('transform', (r) => `translate(0,${rowY(r)})`);

    row.select('.row-bg').attr('x', -m.left).attr('width', iw + m.left + m.right).attr('height', bh);
    row.select('.row-label').attr('x', -10).attr('y', bh / 2).text((r) => r.sector_short);
    row.select('.connector').transition(t)
      .attr('x1', (r) => xc(r, r.nat_mean_hours)).attr('x2', (r) => xc(r, r.imm_mean_hours))
      .attr('y1', bh / 2).attr('y2', bh / 2);
    row.select('.mark.nat').classed('low', (r) => r.low_sample).transition(t)
      .attr('cx', (r) => xc(r, r.nat_mean_hours)).attr('cy', bh / 2);
    row.select('.mark.imm').classed('low', (r) => r.low_sample).transition(t)
      .attr('cx', (r) => xc(r, r.imm_mean_hours)).attr('cy', bh / 2);
    row.select('.gap-label')
      .attr('x', iw + m.right - 4).attr('y', bh / 2)
      .attr('class', (r) => `gap-label ${r.hours_gap >= 0 ? 'pos' : 'neg'}`)
      .text((r) => fmt.signed(r.hours_gap, 2, ' h'));

    // values beyond an axis: ▸ just outside the edge + the real value ------
    const clipped = (r) => ['nat', 'imm']
      .map((group) => ({ group, v: r[`${group}_mean_hours`], edge: xOf(r)(hiOf(r)) }))
      .filter((d) => d.v > hiOf(r));
    row.selectAll('path.clip-arrow').data(clipped, (d) => d.group).join('path')
      .attr('class', (d) => `clip-arrow ${d.group}`)
      .attr('d', 'M0,-5L7,0L0,5Z')
      .attr('transform', (d) => `translate(${d.edge + 7},${bh / 2})`);
    row.selectAll('text.clip-label').data(clipped, (d) => d.group).join('text')
      .attr('class', (d) => `clip-label ${d.group}`)
      .attr('text-anchor', 'end').attr('dy', '0.35em')
      .attr('x', (d) => d.edge - 9).attr('y', bh / 2)
      .text((d) => fmt.hours(d.v));

    // dashed line where the gap changes sign (main rows only); the gap column
    // (+ / −) already says which side immigrants work longer on
    const firstNeg = main.findIndex((r) => r.hours_gap < 0);
    const signSep = firstNeg > 0 && firstNeg < main.length ? [firstNeg] : [];
    const sepY = (i) => this.y(main[i].sector_code) - (this.y.step() - bh) / 2;
    this.gSep.selectAll('line').data(signSep).join('line')
      .attr('class', 'zero-sep')
      .attr('x1', -m.left).attr('x2', iw + m.right)
      .transition(t)
      .attr('y1', sepY).attr('y2', sepY);
  }

  resize() {
    if (this.rows) this.render(this.rows, this.state, false);
  }
}
