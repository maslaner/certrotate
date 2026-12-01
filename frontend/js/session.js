// Session and shared app-level actions (kept out of main.js so pages can import them without cycles).
import { api, ApiError } from './api.js';
import { state, set } from './store.js';
import { detectLang } from './i18n.js';

export function applyTheme(theme = state.theme) {
  const root = document.documentElement;
  if (theme === 'light' || theme === 'dark') root.dataset.theme = theme; else delete root.dataset.theme;
}

export function applyLang(lang = state.lang) {
  document.documentElement.lang = lang || detectLang();
}

export function applyPrefs(p = {}) {
  const patch = {};
  if (p.language === 'tr' || p.language === 'en') patch.lang = p.language;
  if (typeof p.timezone === 'string') patch.timezone = p.timezone;
  if (p.landing) patch.landing = p.landing;
  if (p.date_format) patch.dateFormat = p.date_format;
  set(patch);
  applyLang();
}

export async function savePrefs(patch) {
  const body = {};
  if ('lang' in patch) body.language = patch.lang;
  if ('timezone' in patch) body.timezone = patch.timezone;
  if ('landing' in patch) body.landing = patch.landing;
  if ('dateFormat' in patch) body.date_format = patch.dateFormat;
  set(patch);
  applyLang();
  if (state.user && Object.keys(body).length) {
    try { await api.put('/api/auth/prefs', body); } catch (e) { /* local preference still applies */ }
  }
}

export async function loadAuthConfig() {
  try { set({ authConfig: await api.get('/api/auth/config') }); } catch (e) { set({ authConfig: { mode: 'local', local_fallback: false } }); }
}

export async function bootstrap() {
  await loadAuthConfig();
  try {
    const me = await api.get('/api/auth/me', null, { quiet401: true });
    set({ user: { username: me.username, display: me.display, roles: me.roles, role: me.role, source: me.source, mfa_enroll_required: !!me.mfa_enroll_required } });
    applyPrefs(me.prefs || {});
    await Promise.all([refreshClusters(), refreshQueue()]);
    return true;
  } catch (e) {
    if (e instanceof ApiError && e.status === 401) return false;
    throw e;
  }
}

async function enter(res) {
  set({ user: res.user });
  applyPrefs(res.prefs || {});
  await Promise.all([refreshClusters(), refreshQueue()]);
  return res;
}

// Resolves with `{ mfa_required, mfa_token }` when a second factor is needed; call mfaLogin() next.
export async function login(username, password) {
  const res = await api.post('/api/auth/login', { username, password }, { quiet401: true });
  return res.mfa_required ? res : enter(res);
}

export async function mfaLogin(mfaToken, code) {
  return enter(await api.post('/api/auth/mfa', { mfa_token: mfaToken, code }, { quiet401: true }));
}

export async function logout() {
  let res = null;
  try { res = await api.post('/api/auth/logout', {}); } catch (e) { /* ignore */ }
  set({ user: null, pending: 0 });
  if (res && res.logout_url) location.assign(res.logout_url);   // identity provider ends its own session too
}

export async function refreshClusters() {
  try {
    const res = await api.get('/api/clusters');
    const list = (res.clusters || []).filter((c) => !(c.id === 'default' && c.source === 'env' && !c.server && !c.last_run));
    set({ clusters: list, clusterMeta: res });
    if (state.cluster && !list.some((c) => c.id === state.cluster)) set({ cluster: '' });
  } catch (e) { /* surfaced by pages */ }
}

export async function refreshQueue() {
  try {
    const res = await api.get('/api/queue/summary');
    set({ pending: (res.counts && res.counts.AwaitingApproval) || 0 });
  } catch (e) { /* ignore */ }
}
