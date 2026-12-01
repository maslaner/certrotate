// fetch wrapper: same-origin cookie session, JSON, CSRF header on writes, normalized errors.
import { has, t } from './i18n.js';

const BASE = (typeof window !== 'undefined' && window.CERTROTATE_API) || '';

export class ApiError extends Error {
  constructor(status, message, details, code, params) {
    super(message);
    this.status = status;
    this.details = details || [];
    this.code = code || '';
    this.params = params || {};
    this.detail = message; // original server text; normalize() may replace `message` with a translation
  }
}

let onUnauthorized = null;
let reachable = true;
// Tell the shell whether the server answers; it shows or hides the offline banner.
function netState(ok) {
  if (ok === reachable) return;
  reachable = ok;
  window.dispatchEvent(new CustomEvent('cr:net', { detail: { ok } }));
}
export function setUnauthorizedHandler(fn) { onUnauthorized = fn; }

function normalize(status, data, text) {
  let message = '';
  let details = [];
  const d = data && data.detail !== undefined ? data.detail : null;
  if (typeof d === 'string') message = d;
  else if (Array.isArray(d)) {
    details = d.map((e) => ({ field: Array.isArray(e.loc) ? e.loc.filter((x) => x !== 'body').join('.') : '', message: e.msg || String(e) }));
    message = details.map((e) => (e.field ? `${e.field}: ${e.message}` : e.message)).join('; ');
  } else if (d && typeof d === 'object') message = d.message || JSON.stringify(d);
  else message = text && text.length < 300 ? text : `HTTP ${status}`;
  const code = data && typeof data.code === 'string' ? data.code : '';
  const params = data && data.params && typeof data.params === 'object' ? data.params : {};
  // Translate by stable code when a dictionary entry exists; otherwise keep the server's English detail.
  const err = new ApiError(status, message, details, code, params);
  if (code && has(`errors.${code}`) && !details.length) err.message = t(`errors.${code}`, params);
  return err;
}

function url(path, query) {
  let u = BASE + path;
  if (query) {
    const qs = new URLSearchParams(Object.entries(query).filter(([, v]) => v !== '' && v !== null && v !== undefined && v !== false)).toString();
    if (qs) u += (u.includes('?') ? '&' : '?') + qs;
  }
  return u;
}

async function request(method, path, { query, body, signal, quiet401 } = {}) {
  const headers = { Accept: 'application/json' };
  if (method !== 'GET') headers['X-CertRotate-CSRF'] = '1';
  const init = { method, headers, credentials: BASE ? 'include' : 'same-origin', signal };
  if (body !== undefined) { headers['Content-Type'] = 'application/json'; init.body = JSON.stringify(body); }
  let res;
  try {
    res = await fetch(url(path, query), init);
  } catch (e) {
    if (e && e.name === 'AbortError') throw e;
    netState(false);
    throw new ApiError(0, 'network', []);
  }
  netState(true);
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch (e) { data = null; }
  if (!res.ok) {
    if (res.status === 401 && !quiet401 && onUnauthorized) onUnauthorized();
    throw normalize(res.status, data, text);
  }
  return data;
}

export const api = {
  get: (path, query, opts) => request('GET', path, { query, ...(opts || {}) }),
  post: (path, body, opts) => request('POST', path, { body: body === undefined ? {} : body, ...(opts || {}) }),
  put: (path, body, opts) => request('PUT', path, { body, ...(opts || {}) }),
  del: (path, opts) => request('DELETE', path, opts),
};

export async function download(path, query, fallbackName) {
  const res = await fetch(url(path, query), { credentials: BASE ? 'include' : 'same-origin' });
  if (!res.ok) {
    let data = null;
    try { data = await res.json(); } catch (e) { /* ignore */ }
    throw normalize(res.status, data, '');
  }
  const cd = res.headers.get('Content-Disposition') || '';
  const m = /filename="?([^";]+)"?/.exec(cd);
  saveBlob(await res.blob(), m ? m[1] : fallbackName || 'download');
}

export function saveBlob(blob, name) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}

export function saveText(text, name, type = 'text/plain') { saveBlob(new Blob([text], { type }), name); }
