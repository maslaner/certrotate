import { h, panel, asyncView, skeleton, field, input, textarea, select, toggle, chipInput, btn, busy, badge, alertBox, toast, toastError, table } from '../ui.js';
import { t } from '../i18n.js';
import { api } from '../api.js';
import { secretField } from './_forms.js';

const ROLES = [['admin', 'admin_groups'], ['approver', 'approver_groups'], ['operator', 'operator_groups'], ['viewer', 'viewer_groups']];
const CAPS = { viewer: [1, 0, 0, 0], operator: [1, 1, 0, 0], approver: [1, 0, 1, 0], admin: [1, 1, 1, 1] };
const FIELDS = ['enabled', 'issuer', 'client_id', 'client_auth', 'scopes', 'redirect_uri', 'label', 'verify', 'username_claim', 'display_claim', 'groups_claim'];

export default function mount(body) {
  const view = asyncView(body, () => api.get('/api/settings/oidc'), (c) => {
    const v = { ...c, client_secret: '', ca_pem: '', test_groups: [] };
    ROLES.forEach(([, k]) => { v[k] = [...(c[k] || [])]; });
    const result = h('div');
    const payload = (withTest) => {
      const p = {};
      FIELDS.forEach((k) => { p[k] = v[k]; });
      ROLES.forEach(([, k]) => { p[k] = v[k]; });
      if (v.client_secret) p.client_secret = v.client_secret;
      if (v.ca_pem.trim()) p.ca_pem = v.ca_pem;
      if (withTest && v.test_groups.length) p.test_groups = v.test_groups;
      return p;
    };
    const stepName = (s) => (t('sso.step_' + s, null) === 'sso.step_' + s ? s : t('sso.step_' + s));
    const test = btn(t('sso.test'), { icon: 'send', onClick: (e, b) => busy(b, async () => {
      try {
        const r = await api.post('/api/settings/oidc/test', payload(true));
        result.replaceChildren(h('div', { class: 'stack' }, alertBox(r.ok ? 'ok' : 'bad', r.ok ? t('sso.test_ok') : t('sso.test_failed')),
          h('ul', { class: 'steps-result' }, r.steps.map((s) => h('li', null, badge(s.ok ? t('sch.ok') : t('sch.failed'), s.ok ? 'ok' : 'bad'), h('strong', null, ' ', stepName(s.step)), s.detail ? h('span', { class: 'muted' }, ' ', s.detail) : null)))));
      } catch (x) { result.replaceChildren(alertBox('bad', x.message)); }
    }) });
    const save = btn(t('common.save'), { variant: 'primary', icon: 'check', onClick: (e, b) => busy(b, async () => { try { await api.put('/api/settings/oidc', payload(false)); toast(t('common.saved'), 'ok'); view.reload(true); } catch (x) { toastError(x); } }) });
    const capTable = table({ ariaLabel: t('ldap.caps'), rows: Object.keys(CAPS), rowKey: (r) => r, stack: false, columns: [
      { key: 'role', label: t('ldap.role'), render: (r) => h('strong', null, t('role.' + r)) },
      ...['read', 'operate', 'approve', 'admin'].map((k, i) => ({ key: k, label: t('ldap.cap_' + k), render: (r) => (CAPS[r][i] ? badge(t('common.yes'), 'ok', { dot: false }) : h('span', { class: 'muted' }, '-')) })),
    ] });
    return h('div', { class: 'stack narrow' },
      h('p', { class: 'muted' }, t('sso.intro')),
      panel(t('sso.sec_conn'), h('div', { class: 'form' },
        toggle(t('sso.enable'), { checked: v.enabled, hint: t('sso.enable_hint'), onChange: (x) => { v.enabled = x; } }),
        field(t('sso.issuer'), input({ value: v.issuer, placeholder: 'https://sso.corp.local/realms/corp', cls: 'mono', onInput: (x) => { v.issuer = x; } }), { hint: t('sso.issuer_hint') }),
        h('div', { class: 'form-grid' }, field(t('sso.client_id'), input({ value: v.client_id, placeholder: 'certrotate', onInput: (x) => { v.client_id = x; } })), secretField(t('sso.client_secret'), c.has_client_secret, (x) => { v.client_secret = x; })),
        h('div', { class: 'form-grid' },
          field(t('sso.client_auth'), select([{ value: 'basic', label: t('sso.auth_basic') }, { value: 'post', label: t('sso.auth_post') }], { value: v.client_auth, ariaLabel: t('sso.client_auth'), onChange: (x) => { v.client_auth = x; } })),
          field(t('sso.scopes'), input({ value: v.scopes, cls: 'mono', onInput: (x) => { v.scopes = x; } }), { hint: t('sso.scopes_hint') })),
        h('div', { class: 'form-grid' }, field(t('sso.label'), input({ value: v.label, placeholder: 'Keycloak', onInput: (x) => { v.label = x; } }), { hint: t('sso.label_hint'), optional: true }),
          field(t('sso.redirect'), input({ value: v.redirect_uri, placeholder: c.effective_redirect_uri, cls: 'mono', onInput: (x) => { v.redirect_uri = x; } }), { hint: [t('sso.redirect_hint'), ' ', t('sso.redirect_effective'), ' ', h('code', { class: 'mono wrap' }, c.effective_redirect_uri)], optional: true })),
        h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('sso.tls')), toggle(t('sso.verify'), { checked: v.verify, onChange: (x) => { v.verify = x; } })),
        field(t('sso.ca'), textarea({ rows: 4, mono: true, placeholder: c.has_ca_pem ? t('common.stored_placeholder') : '-----BEGIN CERTIFICATE-----', onInput: (x) => { v.ca_pem = x; } }), { hint: c.has_ca_pem ? [badge(t('common.stored'), 'ok'), ' ', t('ldap.ca_hint')] : t('ldap.ca_hint'), optional: true }))),
      panel(t('sso.sec_claims'), h('div', { class: 'form' },
        h('div', { class: 'form-grid' }, field(t('sso.username_claim'), input({ value: v.username_claim, cls: 'mono', onInput: (x) => { v.username_claim = x; } })), field(t('sso.display_claim'), input({ value: v.display_claim, cls: 'mono', onInput: (x) => { v.display_claim = x; } }))),
        field(t('sso.groups_claim'), input({ value: v.groups_claim, cls: 'mono', onInput: (x) => { v.groups_claim = x; } }), { hint: t('sso.groups_claim_hint') }))),
      panel(t('sso.sec_roles'), h('div', { class: 'form' }, h('p', { class: 'muted' }, t('sso.roles_text')),
        ...ROLES.map(([r, k]) => field(t('role.' + r), chipInput(v[k], { placeholder: 'cert-admins', ariaLabel: t('role.' + r), onChange: (x) => { v[k] = x; } }), { hint: t('ldap.role_hint_' + r) })),
        h('div', { class: 'panel' }, capTable), h('p', { class: 'field-hint' }, t('ldap.roles_note')))),
      panel(t('sso.sec_test'), h('div', { class: 'form' }, h('p', { class: 'muted' }, t('sso.test_text')),
        field(t('sso.test_groups'), chipInput(v.test_groups, { placeholder: 'cert-admins', ariaLabel: t('sso.test_groups'), onChange: (x) => { v.test_groups = x; } }), { optional: true }),
        h('div', { class: 'row' }, test), result)),
      alertBox('info', t('sso.local_fallback')),
      h('div', { class: 'row' }, save));
  }, { skeleton: () => h('div', { class: 'stack narrow' }, panel(null, skeleton(5)), panel(null, skeleton(5))) });
  return () => view.destroy();
}
