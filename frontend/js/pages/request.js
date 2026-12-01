import { h, icon, panel, pageHeader, btn, asyncView, skeleton, dl, phaseBadge, modeBadge, table, alertBox, emptyState, codeBlock, badge, setTitle, kindTag } from '../ui.js';
import { t, tn, label } from '../i18n.js';
import { api, saveText } from '../api.js';
import { state, can } from '../store.js';
import { href, enc } from '../router.js';
import { fmtDateTime, timeEl, duration, phaseTone, certHref, ownerText } from '../format.js';
import { actionLabel, errorText, noteText } from '../audit-text.js';
import { windowSummary } from '../cron.js';
import { cancelRequests, postponeRequests, applyNow, importCert, retryRequest, decideDialog, CANCELLABLE, POSTPONABLE } from './_actions.js';

const OPENS = ['Requested', 'PendingCA', 'Issued', 'AwaitingApproval', 'Waiting', 'Applying', 'Verifying'];

export default function mount(root, route) {
  const id = route.segments[1];
  setTitle(t('nav.renewals'));
  const body = h('div');
  root.append(body);
  let status = null;
  const view = asyncView(body, () => api.get('/api/requests/' + enc(id)), (r) => { status = r.status; return render(r, () => view.reload(true)); }, { skeleton: () => h('div', { class: 'stack' }, panel(null, skeleton(3)), panel(null, skeleton(6))) });
  const timer = setInterval(() => { if (status && OPENS.includes(status) && !document.hidden && !document.querySelector('.overlay')) view.reload(true); }, 8000);
  return () => { clearInterval(timer); view.destroy(); };
}

function issuerLabel(id) { const i = ((state.clusterMeta || {}).issuers || []).find((x) => x.id === id); return i ? `${i.name} (${i.type})` : id; }

function render(r, reload) {
  setTitle(`${r.namespace}/${r.cert_name}`);
  const op = can('operate');
  const issuer = ((state.clusterMeta || {}).issuers || []).find((x) => x.id === r.issuer_id);
  const manual = issuer ? issuer.type === 'manual' : r.issuer_id === 'manual';
  const actions = [];
  if (r.status === 'AwaitingApproval' && can('approve')) {
    actions.push(btn(t('appr.reject'), { variant: 'danger', icon: 'x', disabled: !r.can_decide, title: r.can_decide ? null : t('appr.cannot_decide'), onClick: () => decideDialog(r, 'reject', reload) }));
    actions.push(btn(t('appr.approve'), { variant: 'primary', icon: 'check', disabled: !r.can_decide, title: r.can_decide ? null : t('appr.cannot_decide'), onClick: () => decideDialog(r, 'approve', reload) }));
  }
  if (op) {
    if (r.status === 'PendingCA' && manual) actions.push(btn(t('req.import'), { variant: 'primary', icon: 'upload', onClick: () => importCert(r, reload) }));
    if (['Issued', 'Waiting'].includes(r.status)) actions.push(btn(t('req.apply_now'), { variant: 'primary', icon: 'play', onClick: () => applyNow(r, reload) }));
    if (POSTPONABLE.includes(r.status)) actions.push(btn(t('req.postpone'), { icon: 'clock', onClick: () => postponeRequests([r], reload) }));
    if (CANCELLABLE.includes(r.status)) actions.push(btn(t('req.cancel'), { icon: 'ban', onClick: () => cancelRequests([r], reload) }));
    if (['Failed', 'RolledBack', 'Cancelled'].includes(r.status)) actions.push(btn(t('req.retry'), { icon: 'renew', onClick: () => retryRequest(r) }));
  }
  const head = pageHeader(`${r.namespace}/${r.cert_name}`, { crumbs: [{ label: t('nav.renewals'), href: href('/renewals') }, { label: r.id }], badge: phaseBadge(r.status), actions,
    sub: h('span', null, r.cluster_name, ' · ', h('a', { href: certHref(r.uid) }, t('req.open_cert'))) });

  const tl = r.timeline || [];
  const timeline = panel(t('req.timeline'), h('ol', { class: 'timeline' }, tl.map((e, i) => {
    const prev = tl[i - 1];
    const dur = prev ? new Date(e.at) - new Date(prev.at) : null;
    return h('li', { class: `tl-${phaseTone(e.phase)}${i === tl.length - 1 ? ' is-last' : ''}` },
      h('span', { class: 'tl-dot', 'aria-hidden': 'true' }),
      h('div', { class: 'tl-body' }, h('div', { class: 'tl-head' }, h('strong', null, label('phase', e.phase)), h('span', { class: 'tl-time' }, timeEl(e.at, { absolute: true }), dur !== null ? h('span', { class: 'tl-dur num' }, ` +${duration(dur)}`) : null)),
        (e.code || e.note) ? h('div', { class: 'tl-note' }, noteText({ code: e.code, params: e.params, note: e.note }, 400)) : null));
  })));

  const ap = r.approval;
  const appr = ap && ap.required ? panel(t('req.approvals'), [
    dl([
      { label: t('req.ap_state'), value: badge(t('req.ap_' + ap.state), ap.state === 'approved' ? 'ok' : ap.state === 'rejected' ? 'bad' : 'warn') },
      { label: t('req.ap_needed'), value: t('req.ap_progress', { have: (ap.decisions || []).filter((d) => d.decision === 'approve').length, needed: ap.needed }) },
      { label: t('req.ap_reason'), value: ap.reason ? label('reason', ap.reason) : null },
      { label: t('req.ap_expires'), value: ap.expires_at ? [fmtDateTime(ap.expires_at), ' (', timeEl(ap.expires_at), ')'] : null },
    ]),
    ap.decisions && ap.decisions.length ? h('ul', { class: 'decisions' }, ap.decisions.map((d) => h('li', null, h('div', null, h('strong', null, d.by), ' ', badge(d.decision === 'approve' ? t('appr.approved_short') : t('appr.rejected_short'), d.decision === 'approve' ? 'ok' : 'bad'), ' ', timeEl(d.at)), d.comment ? h('div', { class: 'muted' }, d.comment) : null))) : h('p', { class: 'muted pad-top' }, t('req.no_decisions')),
  ]) : null;

  const plan = r.plan;
  const planCard = plan ? panel(t('req.plan'), dl([
    { label: t('req.plan_action'), value: plan.action },
    { label: t('req.plan_target'), value: plan.target, mono: true },
    { label: t('req.plan_consumers'), value: plan.restart_consumers && plan.restart_consumers.length ? h('ul', { class: 'plain-list' }, plan.restart_consumers.map((c) => h('li', null, typeof c === 'string' ? c : JSON.stringify(c)))) : t('req.none') },
    { label: t('req.plan_operators'), value: plan.operators && plan.operators.length ? plan.operators.join(', ') : t('req.none') },
    { label: t('cert.verify'), value: plan.verify_endpoint ? `${plan.verify_endpoint.host}:${plan.verify_endpoint.port}` : null, mono: true },
    { label: t('cert.chain'), value: plan.chain_valid === undefined ? null : badge(plan.chain_valid ? t('cert.chain_valid') : t('cert.chain_invalid'), plan.chain_valid ? 'ok' : 'bad') },
  ])) : null;

  const facts = panel(t('req.facts'), dl([
    { label: t('common.issuer'), value: issuerLabel(r.issuer_id) },
    { label: t('common.policy'), value: r.policy_name },
    { label: t('common.mode'), value: modeBadge(r.mode) },
    { label: t('renew.algorithm'), value: r.key_algorithm },
    { label: t('req.old_serial'), value: r.old_serial, mono: true, copy: r.old_serial },
    { label: t('req.new_serial'), value: r.new_serial, mono: true, copy: r.new_serial },
    { label: t('req.new_expiry'), value: r.new_not_after ? fmtDateTime(r.new_not_after) : null },
    { label: t('req.scheduled_for'), value: r.scheduled_for ? [fmtDateTime(r.scheduled_for), ' (', timeEl(r.scheduled_for), ')'] : null },
    { label: t('req.not_before'), value: r.not_before ? fmtDateTime(r.not_before) : null },
    { label: t('req.window'), value: r.window && r.window.enabled ? windowSummary(r.window) : null },
    { label: t('req.requested_by'), value: r.requested_by },
    { label: t('req.source'), value: label('source', r.source) },
    { label: t('req.created'), value: fmtDateTime(r.created_at) },
    { label: t('req.updated'), value: timeEl(r.updated_at) },
  ]));

  const csr = r.csr ? panel(t('req.csr'), codeBlock(r.csr, { label: `${r.subject || ''}`, download: btn(t('common.download'), { icon: 'download', small: true, variant: 'ghost', onClick: () => saveText(r.csr, `${r.cert_name}.csr`) }) })) : null;

  return h('div', { class: 'stack' }, head,
    r.error ? alertBox('bad', errorText(r), { title: t('req.error') }) : null,
    r.status === 'PendingCA' && manual ? alertBox('info', t('req.manual_hint'), { title: t('req.manual_title') }) : null,
    r.status === 'AwaitingApproval' && !r.can_decide && can('approve') ? alertBox('info', t('appr.cannot_decide')) : null,
    h('div', { class: 'detail-grid' }, h('div', { class: 'stack' }, timeline, csr), h('div', { class: 'stack' }, facts, appr, planCard)));
}
