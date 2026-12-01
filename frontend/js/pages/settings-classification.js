import { h, panel, asyncView, skeleton, field, chipInput, btn, busy, alertBox, toast, toastError, debounce } from '../ui.js';
import { t, tn } from '../i18n.js';
import { api } from '../api.js';

const VALID = /^[a-z0-9*?][a-z0-9\-*?.]{0,62}$/;

export default function mount(body) {
  const view = asyncView(body, () => api.get('/api/settings/classification'), (cfg) => {
    let values = [...cfg.system_namespace_prefixes];
    const pv = h('div', { class: 'scope-preview', 'aria-live': 'polite' });
    const chips = chipInput(values, { ariaLabel: t('cls.prefixes'), placeholder: 'openshift-*', validate: (v) => VALID.test(String(v).toLowerCase()), onChange: (v) => { values = v.map((x) => String(x).toLowerCase()); preview(); } });
    async function runPreview() {
      try {
        const r = await api.post('/api/settings/classification/preview', { system_namespace_prefixes: values });
        pv.replaceChildren(h('p', null, t('cls.preview', { system: r.system, user: r.user, total: r.total })),
          r.system_namespaces.length ? h('p', { class: 'muted mono' }, r.system_namespaces.join(', ')) : null);
      } catch (e) { pv.replaceChildren(alertBox('bad', e.message)); }
    }
    const preview = debounce(runPreview, 300);
    runPreview();
    const save = btn(t('common.save'), { variant: 'primary', icon: 'check', onClick: (e, b) => busy(b, async () => {
      try { await api.put('/api/settings/classification', { system_namespace_prefixes: values }); toast(t('common.saved'), 'ok'); view.reload(true); } catch (x) { toastError(x); }
    }) });
    const reset = btn(t('cls.reset_defaults'), { onClick: () => { values = [...cfg.defaults]; chips.setValues(values); runPreview(); } });
    return h('div', { class: 'stack narrow' }, panel(t('cls.title'), h('div', { class: 'form' },
      h('p', { class: 'muted' }, t('cls.intro')),
      field(t('cls.prefixes'), chips, { hint: t('cls.hint') }),
      h('div', null, h('h3', null, t('cls.preview_title')), pv),
      h('p', { class: 'field-hint' }, t('cls.override_hint')),
      h('div', { class: 'row' }, save, reset))));
  }, { skeleton: () => h('div', { class: 'stack narrow' }, panel(null, skeleton(4))) });
  return () => view.destroy();
}
