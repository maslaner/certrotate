import { state } from './store.js';
import { locale, t, tn } from './i18n.js';

const cache = new Map();

function dtf(opts) {
  const key = JSON.stringify([locale(), state.timezone, opts]);
  if (!cache.has(key)) {
    const o = { ...opts };
    if (state.timezone) o.timeZone = state.timezone;
    try { cache.set(key, new Intl.DateTimeFormat(locale(), o)); } catch (e) { const { timeZone, ...rest } = o; cache.set(key, new Intl.DateTimeFormat(locale(), rest)); }
  }
  return cache.get(key);
}

function parts(d) {
  const o = {};
  dtf({ year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).formatToParts(d).forEach((p) => { o[p.type] = p.value; });
  return o;
}

export function toDate(v) {
  if (v instanceof Date) return v;
  if (!v) return null;
  const d = new Date(v);
  return isNaN(d.getTime()) ? null : d;
}

export function fmtDate(v) {
  const d = toDate(v);
  if (!d) return '';
  const f = state.dateFormat;
  if (f === 'auto') return dtf({ year: 'numeric', month: 'short', day: 'numeric' }).format(d);
  const p = parts(d);
  if (f === 'iso') return `${p.year}-${p.month}-${p.day}`;
  if (f === 'dmy') return `${p.day}.${p.month}.${p.year}`;
  return `${p.month}/${p.day}/${p.year}`;
}

export function fmtDateTime(v) {
  const d = toDate(v);
  if (!d) return '';
  const f = state.dateFormat;
  if (f === 'auto') return dtf({ year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(d);
  const p = parts(d);
  return `${fmtDate(d)} ${p.hour}:${p.minute}`;
}

export function fmtTime(v) {
  const d = toDate(v);
  if (!d) return '';
  const p = parts(d);
  return `${p.hour}:${p.minute}`;
}

export function fmtMonth(ym) {
  const [y, m] = ym.split('-').map(Number);
  return dtf({ month: 'short', year: '2-digit', timeZone: 'UTC' }).format(new Date(Date.UTC(y, m - 1, 1)));
}

export function fmtWeekday(v, long) {
  return dtf({ weekday: long ? 'long' : 'short' }).format(toDate(v));
}

export function fmtNum(n, opts) {
  if (n === null || n === undefined || n === '') return '';
  return new Intl.NumberFormat(locale(), opts).format(n);
}

export function fmtPct(n) { return fmtNum(n, { maximumFractionDigits: 0 }) + '%'; }

const UNITS = [['year', 31536000], ['month', 2592000], ['day', 86400], ['hour', 3600], ['minute', 60]];

export function relTime(v, now = Date.now()) {
  const d = toDate(v);
  if (!d) return '';
  const diff = (d.getTime() - now) / 1000;
  const rtf = new Intl.RelativeTimeFormat(locale(), { numeric: 'auto' });
  if (Math.abs(diff) < 45) return rtf.format(0, 'second');
  for (const [u, s] of UNITS) {
    if (Math.abs(diff) >= s || u === 'minute') return rtf.format(Math.round(diff / s), u);
  }
  return '';
}

// <time> element: relative text, absolute value in the tooltip.
export function timeEl(v, { absolute = false } = {}) {
  const d = toDate(v);
  if (!d) return document.createTextNode('');
  const el = document.createElement('time');
  el.dateTime = d.toISOString();
  el.title = fmtDateTime(d) + (state.timezone ? ` (${state.timezone})` : '');
  el.textContent = absolute ? fmtDateTime(d) : relTime(d);
  return el;
}

export function daysText(n) {
  if (n === null || n === undefined) return '';
  if (n < 0) return tn('fmt.days_overdue', Math.abs(n));
  return tn('fmt.days', n);
}

export function shortDays(n) {
  if (n === null || n === undefined) return '';
  return n < 0 ? `${n}` : `${n}`;
}

export function duration(ms) {
  if (ms === null || ms === undefined || isNaN(ms)) return '';
  const s = Math.round(ms / 1000);
  if (s < 1) return t('fmt.under_second');
  if (s < 60) return `${s} ${t('fmt.unit_s')}`;
  const m = Math.round(s / 60);
  if (m < 60) return `${m} ${t('fmt.unit_min')}`;
  const hrs = Math.floor(m / 60);
  if (hrs < 48) return `${hrs} ${t('fmt.unit_h')}${m % 60 ? ` ${m % 60} ${t('fmt.unit_min')}` : ''}`;
  return `${Math.floor(hrs / 24)} ${t('fmt.unit_d')}`;
}

export function statusTone(status) {
  return { ok: 'ok', expiring: 'warn', critical: 'crit', expired: 'bad', invalid: 'mute' }[status] || 'mute';
}

export function phaseTone(p) {
  return { Active: 'ok', DryRunComplete: 'info', Failed: 'bad', RolledBack: 'crit', Cancelled: 'mute', Rejected: 'mute', Expired: 'mute',
    AwaitingApproval: 'warn', PendingCA: 'info', Waiting: 'info', Applying: 'info', Verifying: 'info', Issued: 'info', Requested: 'info', Scheduled: 'mute', Discovered: 'mute' }[p] || 'mute';
}

export function daysTone(days) {
  if (days === null || days === undefined) return 'mute';
  if (days < 0) return 'bad';
  if (days <= 7) return 'crit';
  if (days <= 30) return 'warn';
  return 'ok';
}

export function ownerText(o) { return !o || o === 'unknown' ? t('common.unknown_owner') : o; }

export function toLocalInput(v) {
  const d = toDate(v) || new Date();
  const p = {};
  new Intl.DateTimeFormat('en-CA', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23', ...(state.timezone ? { timeZone: state.timezone } : {}) }).formatToParts(d).forEach((x) => { p[x.type] = x.value; });
  return `${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}`;
}

// datetime-local value (interpreted in the display time zone) to ISO UTC.
export function fromLocalInput(s) {
  if (!s) return null;
  const naive = new Date(s + ':00Z');
  if (!state.timezone) return new Date(s).toISOString();
  const shown = toLocalInput(naive);
  const diff = new Date(shown + ':00Z').getTime() - naive.getTime();
  return new Date(naive.getTime() - diff).toISOString();
}

// ---- certificate helpers ----
export function parseCid(cid) {
  const [kind, ns, ...rest] = String(cid || '').split(':');
  return { kind: kind || '', namespace: ns || '', name: rest.join(':') };
}

export function certTitle(rec) { return rec.namespace ? `${rec.namespace}/${rec.name}` : rec.name; }

export const certHref = (uid) => '#/certificates/' + encodeURIComponent(uid);
export const requestHref = (id) => '#/renewals/' + encodeURIComponent(id);

export function weakCrypto(r) {
  const sig = (r.signature_algorithm || '').toLowerCase();
  return (String(r.key_algorithm || '').startsWith('RSA') && (r.key_size || 4096) < 2048) || sig.includes('sha1') || sig.includes('md5');
}

export const OPEN_STATUSES = ['Requested', 'PendingCA', 'Issued', 'AwaitingApproval', 'Waiting', 'Applying', 'Verifying'];

// Seconds -> short human duration ("45 s", "12 min", "3.5 h", "2.1 d"); '-' when unknown.
export function fmtDuration(sec) {
  if (sec === null || sec === undefined || !Number.isFinite(sec)) return '-';
  const s = Math.max(0, sec);
  const num = (x) => new Intl.NumberFormat(locale(), { maximumFractionDigits: x < 10 ? 1 : 0 }).format(x);
  if (s < 90) return `${num(s)} ${t('fmt.unit_s')}`;
  if (s < 5400) return `${num(s / 60)} ${t('fmt.unit_min')}`;
  if (s < 129600) return `${num(s / 3600)} ${t('fmt.unit_h')}`;
  return `${num(s / 86400)} ${t('fmt.unit_d')}`;
}

export const SEVERITIES = ['critical', 'high', 'medium', 'low', 'info'];
export const SEV_TONE = { critical: 'bad', high: 'crit', medium: 'warn', low: 'info', info: 'mute' };
export const worstSeverity = (list) => SEVERITIES.find((s) => (list || []).some((f) => f.severity === s)) || null;
