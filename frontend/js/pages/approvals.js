import { h, icon, panel, pageHeader, btn, asyncView, skeleton, dl, phaseBadge, modeBadge, table, alertBox, emptyState, badge, setTitle, kindTag, truncate } from '../ui.js';
import { t, tn, label } from '../i18n.js';
import { api } from '../api.js';
import { state, can } from '../store.js';
import { href, enc } from '../router.js';
import { fmtDateTime, timeEl, certHref, requestHref } from '../format.js';
import { decideDialog } from './_actions.js';
import { describeCron } from '../cron.js';
import { refreshQueue } from '../session.js';

function whyNot(r) {
  const me = state.user.username;
  if (!can('approve')) return t('appr.why_role');
  if (r.requested_by === me) return t('appr.why_own');
  if (((r.approval || {}).decisions || []).some((d) => d.by === me)) return t('appr.why_decided');
  return t('appr.cannot_decide');
}

function card(r, reload) {
  const ap = r.approval || {};
  const have = (ap.decisions || []).filter((d) => d.decision === 'approve').length;
  const p = r.plan || {};
  const decide = can('approve');
  const acts = h('div', { class: 'appr-actions' },
    btn(t('appr.reject'), { variant: 'danger', icon: 'x', disabled: !r.can_decide, onClick: () => decideDialog(r, 'reject', reload) }),
    btn(t('appr.approve'), { variant: 'primary', icon: 'check', disabled: !r.can_decide, onClick: () => decideDialog(r, 'approve', reload) }));
  return h('article', { class: 'panel appr-card', 'aria-label': `${r.namespace}/${r.cert_name}` },
    h('div', { class: 'appr-head' },
      h('div', { class: 'grow' }, h('h2', null, h('a', { href: requestHref(r.id) }, `${r.namespace}/${r.cert_name}`)), h('div', { class: 'muted' }, kindTag(r.kind), ' ', r.cluster_name, ' · ', t('appr.requested_by', { user: r.requested_by }), ' ', timeEl(r.created_at))),
      h('div', { class: 'appr-badges' }, ap.reason ? badge(label('reason', ap.reason), ap.reason === 'critical' ? 'crit' : 'warn') : null, modeBadge(r.mode), badge(t('appr.progress', { have, needed: ap.needed || 1 }), 'info', { dot: false }))),
    h('div', { class: 'appr-body' },
      dl([
        { label: t('appr.what'), value: p.action ? `${p.action}` : t('appr.what_default') },
        { label: t('req.plan_target'), value: p.target, mono: true },
        { label: t('appr.when'), value: r.scheduled_for ? [fmtDateTime(r.scheduled_for), ' (', timeEl(r.scheduled_for), ')'] : (r.window && r.window.enabled ? `${describeCron(r.window.cron)} (${r.window.timezone})` : t('appr.when_after')) },
        { label: t('req.plan_consumers'), value: p.restart_consumers && p.restart_consumers.length ? p.restart_consumers.map((c) => (typeof c === 'string' ? c : JSON.stringify(c))).join(', ') : t('req.none') },
        { label: t('req.plan_operators'), value: p.operators && p.operators.length ? p.operators.join(', ') : null },
        { label: t('req.new_expiry'), value: r.new_not_after ? fmtDateTime(r.new_not_after) : null },
        { label: t('req.ap_expires'), value: ap.expires_at ? timeEl(ap.expires_at) : null },
      ]),
      ap.decisions && ap.decisions.length ? h('ul', { class: 'decisions' }, ap.decisions.map((d) => h('li', null, h('strong', null, d.by), ' ', badge(d.decision === 'approve' ? t('appr.approved_short') : t('appr.rejected_short'), d.decision === 'approve' ? 'ok' : 'bad'), ' ', timeEl(d.at), d.comment ? h('div', { class: 'muted' }, d.comment) : null))) : null),
    h('div', { class: 'appr-foot' }, r.can_decide ? h('span', { class: 'muted' }, t('appr.can_decide')) : h('span', { class: 'muted' }, icon('info', { size: 14 }), ' ', whyNot(r)), decide || true ? acts : null));
}

export default function mount(root) {
  setTitle(t('nav.approvals'));
  const body = h('div');
  root.append(pageHeader(t('nav.approvals'), { sub: t('appr.sub') }), body);
  const view = asyncView(body, async () => {
    const [pending, all] = await Promise.all([api.get('/api/approvals'), api.get('/api/requests', { limit: 500 })]);
    return { pending, hist: all.filter((r) => r.status !== 'AwaitingApproval' && r.approval && r.approval.decisions && r.approval.decisions.length) };
  }, ({ pending, hist }) => {
    refreshQueue();
    const histTable = hist.length ? table({ ariaLabel: t('appr.history'), rowKey: (r) => r.id, rowHref: (r) => requestHref(r.id), columns: [
      { key: 'name', label: t('cert.col_name'), cls: 'col-main', render: (r) => h('a', { href: requestHref(r.id) }, truncate(`${r.namespace}/${r.cert_name}`, 36)) },
      { key: 'cluster', label: t('cert.col_cluster'), render: (r) => r.cluster_name },
      { key: 'decision', label: t('appr.decision'), render: (r) => r.approval.decisions.map((d) => h('span', { class: 'cell-sub-inline' }, d.by, ' ', badge(d.decision === 'approve' ? t('appr.approved_short') : t('appr.rejected_short'), d.decision === 'approve' ? 'ok' : 'bad'), ' ')) },
      { key: 'comment', label: t('appr.comment'), render: (r) => truncate(r.approval.decisions.map((d) => d.comment).filter(Boolean).join(' / '), 40) },
      { key: 'status', label: t('common.status'), render: (r) => phaseBadge(r.status) },
      { key: 'at', label: t('common.time'), render: (r) => timeEl(r.approval.decisions[r.approval.decisions.length - 1].at) },
    ], rows: hist }) : emptyState(t('appr.no_history'));
    return h('div', { class: 'stack' },
      pending.length ? h('div', { class: 'stack' }, pending.map((r) => card(r, () => view.reload(true)))) : panel(null, emptyState(t('appr.none'), t('appr.none_text'))),
      h('section', null, h('h2', { class: 'section-title' }, t('appr.history')), h('div', { class: 'panel' }, histTable)));
  });
  return () => view.destroy();
}
