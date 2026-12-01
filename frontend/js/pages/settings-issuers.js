import { h, panel, btn, busy, asyncView, table, badge, emptyState, alertBox, field, input, textarea, select, segmented, formModal, confirmDialog, toast, toastError, tableSkeleton, truncate } from '../ui.js';
import { t, label } from '../i18n.js';
import { api } from '../api.js';
import { enc } from '../router.js';
import { refreshClusters } from '../session.js';
import { secretField, resultBox } from './_forms.js';

const TYPES = ['manual', 'adcs', 'ejbca', 'vault', 'acme'];

function issuerModal(existing, done) {
  const e = existing || {};
  const v = { name: e.name || '', type: e.type || 'manual', timeout_minutes: e.timeout_minutes || '', url: e.url || '', template: e.template || '', username: e.username || '', password: '', auth: e.auth || 'ntlm', ca_pem: '',
    certificate_profile: e.certificate_profile || '', end_entity_profile: e.end_entity_profile || '', ca_name: e.ca_name || '', ejbca_auth: e.has_client_key_pem ? 'cert' : 'token', api_key: '', client_cert_pem: '', client_key_pem: '',
    address: e.address || '', mount: e.mount || 'pki', role: e.role || '', auth_method: e.auth_method || 'token', token: '', role_id: e.role_id || '', secret_id: '', namespace: e.namespace || '', ttl: e.ttl || '',
    directory_url: e.directory_url || '', email: e.email || '', solver: e.solver || 'http-01', dns_webhook_url: e.dns_webhook_url || '', dns_propagation_seconds: e.dns_propagation_seconds || '' };
  const box = h('div', { class: 'form' });
  const result = h('div');
  const T = (k, ph, key, o = {}) => field(t(k), input({ value: v[key], placeholder: ph, type: o.type, onInput: (x) => { v[key] = x; } }), { optional: o.optional, hint: o.hint });
  const S = (k, key, has) => secretField(t(k), has, (x) => { v[key] = x; });
  const CA = () => field(t('iss.ca'), textarea({ rows: 3, mono: true, placeholder: e.ca_pem || e.has_ca_pem ? t('common.stored_placeholder') : '-----BEGIN CERTIFICATE-----', onInput: (x) => { v.ca_pem = x; } }), { optional: true, hint: t('iss.ca_hint') });
  function draw() {
    const g = (...k) => h('div', { class: 'form-grid' }, ...k);
    const kids = [];
    if (v.type === 'manual') kids.push(alertBox('info', t('iss.manual_text')));
    if (v.type === 'adcs') kids.push(T('iss.url', 'https://pki.corp.local/certsrv', 'url'), g(T('iss.template', 'WebServer', 'template'), field(t('iss.auth'), select([{ value: 'ntlm', label: 'NTLM' }, { value: 'basic', label: 'Basic' }], { value: v.auth, onChange: (x) => { v.auth = x; }, ariaLabel: t('iss.auth') }))), g(T('iss.username', 'CORP\\\\svc-certrotate', 'username'), S('iss.password', 'password', e.has_password)), CA());
    if (v.type === 'ejbca') kids.push(T('iss.url', 'https://ejbca.corp.local/ejbca/ejbca-rest-api', 'url'), g(T('iss.ejbca_cert_profile', 'SERVER', 'certificate_profile'), T('iss.ejbca_ee_profile', 'EE', 'end_entity_profile'), T('iss.ejbca_ca', 'CorpCA', 'ca_name')),
      h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('iss.auth')), segmented([{ value: 'token', label: t('iss.ejbca_token') }, { value: 'cert', label: t('iss.ejbca_cert') }], v.ejbca_auth, (x) => { v.ejbca_auth = x; draw(); }, t('iss.auth'))),
      v.ejbca_auth === 'token' ? S('iss.api_key', 'api_key', e.has_api_key) : g(field(t('iss.client_cert'), textarea({ rows: 4, mono: true, onInput: (x) => { v.client_cert_pem = x; } })), secretTa('iss.client_key', 'client_key_pem', e.has_client_key_pem)), CA());
    if (v.type === 'vault') kids.push(g(T('iss.vault_addr', 'https://vault.corp.local:8200', 'address'), T('iss.vault_mount', 'pki', 'mount'), T('iss.vault_role', 'web', 'role')), g(T('iss.vault_ns', 'admin', 'namespace', { optional: true }), T('iss.vault_ttl', '8760h', 'ttl', { optional: true })),
      h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('iss.auth')), segmented([{ value: 'token', label: 'Token' }, { value: 'approle', label: 'AppRole' }], v.auth_method, (x) => { v.auth_method = x; draw(); }, t('iss.auth'))),
      v.auth_method === 'token' ? S('iss.vault_token', 'token', e.has_token) : g(T('iss.vault_role_id', '', 'role_id'), S('iss.vault_secret_id', 'secret_id', e.has_secret_id)), CA());
    if (v.type === 'acme') kids.push(T('iss.acme_dir', 'https://acme-v02.api.letsencrypt.org/directory', 'directory_url'), g(T('iss.acme_email', 'pki@corp.test', 'email'), field(t('iss.acme_solver'), select([{ value: 'http-01', label: 'HTTP-01' }, { value: 'dns-01', label: t('iss.acme_dns') }], { value: v.solver, onChange: (x) => { v.solver = x; draw(); }, ariaLabel: t('iss.acme_solver') }))),
      v.solver === 'http-01' ? alertBox('info', t('iss.acme_http_note')) : g(T('iss.acme_dns_url', 'https://dns-hook.corp.local/acme', 'dns_webhook_url'), T('iss.acme_wait', '60', 'dns_propagation_seconds', { type: 'number', optional: true })), CA());
    if (!TYPES.includes(v.type)) kids.push(alertBox('info', t('iss.other_type', { type: v.type })));
    kids.push(T('iss.timeout', '', 'timeout_minutes', { type: 'number', optional: true, hint: t('iss.timeout_hint') }));
    box.replaceChildren(...kids);
  }
  const secretTa = (k, key, has) => field(t(k), textarea({ rows: 4, mono: true, placeholder: has ? t('common.stored_placeholder') : '', onInput: (x) => { v[key] = x; } }), { hint: t('common.write_only') });
  draw();
  const typeSel = select([...TYPES, ...(TYPES.includes(v.type) ? [] : [v.type])].map((x) => ({ value: x, label: label('issuer', x) })), { value: v.type, disabled: !!existing, onChange: (x) => { v.type = x; result.replaceChildren(); draw(); }, ariaLabel: t('common.type') });
  const body = h('div', { class: 'form' }, h('div', { class: 'form-grid' }, field(t('common.name'), input({ value: v.name, onInput: (x) => { v.name = x; } })), field(t('common.type'), typeSel)), box, result);
  const payload = () => {
    const p = { name: v.name, type: v.type };
    const pick = { adcs: ['url', 'template', 'username', 'auth', 'password', 'ca_pem'], ejbca: ['url', 'certificate_profile', 'end_entity_profile', 'ca_name', 'ca_pem'], vault: ['address', 'mount', 'role', 'namespace', 'ttl', 'auth_method', 'ca_pem'], acme: ['directory_url', 'email', 'solver', 'dns_webhook_url', 'dns_propagation_seconds', 'ca_pem'] }[v.type] || [];
    pick.forEach((k) => { if (v[k] !== '' && v[k] !== undefined) p[k] = k === 'dns_propagation_seconds' ? Number(v[k]) : v[k]; });
    if (v.type === 'ejbca') { if (v.ejbca_auth === 'token' && v.api_key) p.api_key = v.api_key; if (v.ejbca_auth === 'cert') { if (v.client_cert_pem) p.client_cert_pem = v.client_cert_pem; if (v.client_key_pem) p.client_key_pem = v.client_key_pem; } }
    if (v.type === 'vault') { if (v.auth_method === 'token' && v.token) p.token = v.token; if (v.auth_method === 'approle') { p.role_id = v.role_id; if (v.secret_id) p.secret_id = v.secret_id; } }
    if (v.timeout_minutes !== '') p.timeout_minutes = Number(v.timeout_minutes);
    return p;
  };
  const testBtn = btn(t('common.test'), { icon: 'send', onClick: (x, b) => busy(b, async () => { try { result.replaceChildren(resultBox(await api.post('/api/issuers/test', { ...payload(), ...(existing ? { id: existing.id } : {}) }), t('iss.test_ok'))); } catch (err) { result.replaceChildren(resultBox({ ok: false, error: err.message })); } }) });
  formModal({ title: existing ? t('iss.edit') : t('iss.add'), size: 'lg', body, extraActions: [testBtn], submitLabel: t('common.save'),
    submit: async () => { if (existing) await api.put('/api/issuers/' + enc(existing.id), payload()); else await api.post('/api/issuers', payload()); toast(t('common.saved'), 'ok'); refreshClusters(); }, onDone: done });
}

export default function mount(body) {
  const view = asyncView(body, () => api.get('/api/issuers'), (list) => {
    const add = btn(t('iss.add'), { variant: 'primary', icon: 'plus', onClick: () => issuerModal(null, () => view.reload(true)) });
    const target = (i) => i.url || i.address || i.directory_url || '';
    return h('div', { class: 'stack' }, h('div', { class: 'row between' }, h('p', { class: 'muted' }, t('iss.text')), add), h('div', { class: 'panel' }, table({ ariaLabel: t('settings.issuers'), rows: list, rowKey: (i) => i.id, columns: [
      { key: 'name', label: t('common.name'), cls: 'col-main', render: (i) => h('strong', null, i.name) },
      { key: 'type', label: t('common.type'), render: (i) => label('issuer', i.type) },
      { key: 'target', label: t('iss.target'), render: (i) => truncate(target(i) || '-', 44) },
      { key: 'x', label: '', align: 'right', render: (i) => h('span', { class: 'row nowrap' },
        btn(t('common.test'), { small: true, icon: 'send', onClick: (e, b) => busy(b, async () => { try { const r = await api.post('/api/issuers/test', { id: i.id, type: i.type, name: i.name }); r.ok === false || r.error ? toastError({ message: r.error || t('common.test_failed') }) : toast(t('iss.test_ok') + (r.detail ? ': ' + r.detail : ''), 'ok'); } catch (x) { toastError(x); } }) }),
        btn('', { small: true, variant: 'ghost', icon: 'edit', title: t('common.edit'), onClick: () => issuerModal(i, () => view.reload(true)) }),
        i.id === 'manual' ? null : btn('', { small: true, variant: 'ghost', icon: 'trash', title: t('common.delete'), onClick: async () => { if (!(await confirmDialog({ title: t('iss.delete'), message: t('iss.delete_text', { name: i.name }), confirmLabel: t('common.delete'), danger: true }))) return; try { await api.del('/api/issuers/' + enc(i.id)); toast(t('common.deleted'), 'ok'); refreshClusters(); view.reload(true); } catch (x) { toastError(x); } } })) },
    ] })));
  }, { skeleton: () => tableSkeleton(4, 4) });
  return () => view.destroy();
}
