import { h, icon, panel, btn, busy, asyncView, table, badge, emptyState, alertBox, field, input, textarea, segmented, formModal, confirmDialog, codeBlock, toast, toastError, tableSkeleton, truncate } from '../ui.js';
import { t, tn, label } from '../i18n.js';
import { api } from '../api.js';
import { enc } from '../router.js';
import { timeEl } from '../format.js';
import { secretField } from './_forms.js';

const OC = `oc apply -f deploy/openshift.yaml
oc whoami --show-server
oc create token certrotate -n certrotate-system --duration=8760h
oc get configmap kube-root-ca.crt -n default -o jsonpath='{.data.ca\\.crt}'`;

function permissions(res) {
  if (!res) return null;
  if (!res.ok) return alertBox('bad', res.error || t('common.test_failed'));
  const perms = res.permissions || {};
  return h('div', { class: 'stack' }, alertBox('ok', t('cl.test_ok', { version: res.version || '?' })),
    Object.keys(perms).length ? h('ul', { class: 'perm-list', 'aria-label': t('cl.permissions') }, Object.entries(perms).map(([k, ok]) => h('li', null, badge(ok === true ? t('cl.perm_yes') : ok === false ? t('cl.perm_no') : t('cl.perm_unknown'), ok === true ? 'ok' : ok === false ? 'bad' : 'mute'), ' ', k))) : null);
}

function clusterModal(existing, done) {
  const v = { name: existing ? existing.name : '', scope_label: (existing && existing.scope_label) || '', mode: (existing && ['token', 'kubeconfig', 'incluster'].includes(existing.mode) ? existing.mode : 'token'), api_server: (existing && existing.api_server) || '', token: '', ca_pem: '', kubeconfig_text: '', context: (existing && existing.context) || '' };
  const methodBox = h('div', { class: 'form' });
  const result = h('div');
  const readFile = (inp, ta) => { const f = inp.files[0]; if (!f) return; const rd = new FileReader(); rd.onload = () => { ta.value = String(rd.result); v.kubeconfig_text = ta.value; }; rd.readAsText(f); };
  function draw() {
    if (v.mode === 'token') {
      methodBox.replaceChildren(field(t('cl.api_server'), input({ value: v.api_server, placeholder: 'https://api.cluster.example.com:6443', onInput: (x) => { v.api_server = x; } })),
        secretField(t('cl.token'), existing && existing.has_token, (x) => { v.token = x; }),
        field(t('cl.ca'), textarea({ rows: 4, mono: true, placeholder: existing && existing.has_ca_pem ? t('common.stored_placeholder') : '-----BEGIN CERTIFICATE-----', onInput: (x) => { v.ca_pem = x; } }), { optional: true, hint: t('cl.ca_hint') }),
        h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('cl.oc_title')), h('span', { class: 'field-hint' }, t('cl.oc_hint')), codeBlock(OC, { label: 'bash' })));
    } else if (v.mode === 'kubeconfig') {
      const ta = textarea({ rows: 10, mono: true, placeholder: existing && existing.has_kubeconfig_text ? t('common.stored_placeholder') : 'apiVersion: v1\nkind: Config', onInput: (x) => { v.kubeconfig_text = x; } });
      const file = h('input', { type: 'file', class: 'sr-only', id: 'kc-file', onchange: () => readFile(file, ta) });
      methodBox.replaceChildren(field(t('cl.kubeconfig'), ta, { hint: t('cl.kubeconfig_hint') }), h('div', { class: 'row' }, file, h('label', { class: 'btn', for: 'kc-file' }, icon('upload'), h('span', null, t('cl.upload'))), h('span', { class: 'muted' }, t('cl.upload_hint'))),
        field(t('cl.context'), input({ value: v.context, onInput: (x) => { v.context = x; } }), { optional: true }));
    } else methodBox.replaceChildren(alertBox('info', t('cl.incluster_text')));
  }
  draw();
  const seg = segmented([{ value: 'token', label: t('cl.m_token') }, { value: 'kubeconfig', label: t('cl.m_kubeconfig') }, { value: 'incluster', label: t('cl.m_incluster') }], v.mode, (x) => { v.mode = x; result.replaceChildren(); draw(); }, t('cl.method'));
  const body = h('div', { class: 'form' }, h('div', { class: 'form-grid' }, field(t('common.name'), input({ value: v.name, onInput: (x) => { v.name = x; } })), field(t('cl.scope_label'), input({ value: v.scope_label, onInput: (x) => { v.scope_label = x; } }), { optional: true, hint: t('cl.scope_hint') })),
    h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('cl.method')), seg), methodBox, result);
  const payload = () => {
    const p = { name: v.name, mode: v.mode, scope_label: v.scope_label, api_server: v.api_server, context: v.context };
    if (v.token) p.token = v.token; if (v.ca_pem.trim()) p.ca_pem = v.ca_pem; if (v.kubeconfig_text.trim()) p.kubeconfig_text = v.kubeconfig_text;
    return p;
  };
  const testBtn = btn(t('common.test'), { icon: 'send', onClick: (e, b) => busy(b, async () => { try { result.replaceChildren(permissions(await api.post('/api/settings/clusters/test', { ...payload(), token: v.token, ca_pem: v.ca_pem, kubeconfig_text: v.kubeconfig_text }))); } catch (x) { result.replaceChildren(alertBox('bad', x.message)); } }) });
  formModal({ title: existing ? t('cl.edit') : t('cl.add'), size: 'lg', body, extraActions: [testBtn], submitLabel: t('common.save'),
    submit: async () => { if (existing) await api.put('/api/settings/clusters/' + enc(existing.id), payload()); else await api.post('/api/settings/clusters', payload()); toast(t('common.saved'), 'ok'); window.dispatchEvent(new Event('cr:clusters')); }, onDone: done });
}

export default function mount(body) {
  const view = asyncView(body, () => api.get('/api/settings/clusters'), (list0) => {
    const list = list0.filter((c) => !(c.source === 'env' && !c.server && !c.last_run));
    const add = btn(t('cl.add'), { variant: 'primary', icon: 'plus', onClick: () => clusterModal(null, () => view.reload(true)) });
    if (!list.length) return panel(null, emptyState(t('cl.none'), t('cl.none_text'), add));
    return h('div', { class: 'stack' }, h('div', { class: 'row between' }, h('p', { class: 'muted' }, t('cl.text')), add), h('div', { class: 'panel' }, table({ ariaLabel: t('settings.clusters'), rows: list, rowKey: (c) => c.id, columns: [
      { key: 'name', label: t('common.name'), cls: 'col-main', render: (c) => h('span', null, h('span', { class: `status-dot ${c.error ? 'tone-bad' : 'tone-ok'}`, role: 'img', 'aria-label': c.error ? t('cluster.status_error') : t('cluster.status_connected') }), h('strong', null, c.name), c.scope_label ? h('span', { class: 'cell-sub' }, c.scope_label) : null) },
      { key: 'server', label: t('cl.server'), render: (c) => truncate(c.server || '-', 38) },
      { key: 'mode', label: t('cl.access'), render: (c) => (c.source === 'env' ? t('cl.env') : label('clmode', c.mode)) },
      { key: 'last', label: t('dashboard.last_scan'), render: (c) => (c.last_run ? timeEl(c.last_run) : t('common.never')) },
      { key: 'n', label: t('cl.certs'), align: 'right', render: (c) => c.certificates },
      { key: 'err', label: t('common.status'), cls: 'wrap', render: (c) => (c.error ? h('span', { class: 'tone-bad', title: c.error }, truncate(c.error, 36)) : badge(t('cluster.status_connected'), 'ok')) },
      { key: 'x', label: '', align: 'right', render: (c) => h('span', { class: 'row nowrap' },
        btn(t('common.test'), { small: true, icon: 'send', onClick: (e, b) => busy(b, async () => { try { const r = await api.post('/api/settings/clusters/' + enc(c.id) + '/test'); r.ok ? toast(t('cl.test_ok', { version: r.version || '?' }), 'ok') : toastError({ message: r.error || t('common.test_failed') }); } catch (x) { toastError(x); } }) }),
        c.editable ? btn('', { small: true, variant: 'ghost', icon: 'edit', title: t('common.edit'), onClick: () => clusterModal(c, () => view.reload(true)) }) : null,
        c.editable ? btn('', { small: true, variant: 'ghost', icon: 'trash', title: t('common.delete'), onClick: async () => { if (!(await confirmDialog({ title: t('cl.delete'), message: t('cl.delete_text', { name: c.name }), confirmLabel: t('common.delete'), danger: true }))) return; try { await api.del('/api/settings/clusters/' + enc(c.id)); toast(t('common.deleted'), 'ok'); window.dispatchEvent(new Event('cr:clusters')); view.reload(true); } catch (x) { toastError(x); } } }) : null) },
    ] })));
  }, { skeleton: () => tableSkeleton(3, 6) });
  return () => view.destroy();
}
