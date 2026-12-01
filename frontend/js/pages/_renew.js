import { h, field, select, toggle, alertBox, formModal, toast, btn } from '../ui.js';
import { t, label } from '../i18n.js';
import { api } from '../api.js';
import { state } from '../store.js';
import { navigate, enc } from '../router.js';
import { refreshQueue } from '../session.js';

export const ALGOS = ['RSA-2048', 'RSA-3072', 'RSA-4096', 'ECDSA-P256', 'ECDSA-P384'];

export function modeOptions() {
  return [{ value: '', label: t('renew.mode_policy') }, { value: 'Manual', label: t('mode.Manual') }, { value: 'Auto', label: t('mode.Auto') }];
}

// Shared form for choosing issuer / algorithm / mode / dry run. Returns {el, values()}.
export function renewForm(rec, issuers) {
  const meta = state.clusterMeta || {};
  const issuerSel = select(issuers.map((i) => ({ value: i.id, label: `${i.name} (${i.type})` })), { value: issuers.some((i) => i.id === 'manual') ? 'manual' : (issuers[0] || {}).id, ariaLabel: t('common.issuer') });
  const algoSel = select(ALGOS.map((a) => ({ value: a, label: a })), { value: meta.key_algorithm || (rec && rec.key_algorithm) || 'RSA-3072', ariaLabel: t('renew.algorithm') });
  const modeSel = select(modeOptions(), { value: '', ariaLabel: t('common.mode') });
  const dry = toggle(t('renew.dry_run'), { hint: t('renew.dry_run_hint') });
  const el = h('div', { class: 'form' },
    rec && rec.critical ? alertBox('crit', t('renew.critical_text'), { title: t('renew.critical_title') }) : null,
    h('div', { class: 'form-grid' },
      field(t('common.issuer'), issuerSel, { hint: t('renew.issuer_hint') }),
      field(t('renew.algorithm'), algoSel),
      field(t('common.mode'), modeSel, { hint: t('renew.mode_hint') }),
      h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('renew.dry_run_title')), dry)));
  return { el, values: () => ({ issuer_id: issuerSel.value, key_algorithm: algoSel.value, mode: modeSel.value || null, dry_run: dry.input.checked }) };
}

export async function createRequest(rec, values) {
  const req = await api.post('/api/requests', { cluster: rec.cluster, certificate_id: rec.id, ...values });
  refreshQueue();
  return req;
}

export function openStartRenewal(rec) {
  const meta = state.clusterMeta || { issuers: [] };
  const form = renewForm(rec, meta.issuers || []);
  formModal({
    title: t('renew.start_title'), subtitle: `${rec.namespace}/${rec.name}`, body: form.el, submitLabel: t('renew.start'),
    submit: () => createRequest(rec, form.values()), onDone: (req) => { toast(t('renew.created'), 'ok'); navigate('/renewals/' + enc(req.id)); },
  });
}
