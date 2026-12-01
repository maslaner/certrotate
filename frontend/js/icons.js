// Small stroke icon set, 16px grid. Paths are static; no markup is parsed from strings.
const NS = 'http://www.w3.org/2000/svg';

const P = {
  dashboard: ['M2.5 2.5h4.5v5H2.5zM9 2.5h4.5v3H9zM9 7.5h4.5v6H9zM2.5 9.5H7v4H2.5z'],
  certificate: ['M3 2.5h10v7.5H3z', 'M5.5 5.2h5M5.5 7.4h3', 'M6 10v3.5l2-1.1 2 1.1V10'],
  renew: ['M13 8a5 5 0 1 1-1.6-3.7', 'M13 2.8v3h-3'],
  approve: ['M8 14a6 6 0 1 0 0-12 6 6 0 0 0 0 12z', 'M5.4 8.2l1.8 1.8 3.4-3.6'],
  policy: ['M8 1.8l5.2 1.9v4.2c0 2.9-2.2 5-5.2 6.3-3-1.3-5.2-3.4-5.2-6.3V3.7z', 'M5.6 7.8l1.8 1.6 3-3.2'],
  bell: ['M4 11V7.2a4 4 0 0 1 8 0V11l1.2 1.5H2.8z', 'M6.5 14.2h3'],
  audit: ['M4 2.5h8v11H4z', 'M6.2 5.2h3.6M6.2 7.6h3.6M6.2 10h2'],
  settings: ['M2.5 4.5h6M11.5 4.5h2M2.5 8h2M7.5 8h6M2.5 11.5h7M12.5 11.5h1', 'M10 4.5m-1.5 0a1.5 1.5 0 1 0 3 0 1.5 1.5 0 1 0-3 0', 'M5.8 8m-1.5 0a1.5 1.5 0 1 0 3 0 1.5 1.5 0 1 0-3 0', 'M11 11.5m-1.5 0a1.5 1.5 0 1 0 3 0 1.5 1.5 0 1 0-3 0'],
  calendar: ['M2.5 3.5h11v10h-11z', 'M2.5 6.5h11M5.5 2v3M10.5 2v3'],
  bookmark: ['M4 2.5h8v11L8 10.800 4 13.500z'],
  tag: ['M2.500 2.500h5.500l6 6-5.500 5.500-6-6z', 'M5.500 5.500v.1'],
  note: ['M3 2.500h10v8L9.500 14H3z', 'M9.500 14v-3.500H13', 'M5.500 6h5M5.500 8.500h3'],
  search: ['M7 12a5 5 0 1 0 0-10 5 5 0 0 0 0 10z', 'M10.8 10.8L14 14'],
  plus: ['M8 3v10M3 8h10'],
  minus: ['M3 8h10'],
  x: ['M3.5 3.5l9 9M12.5 3.5l-9 9'],
  check: ['M3 8.5l3.2 3.2L13 4.8'],
  'chevron-down': ['M4 6l4 4 4-4'],
  'chevron-up': ['M4 10l4-4 4 4'],
  'chevron-right': ['M6 3.5L10.5 8 6 12.5'],
  'chevron-left': ['M10 3.5L5.5 8l4.5 4.5'],
  menu: ['M2.5 4h11M2.5 8h11M2.5 12h11'],
  user: ['M8 7.8a2.9 2.9 0 1 0 0-5.8 2.9 2.9 0 0 0 0 5.8z', 'M2.5 14c.4-2.9 2.6-4.4 5.5-4.4s5.1 1.5 5.5 4.4'],
  logout: ['M6.5 2.5h-3.5v11h3.5', 'M10 5l3 3-3 3M13 8H6'],
  download: ['M8 2.2v8', 'M4.7 7.2L8 10.5l3.3-3.3', 'M2.5 13.5h11'],
  upload: ['M8 10.5v-8', 'M4.7 5.5L8 2.2l3.3 3.3', 'M2.5 13.5h11'],
  copy: ['M5.5 5.5h8v8h-8z', 'M2.5 10.5v-8h8'],
  trash: ['M3 4.5h10M6.5 4.5V3h3v1.5', 'M4.4 4.5l.6 9h6l.6-9', 'M7 7v4M9 7v4'],
  edit: ['M2.5 13.5l.7-3.2 7.3-7.3 2.5 2.5-7.3 7.3z', 'M9 4.5l2.5 2.5'],
  alert: ['M8 2.2l6.3 11H1.7z', 'M8 6.5v3M8 11.6v.1'],
  info: ['M8 14a6 6 0 1 0 0-12 6 6 0 0 0 0 12z', 'M8 7.4V11M8 5.2v.1'],
  clock: ['M8 14a6 6 0 1 0 0-12 6 6 0 0 0 0 12z', 'M8 4.6V8l2.4 1.4'],
  play: ['M5 3.2v9.6L12.6 8z'],
  pause: ['M5.5 3v10M10.5 3v10'],
  filter: ['M2.2 3h11.6L9.4 8.4V13l-2.8-1.4V8.4z'],
  external: ['M9 2.5h4.5V7', 'M13.5 2.5l-6 6', 'M11.5 9v4.5h-9v-9H7'],
  lock: ['M3.8 7h8.4v6.5H3.8z', 'M5.5 7V5.2a2.5 2.5 0 0 1 5 0V7'],
  key: ['M10.2 6.2a3 3 0 1 0-2.4 2.9L2.5 14.2v-2h2v-2h2l1.4-1.4', 'M10.4 4.2v.1'],
  server: ['M2.5 3h11v4h-11zM2.5 9h11v4h-11z', 'M5 5h.1M5 11h.1'],
  globe: ['M8 14a6 6 0 1 0 0-12 6 6 0 0 0 0 12z', 'M2 8h12', 'M8 2c1.8 1.7 2.7 3.7 2.7 6S9.800 12.300 8 14c-1.800-1.700-2.700-3.700-2.700-6S6.200 3.700 8 2z'],
  rollback: ['M3 8a5 5 0 1 1 1.6 3.7', 'M3 13.200v-3h3'],
  send: ['M14 2L7 9', 'M14 2l-4.500 12-2.500-5.500L1.500 6z'],
  sun: ['M8 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6z', 'M8 1.500v1.500M8 13v1.500M1.500 8H3M13 8h1.500M3.400 3.400l1 1M11.600 11.600l1 1M3.400 12.600l1-1M11.600 4.400l1-1'],
  moon: ['M13.500 9.500A5.500 5.500 0 0 1 6.500 2.500a5.500 5.500 0 1 0 7 7z'],
  monitor: ['M2 3h12v8H2z', 'M6 14h4M8 11v3'],
  more: ['M3.500 8h.1M8 8h.1M12.500 8h.1'],
  layers: ['M8 2L14 5.500 8 9 2 5.500z', 'M2 8.500L8 12l6-3.500'],
  ban: ['M8 14a6 6 0 1 0 0-12 6 6 0 0 0 0 12z', 'M3.800 3.800l8.400 8.400'],
  sort: ['M5 3v10M2.800 5.200L5 3l2.200 2.200', 'M11 13V3M8.800 10.800L11 13l2.200-2.200'],
  list: ['M5.500 4h8M5.500 8h8M5.500 12h8', 'M2.500 4h.1M2.500 8h.1M2.500 12h.1'],
  shield: ['M8 1.800l5.200 1.900v4.200c0 2.900-2.200 5-5.200 6.300-3-1.300-5.200-3.400-5.200-6.300V3.700z'],
  link: ['M6.800 9.200a2.800 2.800 0 0 0 4 0l2-2a2.800 2.800 0 0 0-4-4l-.6.600', 'M9.200 6.800a2.800 2.800 0 0 0-4 0l-2 2a2.800 2.800 0 0 0 4 4l.6-.6'],
  database: ['M3 4.200c0 1 2.200 1.800 5 1.800s5-.8 5-1.800S10.800 2.500 8 2.500 3 3.200 3 4.200z', 'M3 4.200v7.600c0 1 2.200 1.700 5 1.700s5-.7 5-1.700V4.200', 'M3 8c0 1 2.200 1.800 5 1.800S13 9 13 8']
};

export function icon(name, opts = {}) {
  const size = opts.size || 16;
  const svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', '0 0 16 16');
  svg.setAttribute('width', size);
  svg.setAttribute('height', size);
  svg.setAttribute('fill', 'none');
  svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-width', opts.stroke || '1.5');
  svg.setAttribute('stroke-linecap', 'round');
  svg.setAttribute('stroke-linejoin', 'round');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');
  svg.classList.add('icon');
  if (opts.class) opts.class.split(' ').forEach((c) => svg.classList.add(c));
  for (const d of P[name] || P.info) {
    const p = document.createElementNS(NS, 'path');
    p.setAttribute('d', d);
    svg.appendChild(p);
  }
  return svg;
}

export const hasIcon = (n) => n in P;
