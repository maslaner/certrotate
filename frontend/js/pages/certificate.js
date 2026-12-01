import { h, icon, panel, pageHeader, btn, busy, asyncView, skeleton, dl, statusBadge, phaseBadge, kindTag, table, daysBar, alertBox, confirmDialog, toast, toastError, emptyState, copyButton, badge, setTitle, mono, modeBadge } from '../ui.js';
import { systemBadge } from '../ui.js';
import { t, label, tn } from '../i18n.js';
import { api } from '../api.js';
import { can } from '../store.js';
import { href, navigate } from '../router.js';
import { fmtDateTime, timeEl, daysText, daysTone, ownerText, requestHref, certHref } from '../format.js';
import { actionLabel, activityLine, noteText } from '../audit-text.js';
import { openStartRenewal } from './_renew.js';
import { refreshQueue } from '../session.js';
import { annotationsPanel, ownerSourceLabel } from './_annotations.js';
import { findingItem } from './_findings.js';
import { tabs as tabBar } from '../ui.js';

const list = (arr) => (arr && arr.length ? h('ul', { class: 'plain-list' }, arr.map((x) => h('li', null, typeof x === 'string' ? x : JSON.stringify(x)))) : null);

export default function mount(root, route) {
  const uid = route.segments.slice(1).join('/');
  const body = h('div');
  root.append(body);
  setTitle(t('nav.certificates'));
  const view = asyncView(body, async () => {
    const [rec, audit] = await Promise.all([api.get('/api/certificates/' + uid.split('/').map(encodeURIComponent).join('/')), api.get('/api/certificates/' + uid.split('/').map(encodeURIComponent).join('/') + '/audit').catch(() => [])]);
    return { rec, audit };
  }, ({ rec, audit }) => render(rec, audit, view), { skeleton: () => h('div', { class: 'stack' }, panel(null, skeleton(4)), panel(null, skeleton(6))) });
  return () => view.destroy();
}

function render(r, audit, view) {
  setTitle(`${r.namespace}/${r.name}`);
  const open = r.requests.find((q) => ['Requested', 'PendingCA', 'Issued', 'AwaitingApproval', 'Waiting', 'Applying', 'Verifying'].includes(q.status));
  const prev = r.state && r.state.previous;
  const canRoll = can('operate') && prev && new Date(prev.keep_until) > new Date();
  const actions = [];
  if (open) actions.push(btn(t('cert.open_request'), { href: requestHref(open.id), icon: 'renew' }));
  if (canRoll) actions.push(btn(t('cert.rollback'), { icon: 'rollback', onClick: async (e, b) => {
    if (!(await confirmDialog({ title: t('cert.rollback_title'), message: t('cert.rollback_text', { until: fmtDateTime(prev.keep_until) }), confirmLabel: t('cert.rollback'), danger: true }))) return;
    await busy(b, async () => { try { await api.post('/api/certificates/' + r.uid.split('/').map(encodeURIComponent).join('/') + '/rollback'); toast(t('cert.rolled_back'), 'ok'); refreshQueue(); view.reload(true); } catch (x) { toastError(x); } });
  } }));
  if (can('operate') && r.rotatable && !r.readonly && !open) actions.push(btn(t('renew.start'), { variant: 'primary', icon: 'renew', onClick: () => openStartRenewal(r) }));

  const head = pageHeader(`${r.namespace}/${r.name}`, { crumbs: [{ label: t('nav.certificates'), href: href('/certificates') }, { label: r.cluster_name }], badge: [statusBadge(r.status), phaseBadge(r.phase)], actions });

  const validity = h('span', { class: 'days-cell' }, `${fmtDateTime(r.not_before)} - ${fmtDateTime(r.not_after)}`);
  const facts = panel(t('cert.facts'), dl([
    { label: t('cert.subject'), value: r.subject, mono: true },
    { label: t('cert.sans'), value: r.sans && r.sans.length ? h('ul', { class: 'plain-list mono' }, r.sans.map((s) => h('li', null, s))) : null },
    { label: t('cert.issuer'), value: r.issuer, mono: true },
    { label: t('cert.serial'), value: r.serial, mono: true, copy: r.serial },
    { label: t('cert.fingerprint'), value: r.fingerprint, mono: true, copy: r.fingerprint },
    { label: t('cert.validity'), value: validity },
    { label: t('cert.days_left'), value: h('span', { class: 'days-cell' }, h('span', { class: `days-val tone-${daysTone(r.days_left)}` }, daysText(r.days_left)), daysBar(r.days_left, daysTone(r.days_left))) },
    { label: t('cert.key'), value: `${r.key_algorithm || ''}${r.key_size ? ' / ' + r.key_size : ''}` },
    { label: t('cert.signature'), value: r.signature_algorithm },
    { label: t('cert.chain'), value: badge(r.chain_valid ? t('cert.chain_valid') : t('cert.chain_invalid'), r.chain_valid ? 'ok' : 'bad') },
    r.self_signed ? { label: t('cert.self_signed'), value: t('common.yes') } : null,
  ]));

  const roles = list(r.roles); const ops = list(r.operators);
  const used = panel(t('cert.used'), dl([
    { label: t('cert.kind'), value: kindTag(r.kind) },
    { label: t('cert.used_by'), value: list(r.used_by) },
    { label: t('cert.hosts'), value: list(r.hosts) },
    { label: t('cert.verify'), value: r.verify ? `${r.verify.host}:${r.verify.port}${r.verify.server_name && r.verify.server_name !== r.verify.host ? ` (SNI ${r.verify.server_name})` : ''}` : null, mono: true },
    { label: t('cert.termination'), value: r.termination },
    { label: t('cert.roles'), value: roles },
    { label: t('cert.operators'), value: ops },
    { label: t('cert.critical'), value: r.critical ? badge(t('common.yes'), 'crit') : null },
    { label: t('cert.system'), value: r.system ? h('span', null, systemBadge(r), ' ', t('scope.reason_' + (r.system_reason || 'namespace'))) : r.system_reason === 'override_user' ? t('scope.reason_override_user') : null },
    { label: t('cert.readonly'), value: r.readonly ? t('cert.readonly_text') : null },
    { label: t('cert.ignored'), value: r.ignored ? t('common.yes') : null },
  ]));

  const last = r.state && r.state.lastRotation;
  const rot = panel(t('cert.rotation'), [
    dl([
      { label: t('cert.owner'), value: ownerText(r.owner) },
      { label: t('cert.owner_emails'), value: r.owner_emails && r.owner_emails.length ? r.owner_emails.join(', ') : null },
      { label: t('cert.owner_team'), value: r.owner_team || null },
      { label: t('ann.owner_source'), value: ownerSourceLabel(r) },
      { label: t('cert.last_rotation'), value: last ? [timeEl(last.at), ` · ${last.by}`] : t('common.never') },
      { label: t('cert.prev_serial'), value: prev ? prev.serial : null, mono: true },
      { label: t('cert.prev_keep'), value: prev ? fmtDateTime(prev.keep_until) : null },
      { label: t('cert.state_error'), value: r.state && r.state.error ? h('span', { class: 'tone-bad' }, r.state.error) : null },
    ]),
  ]);

  const hist = panel(t('cert.requests'), r.requests.length ? table({
    ariaLabel: t('cert.requests'), rowKey: (q) => q.id, rowHref: (q) => requestHref(q.id), columns: [
      { key: 'id', label: t('req.col_id'), cls: 'col-main', render: (q) => h('a', { href: requestHref(q.id), class: 'mono' }, q.id) },
      { key: 'status', label: t('common.status'), render: (q) => phaseBadge(q.status) },
      { key: 'mode', label: t('common.mode'), render: (q) => (q.mode ? modeBadge(q.mode) : '') },
      { key: 'by', label: t('req.requested_by'), render: (q) => q.requested_by },
      { key: 'at', label: t('req.created'), render: (q) => timeEl(q.created_at) },
    ], rows: r.requests }) : emptyState(t('cert.no_requests'), null, can('operate') && r.rotatable && !r.readonly ? btn(t('renew.start'), { variant: 'primary', onClick: () => openStartRenewal(r) }) : null), { flush: true });

  const trail = panel(t('cert.audit'), audit.length ? h('ul', { class: 'activity' }, audit.slice(0, 30).map((a) => h('li', null,
    h('div', { class: 'act-main' }, h('strong', null, actionLabel(a.action)), noteText(a, 140) ? h('span', { class: 'muted' }, ' ' + noteText(a, 140)) : null),
    h('div', { class: 'act-meta' }, a.actor, ' · ', timeEl(a.at))))) : emptyState(t('dashboard.no_activity')), { flush: true });

  // Overview / Findings tabs: both panes stay in the DOM, the tab toggles which one is visible.
  const fl = r.findings || [];
  const overview = h('div', { class: 'detail-grid', id: 'cert-pane-overview' }, h('div', { class: 'stack' }, facts, used), h('div', { class: 'stack' }, rot, annotationsPanel(r, () => view.reload(true)), hist, trail));
  const findingsPane = h('div', { class: 'stack', id: 'cert-pane-findings', hidden: true },
    panel(t('cert.findings'), fl.length ? h('ul', { class: 'findings' }, fl.map(findingItem)) : emptyState(t('health.none_cert'), t('health.none_cert_text')), { flush: !fl.length }));
  const ids = ['overview', 'findings'];
  const show = (id) => {
    overview.hidden = id !== 'overview';
    findingsPane.hidden = id !== 'findings';
    tabsEl.querySelectorAll('.tab').forEach((b, i) => { const on = ids[i] === id; b.classList.toggle('is-active', on); b.setAttribute('aria-selected', on ? 'true' : 'false'); });
  };
  const initial = new URLSearchParams((location.hash.split('?')[1] || '')).get('tab') === 'findings' ? 'findings' : 'overview';
  const tabsEl = tabBar([{ id: 'overview', label: t('cert.tab_overview'), onClick: show }, { id: 'findings', label: t('cert.tab_findings'), count: fl.length, alert: fl.some((x) => ['critical', 'high'].includes(x.severity)), onClick: show }], initial, { ariaLabel: t('cert.tabs') });
  show(initial);

  return h('div', { class: 'stack' }, head,
    r.critical ? alertBox('crit', t('cert.critical_text'), { title: t('cert.critical_title') }) : null,
    r.status === 'expired' ? alertBox('bad', t('cert.expired_text')) : null,
    tabsEl, overview, findingsPane);
}
