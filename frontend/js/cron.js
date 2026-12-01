// Helpers for the simple "M H * * D" cron subset used by the visual window builder.
import { locale, t } from './i18n.js';

export function parseSimple(cron) {
  const f = String(cron || '').trim().split(/\s+/);
  if (f.length !== 5) return null;
  const [m, hr, dom, mon, dow] = f;
  if (!/^\d{1,2}$/.test(m) || !/^\d{1,2}$/.test(hr) || dom !== '*' || mon !== '*') return null;
  if (+m > 59 || +hr > 23) return null;
  let days = [];
  if (dow !== '*') {
    for (const part of dow.split(',')) {
      const r = /^(\d)(?:-(\d))?$/.exec(part);
      if (!r) return null;
      const a = +r[1]; const b = r[2] === undefined ? a : +r[2];
      if (a > 7 || b > 7 || b < a) return null;
      for (let i = a; i <= b; i++) days.push(i % 7);
    }
    days = [...new Set(days)].sort((x, y) => x - y);
    if (days.length === 7) days = [];
  }
  return { minute: +m, hour: +hr, days };
}

export function buildCron({ minute, hour, days }) {
  const d = days && days.length && days.length < 7 ? [...days].sort((a, b) => a - b).join(',') : '*';
  return `${minute} ${hour} * * ${d}`;
}

export const pad = (n) => String(n).padStart(2, '0');

export function dayName(d, long) {
  // 0 = Sunday; 2024-01-07 is a Sunday
  return new Intl.DateTimeFormat(locale(), { weekday: long ? 'long' : 'short', timeZone: 'UTC' }).format(new Date(Date.UTC(2024, 0, 7 + d)));
}

export function describeCron(cron) {
  const s = parseSimple(cron);
  if (!s) return cron;
  const days = s.days.length ? s.days.map((d) => dayName(d)).join(', ') : t('win.every_day');
  return `${days} ${pad(s.hour)}:${pad(s.minute)}`;
}

export function windowSummary(w) {
  if (!w || !w.enabled) return t('win.always');
  return `${describeCron(w.cron)} · ${durationText(w.duration_minutes)} · ${w.timezone}`;
}

export function durationText(min) {
  if (min % 60 === 0) return `${min / 60} ${t('fmt.unit_h')}`;
  if (min > 60) return `${Math.floor(min / 60)} ${t('fmt.unit_h')} ${min % 60} ${t('fmt.unit_min')}`;
  return `${min} ${t('fmt.unit_min')}`;
}
