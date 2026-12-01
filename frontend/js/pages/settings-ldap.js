import { h, panel, asyncView, skeleton, field, input, textarea, toggle, chipInput, btn, busy, badge, alertBox, toast, toastError, table, dl } from '../ui.js';
import { t, label } from '../i18n.js';
import { api } from '../api.js';
import { secretField } from './_forms.js';

const ROLES = [['admin', 'admin_groups'], ['approver', 'approver_groups'], ['operator', 'operator_groups'], ['viewer', 'viewer_groups']];
const CAPS = { viewer: [1, 0, 0, 0], operator: [1, 1, 0, 0], approver: [1, 0, 1, 0], admin: [1, 1, 1, 1] };

export default function mount(body) {
  const view = asyncView(body, () => api.get('/api/settings/ldap'), (c) => {
    const v = { ...c, bind_password: '', ca_pem: '', test_username: '', test_password: '' };
    ROLES.forEach(([, k]) => { v[k] = [...(c[k] || [])]; });
    const result = h('div');
    const payload = (withTest) => {
      const p = { enabled: v.enabled, url: v.url, start_tls: v.start_tls, verify: v.verify, bind_dn: v.bind_dn, user_base: v.user_base, user_filter: v.user_filter, group_attr: v.group_attr, display_attr: v.display_attr, nested_groups: !!v.nested_groups, group_base: v.group_base || '' };
      ROLES.forEach(([, k]) => { p[k] = v[k]; });
      if (v.bind_password) p.bind_password = v.bind_password;
      if (v.ca_pem.trim()) p.ca_pem = v.ca_pem;
      if (withTest && v.test_username) { p.test_username = v.test_username; p.test_password = v.test_password; }
      return p;
    };
    const stepName = (s) => t('ldap.step_' + s, null) === 'ldap.step_' + s ? s : t('ldap.step_' + s);
    const test = btn(t('ldap.test'), { icon: 'send', onClick: (e, b) => busy(b, async () => {
      try {
        const r = await api.post('/api/settings/ldap/test', payload(true));
        result.replaceChildren(h('div', { class: 'stack' }, alertBox(r.ok ? 'ok' : 'bad', r.ok ? t('ldap.test_ok') : t('ldap.test_failed')),
          h('ul', { class: 'steps-result' }, r.steps.map((s) => h('li', null, badge(s.ok ? t('sch.ok') : t('sch.failed'), s.ok ? 'ok' : 'bad'), h('strong', null, ' ', stepName(s.step)), s.detail ? h('span', { class: 'muted' }, ' ', s.detail) : null)))));
      } catch (x) { result.replaceChildren(alertBox('bad', x.message)); }
    }) });
    const save = btn(t('common.save'), { variant: 'primary', icon: 'check', onClick: (e, b) => busy(b, async () => { try { await api.put('/api/settings/ldap', payload(false)); toast(t('common.saved'), 'ok'); view.reload(true); } catch (x) { toastError(x); } }) });
    const capTable = table({ ariaLabel: t('ldap.caps'), rows: Object.keys(CAPS), rowKey: (r) => r, stack: false, columns: [
      { key: 'role', label: t('ldap.role'), render: (r) => h('strong', null, t('role.' + r)) },
      ...['read', 'operate', 'approve', 'admin'].map((k, i) => ({ key: k, label: t('ldap.cap_' + k), render: (r) => (CAPS[r][i] ? badge(t('common.yes'), 'ok', { dot: false }) : h('span', { class: 'muted' }, '-')) })),
    ] });
    return h('div', { class: 'stack narrow' },
      c.from_env ? alertBox('info', t('ldap.from_env')) : null,
      panel(t('ldap.sec_conn'), h('div', { class: 'form' },
        toggle(t('ldap.enable'), { checked: v.enabled, hint: t('ldap.enable_hint'), onChange: (x) => { v.enabled = x; } }),
        h('div', { class: 'form-grid' }, field(t('ldap.url'), input({ value: v.url, placeholder: 'ldaps://dc.corp.local:636', onInput: (x) => { v.url = x; } })),
          h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('ldap.tls')), toggle(t('ldap.starttls'), { checked: v.start_tls, onChange: (x) => { v.start_tls = x; } }), toggle(t('ldap.verify'), { checked: v.verify, hint: t('ldap.verify_hint'), onChange: (x) => { v.verify = x; } }))),
        field(t('ldap.ca'), textarea({ rows: 4, mono: true, placeholder: c.has_ca_pem ? t('common.stored_placeholder') : '-----BEGIN CERTIFICATE-----', onInput: (x) => { v.ca_pem = x; } }), { hint: c.has_ca_pem ? [badge(t('common.stored'), 'ok'), ' ', t('ldap.ca_hint')] : t('ldap.ca_hint'), optional: true }),
        h('div', { class: 'form-grid' }, field(t('ldap.bind_dn'), input({ value: v.bind_dn, placeholder: 'CN=svc-certrotate,OU=Service,DC=corp,DC=local', onInput: (x) => { v.bind_dn = x; } })), secretField(t('ldap.bind_password'), c.has_bind_password, (x) => { v.bind_password = x; })))),
      panel(t('ldap.sec_users'), h('div', { class: 'form' },
        field(t('ldap.user_base'), input({ value: v.user_base, placeholder: 'OU=Users,DC=corp,DC=local', onInput: (x) => { v.user_base = x; } })),
        field(t('ldap.user_filter'), input({ value: v.user_filter, cls: 'mono', onInput: (x) => { v.user_filter = x; } }), { hint: t('ldap.user_filter_hint2') }),
        h('div', { class: 'form-grid' }, field(t('ldap.group_attr'), input({ value: v.group_attr, onInput: (x) => { v.group_attr = x; } })), field(t('ldap.display_attr'), input({ value: v.display_attr, onInput: (x) => { v.display_attr = x; } }))),
        toggle(t('ldap.nested'), { checked: !!v.nested_groups, hint: t('ldap.nested_hint'), onChange: (x) => { v.nested_groups = x; } }),
        field(t('ldap.group_base'), input({ value: v.group_base || '', placeholder: 'DC=corp,DC=local', onInput: (x) => { v.group_base = x; } }), { hint: t('ldap.group_base_hint'), optional: true }))),
      panel(t('ldap.sec_roles'), h('div', { class: 'form' }, h('p', { class: 'muted' }, t('ldap.roles_text')),
        ...ROLES.map(([r, k]) => field(t('role.' + r), chipInput(v[k], { placeholder: 'CN=CertRotate-Admins,OU=Groups,DC=corp,DC=local', ariaLabel: t('role.' + r), onChange: (x) => { v[k] = x; } }), { hint: t('ldap.role_hint_' + r) })),
        h('div', { class: 'panel' }, capTable), h('p', { class: 'field-hint' }, t('ldap.roles_note')))),
      panel(t('ldap.sec_test'), h('div', { class: 'form' }, h('p', { class: 'muted' }, t('ldap.test_text')),
        h('div', { class: 'form-grid' }, field(t('ldap.test_user'), input({ placeholder: 'ayse', onInput: (x) => { v.test_username = x; }, autocomplete: 'off' }), { optional: true }), field(t('ldap.test_password'), input({ type: 'password', onInput: (x) => { v.test_password = x; } }), { optional: true })),
        h('div', { class: 'row' }, test), result)),
      alertBox('info', t('ldap.local_fallback')),
      h('div', { class: 'row' }, save));
  }, { skeleton: () => h('div', { class: 'stack narrow' }, panel(null, skeleton(5)), panel(null, skeleton(5))) });
  return () => view.destroy();
}
