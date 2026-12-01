import { h, icon, panel, pageHeader, emptyState, btn, busy, asyncView, tableSkeleton, table, statusBadge, phaseBadge, kindTag, truncate, input, select, toggle, checkbox, sortRows, paginate, pager, daysBar, toast, toastError, setTitle, debounce, badge, filterChips } from '../ui.js';
import { t, tn, label } from '../i18n.js';
import { api, download } from '../api.js';
import { state, can } from '../store.js';
import { href, parse, replaceQuery } from '../router.js';
import { certHref, requestHref, daysText, daysTone, ownerText, weakCrypto } from '../format.js';
import { refreshClusters } from '../session.js';
import { viewsControl } from '../views.js';
import { certTabs } from './_certtabs.js';
import { exportMenu } from './_inventory-export.js';
import { findingsCell } from './_findings.js';
import { SEVERITIES } from '../format.js';
import { scopeFilter, scopeValue, scopeQuery, inScope, scopeCounts, systemBadge, rememberScope } from '../ui.js';

const PAGE = 50;
const STATUSES = ['ok', 'expiring', 'critical', 'expired', 'invalid'];

function host(r) { return (r.hosts && r.hosts[0]) || (r.used_by && r.used_by[0]) || ''; }

function applyFilters(items, f) {
  const q = (f.q || '').trim().toLowerCase();
  return items.filter((r) => {
    if (!inScope(r, f.sys || 'all')) return false;
    if (f.status && r.status !== f.status) return false;
    if (f.kind && r.kind !== f.kind) return false;
    if (f.cluster && r.cluster !== f.cluster) return false;
    if (f.phase && r.phase !== f.phase) return false;
    if (f.owner && ![r.owner, r.owner_team, ...(r.owner_emails || [])].includes(f.owner)) return false;
    if (f.renewable && !(r.rotatable && !r.readonly && !r.ignored)) return false;
    if (f.critical && !r.critical) return false;
    if (f.tag && !(r.tags || []).includes(f.tag)) return false;
    if (f.finding && !(r.findings || []).some((x) => x.severity === f.finding)) return false;
    if (f.expiring && !(r.days_left !== null && r.days_left >= 0 && r.days_left <= Number(f.expiring))) return false;
    if (f.scope === 'readonly' && !r.readonly) return false;
    if (f.scope === 'ignored' && !r.ignored) return false;
    if (f.scope === 'weak' && !weakCrypto(r)) return false;
    if (f.scope === 'attention' && !(['expired', 'critical'].includes(r.status) || ['Failed', 'RolledBack'].includes(r.phase))) return false;
    if (q) {
      const hay = [r.name, r.namespace, r.subject, r.issuer, r.owner, r.owner_team, ...(r.owner_emails || []), ...(r.hosts || []), ...(r.used_by || []), ...(r.sans || []), r.serial, ...(r.tags || [])].join(' ').toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

export default function mount(root, route) {
  setTitle(t('nav.certificates'));
  const f = { ...route.query };
  f.sys = scopeQuery(scopeValue(route.query));
  if (!f.cluster && state.cluster) f.cluster = state.cluster;
  let sort = { key: f.sort || 'days', dir: f.dir || 'asc' };
  let page = Number(f.page) || 1;
  let items = [];
  const out = h('div');
  const bar = h('div', { class: 'filters' });
  const res = h('div');
  const chipsEl = h('div');

  const syncUrl = () => replaceQuery({ ...f, sort: sort.key === 'days' && sort.dir === 'asc' ? '' : sort.key, dir: sort.key === 'days' && sort.dir === 'asc' ? '' : sort.dir, page: page > 1 ? page : '' });

  let loaded = false;
  const FKEYS = ['q', 'status', 'kind', 'cluster', 'phase', 'owner', 'renewable', 'critical', 'expiring', 'scope', 'sys', 'tag', 'finding'];
  const views = viewsControl({ page: 'certificates', path: '/certificates',
    get: () => ({ ...f, sort: sort.key === 'days' && sort.dir === 'asc' ? '' : sort.key, dir: sort.key === 'days' && sort.dir === 'asc' ? '' : sort.dir }),
    apply: (flt, id) => {
      [...FKEYS, 'sort', 'dir', 'view'].forEach((k) => delete f[k]);
      if (flt) { Object.assign(f, flt); f.sys = flt.sys || ''; sort = { key: flt.sort || 'days', dir: flt.dir || 'asc' }; delete f.sort; delete f.dir; if (id) f.view = id; page = 1; }
      if (loaded) { drawBar(); draw(); }
    } });
  const actions = [
    views,
    exportMenu(() => f),
  ];
  if (can('operate')) actions.push(btn(t('cert.rescan'), { icon: 'renew', onClick: (e, b) => busy(b, async () => {
    try { await api.post('/api/discovery/run'); toast(t('cert.rescan_done'), 'ok'); await refreshClusters(); await view.reload(true); } catch (x) { toastError(x); }
  }) }));
  root.append(pageHeader(t('nav.certificates'), { actions }), h('div', { class: 'stack' }, certTabs('list'), bar, chipsEl, res));
  views.autoApply(route);

  function drawBar() {
    const uniq = (k) => [...new Set(items.map((r) => r[k]).filter(Boolean))].sort();
    const ownerVals = [...new Set(items.flatMap((r) => [r.owner, r.owner_team, ...(r.owner_emails || [])]).filter(Boolean))].sort();
    const opt = (all, vals, lbl) => [{ value: '', label: all }, ...vals.map((v) => ({ value: v, label: lbl ? lbl(v) : v }))];
    const on = (key) => (v) => { f[key] = v; page = 1; draw(); };
    const q = input({ value: f.q || '', placeholder: t('cert.search_ph'), type: 'search', onInput: debounce((v) => { f.q = v; page = 1; draw(); }, 200) });
    q.setAttribute('aria-label', t('common.search'));
    const clusters = state.clusters.map((c) => ({ value: c.id, label: c.name }));
    const tagVals = [...new Set(items.flatMap((r) => r.tags || []))].sort();
    bar.replaceChildren(...[
      h('div', { class: 'filter-search' }, icon('search'), q),
      scopeFilter({ value: f.sys || 'all', counts: scopeCounts(items), three: true, onChange: (v) => { f.sys = scopeQuery(v); page = 1; draw(); } }),
      select(opt(t('cert.f_status'), STATUSES, (v) => label('status', v)), { value: f.status || '', onChange: on('status'), ariaLabel: t('cert.f_status'), cls: 'filter-sel' }),
      select(opt(t('cert.f_kind'), uniq('kind'), (v) => label('kind', v)), { value: f.kind || '', onChange: on('kind'), ariaLabel: t('cert.f_kind'), cls: 'filter-sel' }),
      select([{ value: '', label: t('cert.f_cluster') }, ...clusters], { value: f.cluster || '', onChange: on('cluster'), ariaLabel: t('cert.f_cluster'), cls: 'filter-sel' }),
      select(opt(t('cert.f_phase'), uniq('phase'), (v) => label('phase', v)), { value: f.phase || '', onChange: on('phase'), ariaLabel: t('cert.f_phase'), cls: 'filter-sel' }),
      select(opt(t('cert.f_owner'), ownerVals, (v) => ownerText(v)), { value: f.owner || '', onChange: on('owner'), ariaLabel: t('cert.f_owner'), cls: 'filter-sel' }),
      select(opt(t('cert.f_tag'), tagVals, (v) => v), { value: f.tag || '', onChange: on('tag'), ariaLabel: t('cert.f_tag'), cls: 'filter-sel' }),
      select(opt(t('cert.f_finding'), SEVERITIES, (v) => t('severity.' + v)), { value: f.finding || '', onChange: on('finding'), ariaLabel: t('cert.f_finding'), cls: 'filter-sel' }),
      checkbox(t('cert.only_renewable'), { checked: !!f.renewable, onChange: (v) => { f.renewable = v ? '1' : ''; page = 1; draw(); } }),
      checkbox(t('cert.only_critical'), { checked: !!f.critical, onChange: (v) => { f.critical = v ? '1' : ''; page = 1; draw(); } }),
      Object.values(f).some((v) => v) ? btn(t('common.reset'), { variant: 'ghost', small: true, onClick: () => { Object.keys(f).forEach((k) => delete f[k]); rememberScope('all'); page = 1; views.setActive(''); drawBar(); draw(); } }) : null].filter(Boolean));
  }

  function drawChips() {
    const cl = (id) => (state.clusters.find((c) => c.id === id) || {}).name || id;
    const defs = [['q', 'common.search', (v) => `"${v}"`], ['status', 'cert.col_status', (v) => label('status', v)], ['kind', 'cert.col_kind', (v) => label('kind', v)], ['cluster', 'cert.col_cluster', cl],
      ['phase', 'cert.col_phase', (v) => label('phase', v)], ['owner', 'cert.col_owner', (v) => ownerText(v)], ['tag', 'cert.col_tags', (v) => v], ['finding', 'cert.col_findings', (v) => t('severity.' + v)],
      ['renewable', null, () => t('cert.only_renewable')], ['critical', null, () => t('cert.only_critical')], ['sys', null, (v) => t('scope.' + v)]];
    const items = defs.filter(([k]) => f[k]).map(([k, lk, fmt]) => ({ key: k, label: lk ? `${t(lk)}: ${fmt(f[k])}` : fmt(f[k]) }));
    chipsEl.replaceChildren(...[filterChips(items, (k) => { f[k] = ''; if (k === 'sys') rememberScope('all'); page = 1; drawBar(); draw(); })].filter(Boolean));
  }

  function draw() {
    syncUrl();
    drawChips();
    views.refresh();
    const rows = sortRows(applyFilters(items, f), sort.key, sort.dir, {
      days: (r) => r.days_left, name: (r) => `${r.namespace}/${r.name}`, host, status: (r) => STATUSES.indexOf(r.status), owner: (r) => ownerText(r.owner), request: (r) => (r.request ? 0 : 1),
      findings: (r) => { const i = SEVERITIES.findIndex((s) => (r.findings || []).some((x) => x.severity === s)); return (i < 0 ? 9 : i) * 1000 - (r.findings || []).length; },
    });
    const pg = paginate(rows, page, PAGE);
    page = pg.page;
    const onSort = (key) => { sort = { key, dir: sort.key === key && sort.dir === 'asc' ? 'desc' : 'asc' }; draw(); };
    const cols = [
      { key: 'status', label: t('cert.col_status'), sort: true, render: (r) => statusBadge(r.status) },
      { key: 'name', label: t('cert.col_name'), sort: true, cls: 'col-main', render: (r) => h('span', null, h('a', { class: 'cell-main', href: certHref(r.uid) }, truncate(`${r.namespace}/${r.name}`, 32)), systemBadge(r), (r.tags || []).length ? h('span', { class: 'cell-sub tag-list' }, r.tags.map((x) => h('span', { class: 'tag' }, x))) : null) },
      { key: 'kind', label: t('cert.col_kind'), sort: true, render: (r) => kindTag(r.kind) },
      { key: 'cluster_name', label: t('cert.col_cluster'), sort: true, render: (r) => truncate(r.cluster_name, 18) },
      { key: 'host', label: t('cert.col_host'), sort: true, render: (r) => truncate(host(r), 30) },
      { key: 'days', label: t('cert.col_days'), sort: true, align: 'right', render: (r) => h('span', { class: 'days-cell' }, h('span', { class: `days-val tone-${daysTone(r.days_left)}` }, r.days_left === null ? '' : daysText(r.days_left)), daysBar(r.days_left, daysTone(r.days_left))) },
      { key: 'owner', label: t('cert.col_owner'), sort: true, render: (r) => (r.owner === 'unknown' ? h('span', { class: 'muted' }, ownerText(r.owner)) : h('span', { class: 'owner-cell' }, truncate(r.owner, 22), r.owner_team ? h('span', { class: 'tag' }, r.owner_team) : null)) },
      { key: 'findings', label: t('cert.col_findings'), sort: true, render: (r) => findingsCell(r.findings) },
      { key: 'phase', label: t('cert.col_phase'), sort: true, render: (r) => phaseBadge(r.phase) },
      { key: 'request', label: t('cert.col_request'), sort: true, render: (r) => (r.request ? h('a', { href: requestHref(r.request.id), title: label('phase', r.request.status), class: 'req-ind' }, icon('renew', { size: 14 }), h('span', { class: 'sr-only' }, t('cert.open_request')), h('span', { 'aria-hidden': 'true' }, label('phase', r.request.status))) : '') },
    ];
    if (!rows.length) {
      res.replaceChildren(panel(null, emptyState(items.length ? t('cert.no_match') : t('cert.none'), items.length ? t('cert.no_match_text') : t('cert.none_text'), items.length ? btn(t('common.reset'), { onClick: () => { Object.keys(f).forEach((k) => delete f[k]); rememberScope('all'); views.setActive(''); drawBar(); draw(); } }) : (can('operate') ? btn(t('cert.rescan'), { icon: 'renew', variant: 'primary', onClick: () => api.post('/api/discovery/run').then(() => view.reload()).catch(toastError) }) : null))));
      return;
    }
    const tw = table({ columns: cols, rows: pg.items, rowKey: (r) => r.uid, rowHref: (r) => certHref(r.uid), sort, onSort, ariaLabel: t('nav.certificates'), rowClass: (r) => (r.status === 'expired' ? 'row-bad' : r.status === 'critical' ? 'row-warn' : '') });
    tw.classList.add('tall');
    res.replaceChildren(h('div', { class: 'panel' }, tw, pager(pg, (p) => { page = p; draw(); window.scrollTo(0, 0); })));
  }

  const view = asyncView(res, () => api.get('/api/certificates', { cluster: state.cluster }), (data) => { items = data; loaded = true; drawBar(); setTimeout(draw, 0); return h('div'); }, { skeleton: () => tableSkeleton(10, 7) });
  return () => view.destroy();
}
