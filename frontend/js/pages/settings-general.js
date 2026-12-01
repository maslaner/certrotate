import { h, panel, field, select, segmented, toast, setTitle, dl } from '../ui.js';
import { t, lang } from '../i18n.js';
import { state, set } from '../store.js';
import { savePrefs, applyTheme } from '../session.js';
import { fmtDateTime } from '../format.js';
import { timezoneOptions } from './_forms.js';

const rerender = () => window.dispatchEvent(new Event('cr:rerender'));

export default function mount(body) {
  const browserTz = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
  const preview = h('span', { class: 'mono' });
  const drawPreview = () => { preview.textContent = fmtDateTime(new Date()); };
  drawPreview();
  const saved = (msg) => toast(msg || t('common.saved'), 'ok', 2500);
  const tz = select([{ value: '', label: t('gen.tz_browser', { tz: browserTz }) }, ...timezoneOptions(state.timezone)], { value: state.timezone, searchable: true, ariaLabel: t('gen.timezone'), onChange: async (v) => { await savePrefs({ timezone: v }); saved(); rerender(); } });
  body.append(h('div', { class: 'stack narrow' }, panel(t('gen.sec_display'), h('div', { class: 'form' },
    h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('gen.language')), segmented([{ value: 'tr', label: 'Türkçe' }, { value: 'en', label: 'English' }], lang(), async (v) => { await savePrefs({ lang: v }); rerender(); }, t('gen.language')), h('span', { class: 'field-hint' }, t('gen.language_hint'))),
    h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('gen.theme')), segmented([{ value: 'auto', label: t('gen.theme_auto') }, { value: 'light', label: t('gen.theme_light') }, { value: 'dark', label: t('gen.theme_dark') }], state.theme, (v) => { set({ theme: v }); applyTheme(v); saved(); }, t('gen.theme')), h('span', { class: 'field-hint' }, t('gen.theme_hint'))),
    field(t('gen.timezone'), tz, { hint: t('gen.timezone_hint') }),
    field(t('gen.date_format'), select([{ value: 'auto', label: t('gen.df_auto') }, { value: 'iso', label: 'YYYY-MM-DD HH:mm' }, { value: 'dmy', label: 'DD.MM.YYYY HH:mm' }, { value: 'mdy', label: 'MM/DD/YYYY HH:mm' }], { value: state.dateFormat, ariaLabel: t('gen.date_format'), onChange: async (v) => { await savePrefs({ dateFormat: v }); drawPreview(); saved(); rerender(); } }), { hint: [t('gen.preview'), ': ', preview] }),
    field(t('gen.landing'), select(['dashboard', 'certificates', 'renewals', 'approvals'].map((x) => ({ value: x, label: t('nav.' + x) })), { value: state.landing, ariaLabel: t('gen.landing'), onChange: async (v) => { await savePrefs({ landing: v }); saved(); } }), { hint: t('gen.landing_hint') })))));
}
