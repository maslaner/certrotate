// Hash router: #/segment/segment?query. Filters live in the query so links are shareable.
const listeners = new Set();

export function parse(hash = location.hash) {
  const raw = hash.replace(/^#/, '') || '/';
  const [p, q = ''] = raw.split('?');
  const segments = p.split('/').filter(Boolean).map((s) => { try { return decodeURIComponent(s); } catch (e) { return s; } });
  const query = {};
  new URLSearchParams(q).forEach((v, k) => { query[k] = v; });
  return { path: '/' + segments.join('/'), segments, query, raw };
}

export function href(path, query) {
  const qs = query ? new URLSearchParams(Object.entries(query).filter(([, v]) => v !== '' && v !== null && v !== undefined)).toString() : '';
  return '#' + path + (qs ? '?' + qs : '');
}

export const enc = (s) => encodeURIComponent(s);

export function navigate(path, query, opts = {}) {
  const target = href(path, query);
  if (opts.replace) { history.replaceState(null, '', target); notify(); return; }
  if (location.hash === target) notify(); else location.hash = target;
}

// Update the query without re-mounting the page (used by list filters).
export function replaceQuery(query) {
  const cur = parse();
  history.replaceState(null, '', href(cur.path, query));
}

export function onRoute(fn) { listeners.add(fn); return () => listeners.delete(fn); }
function notify() { const r = parse(); listeners.forEach((fn) => fn(r)); }
window.addEventListener('hashchange', notify);
export const start = notify;
export const current = () => parse();
