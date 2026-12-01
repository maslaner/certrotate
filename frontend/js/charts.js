// Hand-written SVG charts. Colours come from CSS tokens through classes (see css/pages.css, .c-*).
import { h, svgEl } from './ui.js';
import { fmtNum } from './format.js';

export function legend(items) {
  return h('ul', { class: 'legend' }, items.map((i) => h('li', null, h('span', { class: `swatch c-fill-${i.tone}`, 'aria-hidden': 'true' }), h('span', { class: 'legend-label' }, i.label), h('span', { class: 'legend-val num' }, fmtNum(i.value)))));
}

// Donut. segments: [{label, value, tone}], returns element with svg + legend.
export function donut({ segments, total, centerLabel, ariaLabel }) {
  const R = 38; const C = 2 * Math.PI * R;
  const sum = segments.reduce((a, s) => a + s.value, 0);
  const desc = segments.map((s) => `${s.label}: ${s.value}`).join(', ');
  const svg = svgEl('svg', { viewBox: '0 0 100 100', class: 'donut', role: 'img', 'aria-label': `${ariaLabel}: ${desc}` }, svgEl('title', null, `${ariaLabel}: ${desc}`),
    svgEl('circle', { cx: 50, cy: 50, r: R, fill: 'none', 'stroke-width': 12, class: 'c-stroke-track' }));
  let offset = 0;
  if (sum > 0) {
    segments.filter((s) => s.value > 0).forEach((s) => {
      const len = (s.value / sum) * C;
      svg.appendChild(svgEl('circle', { cx: 50, cy: 50, r: R, fill: 'none', 'stroke-width': 12, class: `c-stroke-${s.tone}`, 'stroke-dasharray': `${Math.max(len - 1, 0.5)} ${C - Math.max(len - 1, 0.5)}`, 'stroke-dashoffset': -offset, transform: 'rotate(-90 50 50)' }, svgEl('title', null, `${s.label}: ${s.value}`)));
      offset += len;
    });
  }
  svg.appendChild(svgEl('text', { x: 50, y: 49, 'text-anchor': 'middle', class: 'donut-num' }, String(total)));
  svg.appendChild(svgEl('text', { x: 50, y: 62, 'text-anchor': 'middle', class: 'donut-cap' }, centerLabel));
  return h('div', { class: 'donut-wrap' }, svg, legend(segments));
}

// Vertical columns with HTML labels underneath so text stays crisp at any width.
export function columns({ items, height = 120, ariaLabel, thin }) {
  const max = Math.max(1, ...items.map((i) => i.value));
  const n = items.length;
  const W = n * 20;
  const desc = items.map((i) => `${i.title || i.label}: ${i.value}`).join(', ');
  const svg = svgEl('svg', { viewBox: `0 0 ${W} ${height}`, preserveAspectRatio: 'none', class: 'cols-svg', role: 'img', 'aria-label': `${ariaLabel}: ${desc}`, style: { height: height + 'px' } }, svgEl('title', null, `${ariaLabel}: ${desc}`));
  [0.5, 1].forEach((f) => svg.appendChild(svgEl('line', { x1: 0, x2: W, y1: height - height * f * 0.9, y2: height - height * f * 0.9, class: 'c-grid', 'vector-effect': 'non-scaling-stroke' })));
  items.forEach((i, idx) => {
    const bh = i.value > 0 ? Math.max(2, (i.value / max) * height * 0.9) : 0;
    const bw = thin ? 8 : 12;
    svg.appendChild(svgEl('rect', { x: idx * 20 + (20 - bw) / 2, y: height - bh, width: bw, height: bh, rx: 1.5, class: `c-fill-${i.tone || 'accent'}` }, svgEl('title', null, `${i.title || i.label}: ${i.value}`)));
  });
  svg.appendChild(svgEl('line', { x1: 0, x2: W, y1: height - 0.5, y2: height - 0.5, class: 'c-axis', 'vector-effect': 'non-scaling-stroke' }));
  const vals = h('div', { class: 'cols-vals', style: { gridTemplateColumns: `repeat(${n}, 1fr)` }, 'aria-hidden': 'true' }, items.map((i) => h('span', { class: 'num' }, i.value || '')));
  const labels = h('div', { class: 'cols-labels', style: { gridTemplateColumns: `repeat(${n}, 1fr)` }, 'aria-hidden': 'true' }, items.map((i) => h('span', { title: i.title || i.label }, i.label)));
  return h('div', { class: 'cols' }, vals, svg, labels);
}

// Horizontal bar rows: HTML label + svg bar + value.
export function barRows({ rows, max, ariaLabel, tone = 'accent' }) {
  const m = max || Math.max(1, ...rows.map((r) => r.value));
  return h('ul', { class: 'barrows', 'aria-label': ariaLabel }, rows.map((r) => h('li', null,
    h('span', { class: 'barrow-label', title: r.label }, r.href ? h('a', { href: r.href }, r.label) : r.label),
    svgEl('svg', { viewBox: '0 0 100 8', preserveAspectRatio: 'none', class: 'barrow-svg', role: 'img', 'aria-label': `${r.label}: ${r.value}` }, svgEl('title', null, `${r.label}: ${r.value}`),
      svgEl('rect', { x: 0, y: 0, width: 100, height: 8, rx: 1.5, class: 'c-fill-track' }), r.value > 0 ? svgEl('rect', { x: 0, y: 0, width: Math.max(1.5, (r.value / m) * 100), height: 8, rx: 1.5, class: `c-fill-${r.tone || tone}` }) : null),
    h('span', { class: 'barrow-val num' }, fmtNum(r.value)))));
}

export function sparkline({ values, ariaLabel, height = 32 }) {
  const max = Math.max(1, ...values);
  const n = values.length;
  const pts = values.map((v, i) => [(i / Math.max(1, n - 1)) * 100, height - 3 - (v / max) * (height - 8)]);
  const line = pts.map((p) => p.map((x) => x.toFixed(2)).join(',')).join(' ');
  return svgEl('svg', { viewBox: `0 0 100 ${height}`, preserveAspectRatio: 'none', class: 'spark', role: 'img', 'aria-label': `${ariaLabel}: ${values.join(', ')}`, style: { height: height + 'px' } }, svgEl('title', null, `${ariaLabel}: ${values.join(', ')}`),
    svgEl('polygon', { points: `0,${height} ${line} 100,${height}`, class: 'c-fill-accent-soft' }),
    svgEl('polyline', { points: line, fill: 'none', class: 'c-line-accent', 'vector-effect': 'non-scaling-stroke' }));
}

// Single stacked bar (parts of a whole) with legend.
export function stacked({ segments, ariaLabel }) {
  const sum = segments.reduce((a, s) => a + s.value, 0) || 1;
  let x = 0;
  const desc = segments.map((s) => `${s.label}: ${s.value}`).join(', ');
  const svg = svgEl('svg', { viewBox: '0 0 100 10', preserveAspectRatio: 'none', class: 'stacked', role: 'img', 'aria-label': `${ariaLabel}: ${desc}` }, svgEl('title', null, `${ariaLabel}: ${desc}`),
    svgEl('rect', { x: 0, y: 0, width: 100, height: 10, rx: 2, class: 'c-fill-track' }));
  segments.filter((s) => s.value > 0).forEach((s) => {
    const w = (s.value / sum) * 100;
    svg.appendChild(svgEl('rect', { x, y: 0, width: Math.max(0, w - 0.4), height: 10, class: `c-fill-${s.tone}` }, svgEl('title', null, `${s.label}: ${s.value}`)));
    x += w;
  });
  return h('div', { class: 'stacked-wrap' }, svg, legend(segments));
}
