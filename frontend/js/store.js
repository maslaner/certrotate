// Tiny state container with pub/sub. Only UI preferences are persisted (localStorage, never tokens).
const KEY = 'cr.prefs';

function load() {
  try { return JSON.parse(localStorage.getItem(KEY) || '{}') || {}; } catch (e) { return {}; }
}

const saved = load();

export const state = {
  user: null,
  authConfig: null,
  lang: saved.lang || null,
  theme: saved.theme || 'auto',
  timezone: saved.timezone || '',
  dateFormat: saved.dateFormat || 'auto',
  landing: saved.landing || 'dashboard',
  cluster: saved.cluster || '',
  clusters: [],
  clusterMeta: null,
  pending: 0,
  ready: false,
};

const subs = new Set();

export function subscribe(fn) { subs.add(fn); return () => subs.delete(fn); }

export function set(patch) {
  const changed = Object.keys(patch).filter((k) => state[k] !== patch[k]);
  Object.assign(state, patch);
  if (changed.some((k) => ['lang', 'theme', 'timezone', 'dateFormat', 'landing', 'cluster'].includes(k))) persist();
  if (changed.length) subs.forEach((fn) => { try { fn(changed); } catch (e) { console.error(e); } });
}

function persist() {
  try {
    localStorage.setItem(KEY, JSON.stringify({ lang: state.lang, theme: state.theme, timezone: state.timezone, dateFormat: state.dateFormat, landing: state.landing, cluster: state.cluster }));
  } catch (e) { /* storage unavailable */ }
}

const CAPS = { viewer: ['read'], operator: ['read', 'operate'], approver: ['read', 'approve'], admin: ['read', 'operate', 'approve', 'admin'] };

export function can(cap) {
  const roles = (state.user && state.user.roles) || [];
  return roles.some((r) => (CAPS[r] || []).includes(cap));
}

export const isAdmin = () => can('admin');
