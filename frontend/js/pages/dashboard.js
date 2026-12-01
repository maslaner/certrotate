import { h, icon, panel, pageHeader, emptyState, btn, asyncView, skeleton, badge, statusBadge, phaseBadge, table, kindTag, truncate, setTitle } from '../ui.js';
import { t, tn, label } from '../i18n.js';
import { api } from '../api.js';
import { state, can } from '../store.js';
import { href, parse, replaceQuery } from '../router.js';
import { scopeFilter, scopeValue, scopeQuery } from '../ui.js';
import { fmtNum, fmtDateTime, timeEl, fmtMonth, daysText, certHref, parseCid, OPEN_STATUSES, ownerText, daysTone, statusTone } from '../format.js';
import { donut, columns, barRows, sparkline, legend } from '../charts.js';
import { actionLabel, activityLine } from '../audit-text.js';
import { healthCard, opsSection } from './_ops-panel.js';
import { setupPanel } from './_setup.js';

let sysQ = '';
const certs = (q) => href('/certificates', { ...q, sys: sysQ });

function kpi(labelText, value, to, tone, sub) {
  return h('a', { class: `kpi${tone && value > 0 ? ' kpi-' + tone : ''}`, href: to }, h('span', { class: 'kpi-label' }, labelText), h('span', { class: 'kpi-value num' }, fmtNum(value)), sub ? h('span', { class: 'kpi-sub' }, sub) : null);
}

export default function mount(root) {
  setTitle(t('nav.dashboard'));
  const head = pageHeader(t('nav.dashboard'), { sub: state.cluster ? (state.clusters.find((c) => c.id === state.cluster) || {}).name : t('dashboard.all_clusters_sub') });
  const body = h('div', { class: 'stack' });
  let scope = scopeValue(parse().query);
  sysQ = scopeQuery(scope);
  replaceQuery({ sys: sysQ });
  const scopeBar = h('div', { class: 'scope-bar' }, scopeFilter({ value: scope, three: true, onChange: (v) => { scope = v; sysQ = scopeQuery(v); replaceQuery({ sys: sysQ }); view.reload(true); } }));
  root.append(head, scopeBar, body);
  let last = '';
  const cl = state.cluster || '';

  async function load() {
    const [dash, clusters, ops, issuers, policies] = await Promise.all([api.get('/api/dashboard', { cluster: cl, scope }), api.get('/api/clusters'), api.get('/api/metrics/renewals', { cluster: cl }).catch(() => null), api.get('/api/issuers').catch(() => null), api.get('/api/policies').catch(() => null)]);
    return { ops, dash, issuers, policies, clusters: clusters.clusters.filter((c) => !(c.id === 'default' && c.source === 'env' && !c.server && !c.last_run)) };
  }

  const view = asyncView(body, load, (data) => {
    last = JSON.stringify(data);
    scopeBar.firstChild.update(undefined, data.dash.scope_counts);
    return render(data);
  }, { skeleton: () => h('div', { class: 'stack' }, h('div', { class: 'panel' }, h('div', { class: 'panel-body' }, skeleton(2, ['40%', '90%']))), h('div', { class: 'dash-grid' }, [1, 2, 3].map(() => h('div', { class: 'panel' }, h('div', { class: 'panel-body' }, skeleton(5))))) ) });

  // silent refresh every 60 s; DOM is only replaced when data changed
  const timer = setInterval(async () => {
    if (document.hidden) return;
    try {
      const data = await load();
      const s = JSON.stringify(data);
      if (s === last) return;
      last = s;
      body.replaceChildren(...[].concat(render(data)));
    } catch (e) { /* keep the last good view */ }
  }, 60000);

  return () => { clearInterval(timer); view.destroy(); };
}

function render({ dash: d, clusters, ops, issuers, policies }) {
  const setup = setupPanel({ clusters, issuers, policies });
  if (!clusters.length) {
    if (setup) return setup;
    return panel(null, emptyState(t('dashboard.no_clusters'), can('admin') ? t('dashboard.no_clusters_admin') : t('dashboard.no_clusters_user'), can('admin') ? btn(t('dashboard.add_cluster'), { variant: 'primary', icon: 'plus', href: href('/settings/clusters') }) : null));
  }
  const b = Object.fromEntries(d.buckets.map((x) => [x.label, x.count]));
  const exp30 = (b['0-7'] || 0) + (b['8-14'] || 0) + (b['15-30'] || 0);
  const open = OPEN_STATUSES.reduce((a, s) => a + ((d.requests || {})[s] || 0), 0);
  const pend = (d.requests || {}).AwaitingApproval || 0;
  const s = d.status;

  const healthStrip = h('ul', { class: 'cluster-strip', 'aria-label': t('dashboard.cluster_health') }, clusters.map((c) => {
    const bad = !!c.error;
    return h('li', { class: bad ? 'is-bad' : '' },
      h('span', { class: `status-dot ${bad ? 'tone-bad' : 'tone-ok'}`, 'aria-hidden': 'true' }),
      h('span', { class: 'cs-name' }, h('a', { href: certs({ cluster: c.id }) }, c.name)),
      h('span', { class: 'cs-state' }, bad ? t('cluster.status_error') : t('cluster.status_connected')),
      h('span', { class: 'cs-meta' }, tn('dashboard.cert_count', c.certificates)),
      h('span', { class: 'cs-meta' }, c.last_run ? [t('dashboard.last_scan'), ' ', timeEl(c.last_run)] : t('dashboard.never_scanned')),
      bad ? h('span', { class: 'cs-err', title: c.error }, c.error) : null);
  }));

  const kpis = h('div', { class: 'panel kpis' },
    kpi(t('dashboard.kpi_total'), d.total, certs({})),
    kpi(t('dashboard.kpi_healthy'), s.ok, certs({ status: 'ok' }), 'ok'),
    kpi(t('dashboard.kpi_exp30'), exp30, certs({ expiring: '30' }), 'warn'),
    kpi(t('dashboard.kpi_exp7'), b['0-7'] || 0, certs({ expiring: '7' }), 'crit'),
    kpi(t('dashboard.kpi_expired'), s.expired, certs({ status: 'expired' }), 'bad'),
    kpi(t('dashboard.kpi_attention'), d.needs_attention, certs({ scope: 'attention' }), 'crit'),
    kpi(t('dashboard.kpi_open'), open, href('/renewals'), null),
    kpi(t('dashboard.kpi_pending'), pend, href('/approvals'), pend ? 'warn' : null));

  const statusCard = panel(t('dashboard.by_status'), donut({
    ariaLabel: t('dashboard.by_status'), total: d.total, centerLabel: t('dashboard.certificates_short'),
    segments: [['ok', 'ok'], ['expiring', 'warn'], ['critical', 'crit'], ['expired', 'bad'], ['invalid', 'mute']].map(([k, tone]) => ({ label: t('status.' + k), value: s[k] || 0, tone })).filter((x, i) => x.value > 0 || i < 4),
  }));

  const tones = { expired: 'bad', '0-7': 'crit', '8-14': 'warn', '15-30': 'warn', '31-60': 'ok', '61-90': 'ok', '90+': 'ok' };
  const bucketLabel = (l) => (l === 'expired' ? t('bucket.expired') : l === '90+' ? t('bucket.over90') : l);
  const distCard = panel(t('dashboard.remaining_days'), [
    columns({ ariaLabel: t('dashboard.remaining_days'), height: 120, items: d.buckets.map((x) => ({ label: bucketLabel(x.label), title: `${bucketLabel(x.label)}${x.label === 'expired' || x.label === '90+' ? '' : ' ' + t('fmt.unit_d')}`, value: x.count, tone: tones[x.label] })) }),
    h('p', { class: 'chart-note' }, t('dashboard.days_note'))]);

  const scopeRow = (labelText, value, to, tone) => h('li', null, h('a', { href: to }, labelText), h('span', { class: `num scope-val${tone && value ? ' tone-' + tone : ''}` }, fmtNum(value)));
  const scopeCard = panel(t('dashboard.scope'), h('ul', { class: 'scope-list' },
    scopeRow(t('dashboard.scope_renewable'), d.managed, certs({ renewable: '1' })),
    scopeRow(t('dashboard.scope_monitored'), d.monitored_only, certs({ scope: 'readonly' })),
    scopeRow(t('dashboard.scope_critical'), d.critical_targets, certs({ critical: '1' })),
    scopeRow(t('dashboard.scope_unknown_owner'), d.unknown_owner, certs({ owner: 'unknown' }), 'warn'),
    scopeRow(t('dashboard.scope_weak'), d.weak_crypto, certs({ scope: 'weak' }), 'crit'),
    scopeRow(t('dashboard.scope_ignored'), d.ignored, certs({ scope: 'ignored' }))), { flush: true });

  const timelineCard = panel(t('dashboard.timeline'), [
    columns({ ariaLabel: t('dashboard.timeline'), height: 130, thin: true, items: d.timeline.map((m) => ({ label: fmtMonth(m.month).split(' ')[0], title: fmtMonth(m.month), value: m.count, tone: 'accent' })) }),
    h('p', { class: 'chart-note' }, t('dashboard.timeline_note'))]);

  const a = d.activity;
  const actCard = panel(t('dashboard.renewals_30d'), [
    h('div', { class: 'act-stats' },
      h('div', null, h('span', { class: 'act-num num' }, fmtNum(a.rotated)), h('span', { class: 'act-lbl' }, t('dashboard.act_rotated'))),
      h('div', null, h('span', { class: `act-num num${a.rolled_back ? ' tone-crit' : ''}` }, fmtNum(a.rolled_back)), h('span', { class: 'act-lbl' }, t('dashboard.act_rolled_back'))),
      h('div', null, h('span', { class: `act-num num${a.failed ? ' tone-bad' : ''}` }, fmtNum(a.failed)), h('span', { class: 'act-lbl' }, t('dashboard.act_failed')))),
    sparkline({ values: a.per_day.map((x) => x.count), ariaLabel: t('dashboard.act_spark') }),
    h('div', { class: 'spark-axis' }, h('span', null, t('dashboard.days_ago_30')), h('span', null, t('dashboard.today')))]);

  const rows = (obj, max = 6) => Object.entries(obj).sort((x, y) => y[1] - x[1]).slice(0, max);
  const bd = (title, items, mk) => h('div', { class: 'bd' }, h('h3', null, title), barRows({ ariaLabel: title, rows: items.map(([k, v]) => mk(k, v)) }));
  const breakdown = panel(t('dashboard.breakdowns'), h('div', { class: 'bd-grid' },
    bd(t('dashboard.bd_kind'), rows(d.by_kind), (k, v) => ({ label: label('kind', k), value: v, href: certs({ kind: k }) })),
    bd(t('dashboard.bd_cluster'), rows(d.by_cluster), (k, v) => { const c = clusters.find((x) => x.name === k); return { label: k, value: v, href: c ? certs({ cluster: c.id }) : null }; }),
    bd(t('dashboard.bd_key'), rows(d.by_key), (k, v) => ({ label: k, value: v })),
    bd(t('dashboard.bd_owner'), d.top_owners.map((o) => [o.owner, o.count]), (k, v) => ({ label: ownerText(k), value: v, href: certs({ owner: k }) })),
    bd(t('dashboard.bd_phase'), rows(d.by_phase), (k, v) => ({ label: label('phase', k), value: v, href: certs({ phase: k }) }))));

  const soonest = panel(t('dashboard.soonest'), d.soonest.length ? table({
    ariaLabel: t('dashboard.soonest'), rowKey: (r) => r.uid, rowHref: (r) => certHref(r.uid),
    columns: [
      { key: 'name', label: t('cert.col_name'), cls: 'col-main', render: (r) => h('a', { class: 'cell-main', href: certHref(r.uid) }, truncate(`${r.namespace}/${r.name}`, 34)) },
      { key: 'kind', label: t('cert.col_kind'), render: (r) => kindTag(r.kind) },
      { key: 'cluster', label: t('cert.col_cluster'), render: (r) => r.cluster_name },
      { key: 'owner', label: t('cert.col_owner'), render: (r) => ownerText(r.owner) },
      { key: 'phase', label: t('cert.col_phase'), render: (r) => phaseBadge(r.phase) },
      { key: 'days', label: t('cert.col_days'), align: 'right', render: (r) => h('span', { class: `days-val tone-${daysTone(r.days_left)}` }, daysText(r.days_left)) },
    ], rows: d.soonest }) : emptyState(t('dashboard.none_expiring')), { flush: true, actions: btn(t('dashboard.view_all'), { small: true, variant: 'ghost', href: certs({}) }) });

  const recent = panel(t('dashboard.recent'), d.recent.length ? h('ul', { class: 'activity' }, d.recent.map((r) => h('li', null,
    h('div', { class: 'act-main' }, h('strong', null, actionLabel(r.action)), ' ', activityLine(r)),
    h('div', { class: 'act-meta' }, r.actor, ' · ', timeEl(r.at))))) : emptyState(t('dashboard.no_activity')), { flush: true, actions: btn(t('dashboard.view_all'), { small: true, variant: 'ghost', href: href('/audit') }) });

  return h('div', { class: 'stack' }, setup, healthStrip, kpis,
    h('div', { class: 'dash-grid dash-3' }, statusCard, distCard, scopeCard),
    h('div', { class: 'dash-grid dash-2-1' }, opsSection(ops), healthCard(d.findings)),
    h('div', { class: 'dash-grid dash-2-1' }, timelineCard, actCard),
    breakdown,
    h('div', { class: 'dash-grid dash-2-1' }, soonest, recent));
}
