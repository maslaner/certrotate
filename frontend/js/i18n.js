import tr from './i18n/tr.js';
import en from './i18n/en.js';
import { state } from './store.js';

const DICTS = { tr, en };
export const LANGS = ['tr', 'en'];

export function detectLang() {
  const nav = (navigator.language || 'en').toLowerCase();
  return nav.startsWith('tr') ? 'tr' : 'en';
}

export const lang = () => state.lang || detectLang();
export const locale = () => (lang() === 'tr' ? 'tr-TR' : 'en-GB');

export function has(key) { return Object.prototype.hasOwnProperty.call(DICTS[lang()], key); }

function fill(str, params) {
  if (!params) return str;
  return str.replace(/\{(\w+)\}/g, (m, k) => (k in params ? String(params[k]) : m));
}

export function t(key, params) {
  const d = DICTS[lang()];
  const s = d[key] !== undefined ? d[key] : DICTS.en[key];
  return s === undefined ? key : fill(s, params);
}

// Plural helper: looks up `${key}.one` / `${key}.other` (Intl.PluralRules), falls back to `.other`.
export function tn(key, n, params) {
  const cat = new Intl.PluralRules(locale()).select(n);
  const k = has(`${key}.${cat}`) ? `${key}.${cat}` : `${key}.other`;
  return t(k, { n: new Intl.NumberFormat(locale()).format(n), ...(params || {}) });
}

// Maps a backend value (phase, status, event, audit action) to a localized label; unknown values pass through.
export function label(prefix, value) {
  if (value === null || value === undefined || value === '') return '';
  const k = `${prefix}.${value}`;
  return has(k) || DICTS.en[k] !== undefined ? t(k) : String(value);
}
