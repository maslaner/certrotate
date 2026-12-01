// Request actions shared by the queue and the request detail page.
import { h, field, input, textarea, formModal, modal, btn, badge, confirmDialog, toast, toastError, alertBox, radioGroup, select } from '../ui.js';
import { t, tn, has } from '../i18n.js';
import { api } from '../api.js';
import { can } from '../store.js';
import { fromLocalInput, toLocalInput } from '../format.js';
import { refreshQueue } from '../session.js';
import { navigate, enc } from '../router.js';

export const CANCELLABLE = ['Requested', 'PendingCA', 'Issued', 'AwaitingApproval', 'Waiting'];
export const POSTPONABLE = ['Issued', 'AwaitingApproval', 'Waiting'];

export const APPROVABLE = ['AwaitingApproval'];

// Per-item result of a bulk call; shown whenever at least one item was refused.
export function bulkResultDialog(res, title) {
  const rows = res.results.map((r) => h('tr', null,
    h('td', { 'data-label': t('bulk.col_item') }, r.name || r.id),
    h('td', { 'data-label': t('bulk.col_result') }, badge(r.ok ? t('bulk.done') : t('bulk.refused'), r.ok ? 'ok' : 'bad'), r.ok ? null : h('div', { class: 'muted bulk-why' }, errorText(r)))));
  const tbl = h('table', { class: 'table stackable', 'aria-label': t('bulk.result_title') }, h('thead', null, h('tr', null, h('th', { scope: 'col' }, t('bulk.col_item')), h('th', { scope: 'col' }, t('bulk.col_result')))), h('tbody', null, rows));
  const m = modal({ title: title || t('bulk.result_title'), size: 'md', body: h('div', { class: 'stack' }, alertBox(res.failed ? 'warn' : 'ok', t('bulk.result_summary', { ok: res.ok, failed: res.failed, total: res.total })), h('div', { class: 'table-wrap', tabindex: '0', role: 'region', 'aria-label': t('bulk.result_title') }, tbl)), actions: [] });
  m.setActions([btn(t('common.close'), { variant: 'primary', onClick: () => m.close() })]);
  return m;
}

function errorText(r) {
  const key = `errors.${r.code}`;
  return has(key) ? t(key, r.params || {}) : (r.message || r.code || '');
}

async function runBulk(kind, ids, payload, okKey, done) {
  const res = await api.post(`/api/bulk/requests/${kind}`, { ids, ...payload });
  if (res.failed) bulkResultDialog(res); else toast(tn(okKey, res.ok), 'ok');
  refreshQueue();
  done && done();
  return res;
}

export async function cancelRequests(reqs, done) {
  const list = reqs.filter((r) => CANCELLABLE.includes(r.status));
  if (!list.length) { toast(t('req.nothing_to_do'), 'info'); return; }
  const yes = await confirmDialog({ title: t('req.cancel_title'), message: tn('req.cancel_text', list.length), confirmLabel: t('req.cancel'), cancelLabel: t('common.back'), danger: true });
  if (!yes) return;
  try { await runBulk('cancel', list.map((r) => r.id), {}, 'req.cancelled', done); } catch (e) { toastError(e); }
}

export function postponeRequests(reqs, done) {
  const list = reqs.filter((r) => POSTPONABLE.includes(r.status));
  if (!list.length) { toast(t('req.nothing_to_do'), 'info'); return; }
  const when = input({ type: 'datetime-local', value: toLocalInput(new Date(Date.now() + 24 * 3600 * 1000)) });
  const why = textarea({ rows: 2, placeholder: t('bulk.reason_ph') });
  const f = field(t('req.postpone_until'), when, { hint: t('req.postpone_hint') });
  const fr = field(t('bulk.reason'), why);
  formModal({ title: t('req.postpone_title'), subtitle: tn('req.selected_count', list.length), size: 'sm', body: h('div', { class: 'form' }, f, fr), submitLabel: t('req.postpone'),
    validate: () => { f.setError(when.value ? '' : t('common.required')); fr.setError(why.value.trim() ? '' : t('common.required')); return !!when.value && !!why.value.trim(); },
    submit: async () => { await runBulk('postpone', list.map((r) => r.id), { until: fromLocalInput(when.value), reason: why.value.trim() }, 'req.postponed', done); } });
}

export function approveRequests(reqs, done) {
  const list = reqs.filter((r) => APPROVABLE.includes(r.status));
  if (!list.length) { toast(t('req.nothing_to_do'), 'info'); return; }
  const comment = textarea({ rows: 2, placeholder: t('appr.comment_ph') });
  formModal({ title: t('bulk.approve_title'), subtitle: tn('req.selected_count', list.length), size: 'sm', body: h('div', { class: 'form' }, h('p', { class: 'muted' }, t('bulk.approve_text')), field(t('appr.comment'), comment, { optional: true })),
    submitLabel: t('appr.approve'), submit: async () => { await runBulk('approve', list.map((r) => r.id), { comment: comment.value.trim() }, 'bulk.approved', done); } });
}

export function applyNow(req, done) {
  const admin = can('admin');
  let override = false;
  const body = h('div', { class: 'form' }, h('p', null, t('req.apply_text')),
    req.status === 'Waiting' && admin ? radioGroup('apply-mode', [{ value: 'window', label: t('req.apply_window'), hint: t('req.apply_window_hint') }, { value: 'override', label: t('req.apply_override'), hint: t('req.apply_override_hint') }], 'window', (v) => { override = v === 'override'; }) : null);
  formModal({ title: t('req.apply_title'), subtitle: `${req.namespace}/${req.cert_name}`, size: 'sm', body, submitLabel: t('req.apply_now'),
    submit: async () => {
      if (override && !(await confirmDialog({ title: t('req.override_title'), message: t('req.override_text'), confirmLabel: t('req.override_confirm'), danger: true }))) return false;
      await api.post(`/api/requests/${enc(req.id)}/apply`, { override_window: override });
      toast(t('req.apply_started'), 'ok'); refreshQueue(); done && done();
    } });
}

export function importCert(req, done) {
  const cert = textarea({ rows: 8, mono: true, placeholder: '-----BEGIN CERTIFICATE-----' });
  const chain = textarea({ rows: 5, mono: true, placeholder: '-----BEGIN CERTIFICATE-----' });
  const body = h('div', { class: 'form' }, h('p', { class: 'muted' }, t('req.import_text')),
    field(t('req.import_cert'), cert), field(t('req.import_chain'), chain, { optional: true, hint: t('req.import_chain_hint') }));
  const m = formModal({ title: t('req.import_title'), size: 'lg', body, submitLabel: t('req.import'),
    validate: () => { if (!cert.value.trim()) { m.showError(t('req.import_empty')); return false; } return true; },
    submit: async () => { await api.post(`/api/requests/${enc(req.id)}/import`, { certificate: cert.value.trim(), chain: chain.value.trim() || null }); toast(t('req.imported'), 'ok'); refreshQueue(); done && done(); } });
}

export async function retryRequest(req) {
  try {
    const n = await api.post(`/api/requests/${enc(req.id)}/retry`);
    toast(t('req.retried'), 'ok'); refreshQueue();
    navigate('/renewals/' + enc(n.id));
  } catch (e) { toastError(e); }
}

export function decideDialog(req, decision, done) {
  const comment = textarea({ rows: 3, placeholder: t('appr.comment_ph') });
  const approve = decision === 'approve';
  const cf = field(t('appr.comment'), comment, { optional: approve });
  formModal({ title: approve ? t('appr.approve_title') : t('appr.reject_title'), subtitle: `${req.namespace}/${req.cert_name} · ${req.cluster_name}`, size: 'sm', danger: !approve,
    body: h('div', { class: 'form' }, h('p', { class: 'muted' }, approve ? t('appr.approve_text') : t('appr.reject_text')), cf),
    submitLabel: approve ? t('appr.approve') : t('appr.reject'),
    validate: () => { if (!approve && !comment.value.trim()) { cf.setError(t('common.required')); return false; } cf.setError(''); return true; },
    submit: async () => { await api.post(`/api/requests/${enc(req.id)}/${decision}`, { comment: comment.value.trim() }); toast(approve ? t('appr.approved') : t('appr.rejected'), 'ok'); refreshQueue(); done && done(); } });
}
