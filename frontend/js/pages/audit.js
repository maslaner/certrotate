import { h, icon, panel, pageHeader, btn, busy, asyncView, table, badge, emptyState, alertBox, field, input, select, toast, toastError, setTitle, tableSkeleton, truncate, debounce, dropdown, segmented } from '../ui.js';
import { t, tn, label, lang } from '../i18n.js';
import { api, download } from '../api.js';
import { state } from '../store.js';
import { href, replaceQuery } from '../router.js';
import { timeEl, fmtDateTime, parseCid, certHref } from '../format.js';
import { actionLabel, noteText } from '../audit-text.js';
import { viewsControl } from '../views.js';

const BASE_KEYS = ['seq', 'at', 'actor', 'action', 'cluster', 'certificate'];

export default function mount(root, route) {
  setTitle(t('nav.audit'));
  const f = { actor: '', action: '', cluster: '', since: '', until: '', q: '', ...route.query };
  const knownActions = new Set();
  const out = h('div');
  const bar = h('div', { class: 'filters' });
  let verifyBox = h('div');
  let reportLang = lang();

  const reportsMenu = () => [
    { label: t('audit.rep_inventory'), icon: 'download', onClick: () => download('/api/reports/inventory.csv', { cluster: state.cluster }).catch(toastError) },
    { label: t('audit.rep_rotations'), icon: 'download', onClick: () => download('/api/reports/rotations.csv', { cluster: state.cluster }).catch(toastError) },
    { label: t('audit.rep_audit'), icon: 'download', onClick: () => download('/api/reports/audit.csv').catch(toastError) },
    { divider: true },
    { label: t('audit.rep_pdf', { lang: reportLang.toUpperCase() }), icon: 'download', onClick: () => download('/api/reports/summary.pdf', { lang: reportLang, cluster: state.cluster }).catch(toastError) },
  ];
  const repBtn = btn(t('audit.reports'), { icon: 'download' });
  const verifyBtn = btn(t('audit.verify'), { icon: 'shield', onClick: (e, b) => busy(b, async () => {
    try {
      const r = await api.get('/api/audit/verify');
      verifyBox.replaceChildren(r.ok ? alertBox('ok', t('audit.verify_ok', { n: r.records }), { title: t('audit.verify_title') }) : alertBox('bad', t('audit.verify_broken', { seq: r.broken_at !== undefined ? r.broken_at : (r.seq !== undefined ? r.seq : '?'), n: r.records }), { title: t('audit.verify_failed') }));
      if (r.head) verifyBox.firstChild.appendChild(h('div', { class: 'mono muted', title: r.head }, `${t('audit.head')}: ${String(r.head).slice(0, 16)}...`));
    } catch (x) { toastError(x); }
  }) });
  const KEYS = ['actor', 'action', 'cluster', 'since', 'until', 'q'];
  const views = viewsControl({ page: 'audit', path: '/audit', get: () => f,
    apply: (flt) => { KEYS.forEach((k) => { f[k] = (flt && flt[k]) || ''; }); drawBar(); load(); } });
  root.append(pageHeader(t('nav.audit'), { actions: [views, verifyBtn, btn(t('audit.export_csv'), { icon: 'download', onClick: (e, b) => busy(b, () => download('/api/reports/audit.csv').catch(toastError)) }), dropdown(repBtn, reportsMenu, { align: 'right' })] }), h('div', { class: 'stack' }, verifyBox, bar, out));

  function drawBar() {
    const upd = (k) => (v) => { f[k] = v; load(); };
    const clusterOpts = [{ value: '', label: t('cert.f_cluster') }, ...state.clusters.map((c) => ({ value: c.id, label: c.name }))];
    const actionOpts = [{ value: '', label: t('audit.f_action') }, ...[...knownActions].sort().map((a) => ({ value: a, label: actionLabel(a) }))];
    const dq = debounce((k, v) => { f[k] = v; load(); }, 350);
    bar.replaceChildren(
      h('div', { class: 'filter-search' }, icon('search'), input({ type: 'search', value: f.q, placeholder: t('audit.search_ph'), onInput: (v) => dq('q', v) })),
      input({ value: f.actor, placeholder: t('audit.f_actor'), cls: 'filter-in', onInput: (v) => dq('actor', v) }),
      select(actionOpts, { value: f.action, onChange: upd('action'), ariaLabel: t('audit.f_action'), cls: 'filter-sel wide' }),
      select(clusterOpts, { value: f.cluster, onChange: upd('cluster'), ariaLabel: t('cert.f_cluster'), cls: 'filter-sel' }),
      h('label', { class: 'date-f' }, h('span', { class: 'muted' }, t('audit.since')), input({ type: 'date', value: f.since, onChange: upd('since') })),
      h('label', { class: 'date-f' }, h('span', { class: 'muted' }, t('audit.until')), input({ type: 'date', value: f.until, onChange: upd('until') })));
    bar.querySelectorAll('input[type=search], .filter-in').forEach((i) => i.setAttribute('aria-label', i.placeholder));
  }

  let seq = 0;
  async function load() {
    replaceQuery(f);
    views.refresh();
    const my = ++seq;
    out.replaceChildren(tableSkeleton(8, 6));
    try {
      const rows = await api.get('/api/audit', { limit: 500, actor: f.actor, action: f.action, cluster: f.cluster, since: f.since ? new Date(f.since + 'T00:00:00').toISOString() : '', until: f.until ? new Date(f.until + 'T23:59:59').toISOString() : '', q: f.q });
      if (my !== seq) return;
      const before = knownActions.size;
      rows.forEach((r) => knownActions.add(r.action));
      if (f.action) knownActions.add(f.action);
      if (knownActions.size !== before) { const act = document.activeElement; drawBar(); if (act && act.placeholder) { const n = [...bar.querySelectorAll('input')].find((i) => i.placeholder === act.placeholder); if (n) { n.focus(); n.setSelectionRange(n.value.length, n.value.length); } } }
      draw(rows);
    } catch (e) { if (my === seq) out.replaceChildren(h('div', { class: 'panel' }, emptyState(t('error.load_failed'), e.message, btn(t('common.retry'), { onClick: load })))); }
  }

  function draw(rows) {
    if (!rows.length) { out.replaceChildren(panel(null, emptyState(t('audit.none'), t('audit.none_text')))); return; }
    const cols = [
      { key: 'x', label: '', cls: 'col-tog', render: (r) => btn('', { small: true, variant: 'ghost', icon: 'chevron-right', title: t('common.details'), aria: t('common.details'), onClick: (e, b) => toggle(b, r) }) },
      { key: 'at', label: t('common.time'), render: (r) => h('span', { title: fmtDateTime(r.at) }, fmtDateTime(r.at)) },
      { key: 'actor', label: t('audit.f_actor'), render: (r) => r.actor },
      { key: 'action', label: t('audit.action'), cls: 'col-main', render: (r) => h('span', { title: r.action }, actionLabel(r.action)) },
      { key: 'cluster', label: t('cert.col_cluster'), render: (r) => (r.cluster && r.cluster !== '-' ? ((state.clusters.find((c) => c.id === r.cluster) || {}).name || r.cluster) : '') },
      { key: 'certificate', label: t('common.certificate'), render: (r) => { if (!r.certificate || r.certificate === '-') return ''; const c = parseCid(r.certificate); const txt = c.namespace ? `${c.namespace}/${c.name}` : r.certificate; return r.cluster && r.cluster !== '-' && c.namespace ? h('a', { href: certHref(`${r.cluster}/${r.certificate}`) }, truncate(txt, 36)) : truncate(txt, 36); } },
      { key: 'seq', label: '#', align: 'right', render: (r) => r.seq },
    ];
    out.replaceChildren(h('div', { class: 'panel' }, table({ columns: cols, rows, rowKey: (r) => r.seq, ariaLabel: t('nav.audit'), maxHeight: null }), h('div', { class: 'pager' }, h('span', { class: 'muted num' }, tn('common.rows_count', rows.length)), rows.length >= 500 ? h('span', { class: 'muted' }, t('audit.limit_note')) : null)));
  }

  function toggle(b, r) {
    const tr = b.closest('tr');
    const next = tr.nextElementSibling;
    if (next && next.classList.contains('detail-row')) { next.remove(); b.firstChild.replaceWith(icon('chevron-right')); return; }
    const extra = Object.fromEntries(Object.entries(r).filter(([k]) => !BASE_KEYS.includes(k)));
    const td = h('td', { colspan: tr.children.length }, h('div', { class: 'detail-box' }, h('div', { class: 'muted' }, `${actionLabel(r.action)} · ${r.action} · #${r.seq}`), noteText(r, 1000) ? h('p', { class: 'audit-text' }, noteText(r, 1000)) : null, h('pre', { class: 'json' }, Object.keys(extra).length ? JSON.stringify(extra, null, 2) : t('audit.no_details'))));
    tr.after(h('tr', { class: 'detail-row' }, td));
    b.firstChild.replaceWith(icon('chevron-down'));
  }

  drawBar();
  load();
  views.autoApply(route);
}
