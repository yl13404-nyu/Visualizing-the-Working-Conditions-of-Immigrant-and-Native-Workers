// View 3 — time series 2009–2024 on a shared year axis.
//   Upper panel: median hourly wage, native-born (blue) and immigrant (orange),
//                left axis; wage ratio immigrant ÷ native (grey), right axis.
//   Middle panel: mean weekly hours, same encoding; hours ratio on the right.
//   Bottom panel: immigrant share of all employees (bars).
// A dotted line marks parity (ratio = 1). Below the chart: a draggable year
// slider and a box with the exact values for the selected year.
/* global d3 */
import { fmt, widthOf } from './common.js';

const M = { top: 30, right: 66, bottom: 26, left: 62 };
const PANEL_H = 170;
const SHARE_H = 110;
const GAP = 50;
const SLIDER_H = 58;

// Marker per series: nativity keeps the hollow/filled circle used in Views 1–2;
// the ratio gets a grey diamond so it is not told apart by colour alone.
const SYMBOL = { nat: d3.symbolCircle, imm: d3.symbolCircle, ratio: d3.symbolDiamond };
const markD = (kind, big) => d3.symbol(SYMBOL[kind], big ? 70 : kind === 'ratio' ? 18 : 22)();

/** Tick step that splits [a, b] into 4–8 equal intervals (ticks hit both ends). */
function gridStep(a, b) {
  for (const s of [0.1, 0.2, 0.25, 0.5, 1, 2, 2.5, 5, 10]) {
    const n = (b - a) / s;
    if (n <= 8 && Math.abs(n - Math.round(n)) < 1e-9) return s;
  }
  return (b - a) / 5;
}

/**
 * Ratio axis whose ticks land on the same gridlines as the left axis:
 * n equal intervals of a "nice" step, covering the data and parity (1.0).
 */
function alignedRatioAxis(values, n) {
  const vals = values.filter((v) => v != null);
  const lo = d3.min(vals) - 0.001;
  const hi = Math.max(d3.max(vals) + 0.001, 1);
  for (const s of [0.001, 0.002, 0.0025, 0.005, 0.01, 0.02, 0.025, 0.05, 0.1, 0.2]) {
    const top = +(Math.ceil(hi / s - 1e-9) * s).toFixed(4);
    const bottom = +(top - n * s).toFixed(4);
    if (bottom <= lo) {
      return {
        domain: [bottom, top],
        ticks: d3.range(n + 1).map((i) => +(bottom + i * s).toFixed(4)),
        format: d3.format(`.${Math.max(2, d3.precisionFixed(s))}f`),
      };
    }
  }
  return { domain: [0, 1], ticks: d3.range(n + 1).map((i) => i / n), format: d3.format('.2f') };
}

const SHARE_STUB = 18; // px reserved for 0 … lower bound, drawn as a broken axis

const PANELS = [
  {
    key: 'wage',
    title: 'Median hourly wage (real 2024 $)',
    short: 'Wage (2024 $)',
    nat: 'nat_median_wage',
    imm: 'imm_median_wage',
    ratio: 'wage_ratio',
    ratioTitle: 'Wage ratio, immigrant ÷ native ◆',
    valueDomain: 'view3_wage',
    fmt: (d) => `$${d}`,
  },
  {
    key: 'hours',
    title: 'Mean weekly hours',
    short: 'Hours',
    nat: 'nat_mean_hours',
    imm: 'imm_mean_hours',
    ratio: 'hours_ratio',
    ratioTitle: 'Hours ratio, immigrant ÷ native ◆',
    valueDomain: 'view3_hours',
    fmt: (d) => `${d} h`,
  },
];

export class View3 {
  constructor(el, sliderEl, boxEl, meta, rows, { onSelectYear }) {
    this.el = el;
    this.boxEl = boxEl;
    this.rows = rows;
    this.onSelectYear = onSelectYear;
    this.years = rows.map((r) => r.year);
    this.byYear = new Map(rows.map((r) => [r.year, r]));

    const { domains } = meta;
    this.x = d3.scaleLinear().domain([this.years[0] - 0.5, this.years[this.years.length - 1] + 0.5]);
    this.panels = PANELS.map((p) => {
      const [a, b] = domains[p.valueDomain];
      const step = gridStep(a, b);
      const n = Math.round((b - a) / step);
      const ratio = alignedRatioAxis(rows.map((r) => r[p.ratio]), n);
      return {
        ...p,
        vTicks: d3.range(n + 1).map((i) => +(a + i * step).toFixed(4)),
        rTicks: ratio.ticks,
        rFmt: ratio.format,
        yV: d3.scaleLinear().domain([a, b]).range([PANEL_H, 0]),
        yR: d3.scaleLinear().domain(ratio.domain).range([PANEL_H, 0]),
      };
    });

    // Immigrant share: bars start at 0, but the axis is broken between 0 and
    // a lower bound so year-to-year differences stay visible. Piecewise scale:
    // 0 -> bottom, sLo -> SHARE_STUB px above it, sHi -> top.
    const shares = rows.map((r) => r.imm_share).filter((v) => v != null);
    const sLo = Math.floor((d3.min(shares) - 0.003) * 100) / 100;
    const sHi = Math.ceil((d3.max(shares) + 0.003) * 100) / 100;
    this.shareBreak = sLo;
    this.yS = d3.scaleLinear().domain([0, sLo, sHi]).range([SHARE_H, SHARE_H - SHARE_STUB, 0]);
    this.sTicks = [0, ...d3.range(Math.round(sLo * 100), Math.round(sHi * 100) + 1).map((v) => v / 100)];

    this.svg = d3.select(el).append('svg');
    this.buildPatterns();
    this.g = this.svg.append('g').attr('transform', `translate(${M.left},${M.top})`);
    this.panelG = this.panels.map((_, i) => this.g.append('g')
      .attr('transform', `translate(0,${i * (PANEL_H + GAP)})`));
    this.shareTop = this.panels.length * (PANEL_H + GAP);
    this.shareG = this.g.append('g').attr('transform', `translate(0,${this.shareTop})`);
    this.overlay = this.g.append('g');

    this.slider = d3.select(sliderEl).append('svg');
    this.sg = this.slider.append('g').attr('transform', `translate(${M.left},0)`);
  }

  buildPatterns() {
    const p = this.svg.append('defs').append('pattern')
      .attr('id', 'hatch').attr('patternUnits', 'userSpaceOnUse')
      .attr('width', 6).attr('height', 6).attr('patternTransform', 'rotate(45)');
    p.append('rect').attr('width', 6).attr('height', 6).attr('fill', '#f6f5f2');
    p.append('line').attr('x1', 0).attr('y1', 0).attr('x2', 0).attr('y2', 6)
      .attr('stroke', '#d0d4d9').attr('stroke-width', 2);
  }

  // ------------------------------------------------------------------ chart
  render(year) {
    this.year = year;
    const W = widthOf(this.el, 1200);
    const iw = (this.iw = W - M.left - M.right);
    this.narrow = iw < 600;
    const yBot = this.shareTop + SHARE_H; // bottom of the last panel
    this.svg.attr('viewBox', `0 0 ${W} ${M.top + yBot + M.bottom}`);
    this.x.range([0, iw]);

    this.overlay.selectAll('*').remove();
    const xAxis = d3.axisBottom(this.x).tickValues(this.years).tickSizeOuter(0);
    this.panels.forEach((p, i) => {
      const g = this.panelG[i];
      g.selectAll('*').remove();
      this.drawMissing(g, PANEL_H);
      this.drawPanel(g, p);
      g.append('g').attr('class', 'axis').attr('transform', `translate(0,${PANEL_H})`)
        .call(xAxis.tickFormat(() => ''));
    });
    this.shareG.selectAll('*').remove();
    this.drawMissing(this.shareG, SHARE_H);
    this.drawSharePanel(this.shareG);
    this.shareG.append('g').attr('class', 'axis').attr('transform', `translate(0,${SHARE_H})`)
      .call(xAxis.tickFormat(this.yearLabel.bind(this)));

    // selected-year guide + click-to-select overlay ------------------------
    const yTop = -8;
    this.overlay.append('line').attr('class', 'year-guide').attr('y1', yTop).attr('y2', yBot);
    const step = iw / this.years.length;
    this.overlay.selectAll('rect.hit').data(this.years).join('rect')
      .attr('class', 'hit')
      .attr('x', (y) => this.x(y) - step / 2).attr('width', step)
      .attr('y', yTop).attr('height', yBot - yTop)
      .on('click', (_, y) => this.onSelectYear(y))
      .append('title').text((y) => `Show ${y}`);

    this.renderSlider();
    this.setYear(year);
  }

  /** Update only what depends on the selected year (no rebuild, so an
   * in-progress drag on the slider handle is not interrupted). */
  setYear(year, { fromDrag = false } = {}) {
    this.year = year;
    const x = this.x(year);
    this.g.selectAll('path.mark').attr('d', (d) => markD(d.kind, d.r.year === year));
    this.overlay.select('.year-guide').attr('x1', x).attr('x2', x);
    this.shareG.selectAll('rect.share-bar').classed('selected', (r) => r.year === year);
    const sel = this.byYear.get(year);
    this.shareG.select('.share-value')
      .style('display', sel?.data_available ? null : 'none')
      .attr('x', x).attr('y', sel?.data_available ? this.yS(sel.imm_share) - 5 : 0)
      .text(sel?.data_available ? fmt.pct(sel.imm_share) : '');

    this.sg.selectAll('.slider-tick')
      .classed('active', (r) => r.year === year)
      .select('text')
      .text((r) => (this.narrow && r.year % 2 === 0 && r.year !== year ? '' : this.yearLabel(r.year)));
    this.handle.attr('aria-valuenow', year).select('text').text(year);
    if (!fromDrag) {
      this.handle.interrupt().transition().duration(200)
        .attr('transform', `translate(${x},${this.trackY})`);
    }
    this.renderBox(year);
  }

  /** Full year, or the short '09 form when the chart is narrow. */
  yearLabel(y) {
    return this.narrow ? `'${String(y).slice(2)}` : String(y);
  }

  drawMissing(g, h) {
    const missing = this.rows.filter((r) => !r.data_available);
    const step = this.iw / this.years.length;
    g.selectAll('rect.missing-band').data(missing).join('rect')
      .attr('class', 'missing-band')
      .attr('x', (r) => this.x(r.year) - step / 2).attr('width', step)
      .attr('y', 0).attr('height', h);
    g.selectAll('text.missing-label').data(missing).join('text')
      .attr('class', 'missing-label').attr('text-anchor', 'middle')
      .attr('x', (r) => this.x(r.year)).attr('y', 12)
      .text('no data');
  }

  /** Bottom panel: immigrant share of all employees, bars from 0. */
  drawSharePanel(g) {
    const { iw, narrow } = this;
    g.append('g').attr('class', 'gridline')
      .call(d3.axisLeft(this.yS).tickValues(this.sTicks.slice(1)).tickSize(-iw).tickFormat(''));
    const bw = (iw / this.years.length) * 0.56;
    g.append('g').selectAll('rect')
      .data(this.rows.filter((r) => r.data_available))
      .join('rect')
      .attr('class', 'share-bar')
      .attr('x', (r) => this.x(r.year) - bw / 2).attr('width', bw)
      .attr('y', (r) => this.yS(r.imm_share))
      .attr('height', (r) => SHARE_H - this.yS(r.imm_share));
    g.append('text').attr('class', 'share-value').attr('text-anchor', 'middle');
    g.append('g').attr('class', 'axis')
      .call(d3.axisLeft(this.yS).tickValues(this.sTicks).tickFormat(d3.format('.0%')));

    // axis break: a torn strip across the panel and a // mark on the axis
    const yb = SHARE_H - SHARE_STUB / 2;
    const zig = (y0) => {
      const pts = [];
      for (let x = -6, i = 0; x <= iw + 6; x += 5, i += 1) pts.push([x, y0 + (i % 2 ? 1.2 : -1.2)]);
      return pts;
    };
    const half = 1.8; // half the gap between the two wavy edges
    const top = zig(yb - half);
    const bottom = zig(yb + half);
    g.append('path').attr('class', 'axis-break')
      .attr('d', `M${top.map((p) => p.join(',')).join('L')}L${bottom.reverse().map((p) => p.join(',')).join('L')}Z`);
    g.append('path').attr('class', 'axis-break-edge').attr('d', d3.line()(zig(yb - half)));
    g.append('path').attr('class', 'axis-break-edge').attr('d', d3.line()(zig(yb + half)));
    const label = g.append('text').attr('class', 'panel-label').attr('x', -M.left + 2).attr('y', -12)
      .text(narrow ? 'Immigrant share' : 'Immigrant share of all employees');
    label.append('tspan').attr('class', 'panel-note')
      .text(`  · bars start at 0%; axis broken between 0% and ${Math.round(this.shareBreak * 100)}%`);
  }

  drawPanel(g, p) {
    const { iw, narrow } = this;
    const { yV, yR } = p;
    // left and right ticks share one set of gridlines
    g.append('g').attr('class', 'gridline').call(d3.axisLeft(yV).tickValues(p.vTicks).tickSize(-iw).tickFormat(''));

    // parity reference (immigrant = native) on the ratio axis
    const [r0, r1] = yR.domain();
    if (r0 <= 1 && r1 >= 1) {
      g.append('line').attr('class', 'parity').attr('x1', 0).attr('x2', iw)
        .attr('y1', yR(1)).attr('y2', yR(1));
      g.append('text').attr('class', 'parity-label').attr('x', iw - 4).attr('y', yR(1) + 11)
        .attr('text-anchor', 'end').text('ratio = 1 (parity)');
    }

    g.append('g').attr('class', 'axis').call(d3.axisLeft(yV).tickValues(p.vTicks).tickFormat(p.fmt));
    g.append('g').attr('class', 'axis ratio-axis').attr('transform', `translate(${iw},0)`)
      .call(d3.axisRight(yR).tickValues(p.rTicks).tickFormat(p.rFmt));
    g.append('text').attr('class', 'panel-label').attr('x', -M.left + 2).attr('y', -12)
      .text(narrow ? p.short : p.title);
    g.append('text').attr('class', 'axis-title ratio-title').attr('x', iw + M.right - 4).attr('y', -12)
      .attr('text-anchor', 'end').text(narrow ? 'Ratio ◆' : p.ratioTitle);

    const series = [
      { kind: 'ratio', field: p.ratio, y: yR },
      { kind: 'nat', field: p.nat, y: yV },
      { kind: 'imm', field: p.imm, y: yV },
    ];
    for (const s of series) {
      const line = d3.line().x((r) => this.x(r.year)).y((r) => s.y(r[s.field]))
        .defined((r) => r.data_available && r[s.field] != null);
      g.append('path').attr('class', `series thin ${s.kind}`).attr('d', line(this.rows));
    }
    for (const s of series) {
      g.append('g').selectAll('path')
        .data(this.rows.filter((r) => r.data_available).map((r) => ({ r, kind: s.kind })))
        .join('path')
        .attr('class', `mark ${s.kind}`)
        .attr('d', (d) => markD(d.kind, false))
        .attr('transform', (d) => `translate(${this.x(d.r.year)},${s.y(d.r[s.field])})`);
    }
  }

  // ----------------------------------------------------------------- slider
  renderSlider() {
    // Same width and left margin as the chart, so each year on the slider
    // sits exactly under the same year in the panels above.
    const W = widthOf(this.el, 1200);
    const iw = this.iw;
    const year = this.year;
    this.slider.attr('viewBox', `0 0 ${W} ${SLIDER_H}`);
    this.sg.attr('transform', `translate(${M.left},0)`);
    this.sg.selectAll('*').remove();

    const trackY = (this.trackY = 22);
    const x0 = this.x(this.years[0]);
    const x1 = this.x(this.years[this.years.length - 1]);
    const toYear = (px) => {
      const yr = Math.round(this.x.invert(px));
      return Math.max(this.years[0], Math.min(this.years[this.years.length - 1], yr));
    };

    // wide transparent hit area so the whole strip is clickable / draggable
    this.sg.append('rect').attr('class', 'slider-hit')
      .attr('x', -10).attr('width', iw + 20).attr('y', 0).attr('height', SLIDER_H);
    // one uniform track: both sides of the handle look the same
    this.sg.append('line').attr('class', 'slider-track').attr('x1', x0).attr('x2', x1).attr('y1', trackY).attr('y2', trackY);

    const tick = this.sg.append('g').selectAll('g').data(this.rows).join('g')
      .attr('class', (r) => `slider-tick${r.data_available ? '' : ' missing'}`)
      .attr('transform', (r) => `translate(${this.x(r.year)},0)`);
    tick.append('line').attr('y1', trackY + 6).attr('y2', trackY + 11);
    tick.append('text').attr('y', trackY + 25).attr('text-anchor', 'middle')
      .on('click', (_, r) => this.onSelectYear(r.year));

    // draggable handle ("button") showing the current year
    const handle = this.sg.append('g').attr('class', 'handle')
      .attr('transform', `translate(${this.x(year)},${trackY})`)
      .attr('tabindex', 0).attr('role', 'slider')
      .attr('aria-label', 'Year').attr('aria-valuemin', this.years[0])
      .attr('aria-valuemax', this.years[this.years.length - 1]).attr('aria-valuenow', year);
    handle.append('rect').attr('x', -24).attr('y', -12).attr('width', 48).attr('height', 24).attr('rx', 12);
    handle.append('text').attr('text-anchor', 'middle').attr('dy', '0.35em').text(year);
    this.handle = handle;

    const drag = d3.drag()
      .container(this.sg.node())
      .on('start drag', (ev) => {
        const px = Math.max(x0, Math.min(x1, ev.x));
        // follow the pointer smoothly, snap the value to the nearest year
        handle.interrupt().attr('transform', `translate(${px},${trackY})`);
        const yr = toYear(px);
        if (yr !== this.year) this.onSelectYear(yr, { fromDrag: true });
      })
      .on('end', () => this.handle.transition().duration(150)
        .attr('transform', `translate(${this.x(this.year)},${trackY})`));
    this.sg.select('.slider-hit').call(drag);
    handle.call(drag);

    handle.on('keydown', (ev) => {
      const i = this.years.indexOf(this.year);
      let next = null;
      if (ev.key === 'ArrowLeft' || ev.key === 'ArrowDown') next = this.years[Math.max(0, i - 1)];
      if (ev.key === 'ArrowRight' || ev.key === 'ArrowUp') next = this.years[Math.min(this.years.length - 1, i + 1)];
      if (ev.key === 'Home') next = this.years[0];
      if (ev.key === 'End') next = this.years[this.years.length - 1];
      if (next != null) {
        ev.preventDefault();
        this.onSelectYear(next);
      }
    });
  }

  // ------------------------------------------------------------- value box
  previousAvailable(year) {
    for (let y = year - 1; y >= this.years[0]; y -= 1) {
      const r = this.byYear.get(y);
      if (r?.data_available) return r;
    }
    return null;
  }

  nearestAvailable(year) {
    return this.previousAvailable(year)
      ?? this.years.map((y) => this.byYear.get(y)).find((r) => r?.data_available && r.year > year)
      ?? null;
  }

  renderBox(year) {
    const r = this.byYear.get(year);
    const box = d3.select(this.boxEl);
    if (!r || !r.data_available) {
      // Lay out a neighbouring year invisibly underneath the message so the box keeps
      // exactly the same height as the years around it (no jump while sliding).
      const ghost = this.nearestAvailable(year);
      box.html(`
        ${ghost ? `<div class="yb-ghost" aria-hidden="true">${this.statsHtml(ghost, year)}</div>` : ''}
        <div class="yb-missing-layer">
          <div class="yb-head"><span class="yb-year">${year}</span></div>
          <div class="yb-missing">No standard 1-year file was released for 2020 (pandemic data-collection
          disruption; only experimental weights were published), so the lines are broken here.
          Drag the slider to another year.</div>
        </div>`);
      return;
    }
    box.html(this.statsHtml(r, year));
  }

  statsHtml(r, year) {
    const prev = this.previousAvailable(r.year);
    const delta = (field, digits, unit = '', scale = 1) => {
      if (!prev || r[field] == null || prev[field] == null) return '';
      return `<span class="yb-d">${fmt.signed((r[field] - prev[field]) * scale, digits, unit)} vs ${prev.year}</span>`;
    };
    const stat = (k, v, d = '') => `<div class="yb-stat"><span class="yb-k">${k}</span><span class="yb-v">${v}${d}</span></div>`;

    const exact = r.nat_median_wage_exact != null
      ? `Robustness (exact weeks worked, 2019+): native ${fmt.wage(r.nat_median_wage_exact)}, immigrant ${fmt.wage(r.imm_median_wage_exact)}.`
      : 'Weeks worked estimated from interval midpoints for all years.';

    return `
      <div class="yb-head">
        <span class="yb-year">${year}</span>
        <span class="yb-note">Wages in real 2024 dollars · ${exact}</span>
      </div>
      <div class="yb-groups">
        <div class="yb-group nat">
          <h3>Native-born employees</h3>
          ${stat('Mean weekly hours', fmt.hours2(r.nat_mean_hours), delta('nat_mean_hours', 2, ' h'))}
          ${stat('Median hourly wage', fmt.wage(r.nat_median_wage), delta('nat_median_wage', 2))}
          ${stat('Working 50+ h/week', fmt.pct(r.nat_share_50plus_hours))}
          ${stat('Respondents (n)', fmt.int(r.nat_n))}
        </div>
        <div class="yb-group imm">
          <h3>Immigrant employees</h3>
          ${stat('Mean weekly hours', fmt.hours2(r.imm_mean_hours), delta('imm_mean_hours', 2, ' h'))}
          ${stat('Median hourly wage', fmt.wage(r.imm_median_wage), delta('imm_median_wage', 2))}
          ${stat('Working 50+ h/week', fmt.pct(r.imm_share_50plus_hours))}
          ${stat('Share of employees', fmt.pct(r.imm_share), delta('imm_share', 1, ' pp', 100))}
          ${stat('Estimated number', `≈ ${r.imm_weighted_n_millions.toFixed(1)} million`)}
          ${stat('Respondents (n)', fmt.int(r.imm_n))}
        </div>
        <div class="yb-group ratio">
          <h3>Immigrant vs native</h3>
          ${stat('Hours ratio (imm ÷ native)', r.hours_ratio.toFixed(3), delta('hours_ratio', 3))}
          ${stat('Wage ratio (imm ÷ native)', r.wage_ratio.toFixed(3), delta('wage_ratio', 3))}
          ${stat('Hours gap (imm − native)', fmt.signed(r.hours_gap, 2, ' h'))}
          ${stat('Wage gap (imm − native)', fmt.signed(r.wage_gap, 2).replace(/^([+−±])/, '$1$'))}
          ${stat('Working 50+ h/week (gap)', fmt.signed((r.imm_share_50plus_hours - r.nat_share_50plus_hours) * 100, 1, ' pp'))}
        </div>
      </div>`;
  }

  resize() {
    this.render(this.year);
  }
}
