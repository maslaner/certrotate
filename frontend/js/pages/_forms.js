import { h, field, input, select, alertBox, badge } from '../ui.js';
import { t } from '../i18n.js';

// Write-only secret: empty input keeps the stored value.
export function secretField(labelText, has, onInput, opts = {}) {
  const inp = input({ type: 'password', placeholder: has ? t('common.stored_placeholder') : (opts.placeholder || ''), onInput, autocomplete: 'new-password' });
  return field(labelText, inp, { hint: has ? [badge(t('common.stored'), 'ok'), ' ', t('common.write_only')] : t('common.write_only') });
}

export function timezoneOptions(current) {
  let z = [];
  try { z = Intl.supportedValuesOf('timeZone'); } catch (e) { z = ['UTC', 'Europe/Istanbul']; }
  if (!z.includes('UTC')) z = ['UTC', ...z];
  if (current && !z.includes(current)) z = [current, ...z];
  return z.map((x) => ({ value: x, label: x }));
}

export function tzSelect(value, onChange, ariaLabel) {
  return select(timezoneOptions(value), { value, searchable: true, onChange, ariaLabel });
}

export function resultBox(res, okText) {
  if (!res) return null;
  return alertBox(res.ok ? 'ok' : 'bad', res.ok ? (okText || t('common.test_ok')) : (res.error || t('common.test_failed')));
}

export function twoCol(...kids) { return h('div', { class: 'form-grid' }, ...kids); }
