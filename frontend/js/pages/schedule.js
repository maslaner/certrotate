import { h, icon, panel, pageHeader, btn, busy, asyncView, skeleton, table, phaseBadge, modeBadge, emptyState, alertBox, badge, setTitle, kindTag, truncate, toast, toastError, segmented, tableSkeleton } from '../ui.js';
import { t, tn, label, locale } from '../i18n.js';
import { api } from '../api.js';
import { state, can } from '../store.js';
import { href } from '../router.js';
import { fmtDateTime, fmtDate, fmtNum, timeEl, certHref, requestHref, fmtWeekday, duration, toDate } from '../format.js';
import { renewalTabs } from './renewals.js';
import { scopeFilter, scopeValue, scopeQuery, inScope, scopeCounts } from '../ui.js';
import { parse, replaceQuery } from '../router.js';

const dayKey = (v) => {
  const d = toDate(v);
  const p = {};
  new Intl.DateTimeFormat('en-CA', { year: 'numeric', month: '2-digit', day: '2-digit', ...(state.timezone ? { timeZone: state.timezone } : {}) }).formatToParts(d).forEach((x) => { p[x.type] = x.value; });
  return `${p.year}-${p.month}-${p.day}`;
};

export default function mount(root) {
  setTitle(t('nav.schedule'));
  const content = h('div');
  let scope = scopeValue(parse().query);
  replaceQuery({ sys: scopeQuery(scope) });
  const scopeBar = h('div', { class: 'scope-bar' });
  root.append(pageHeader(t('nav.renewals'), { actions: can('operate') ? [btn(t('ren.wizard'), { variant: 'primary', icon: 'plus', href: href('/renewals/new') })] : [] }), h('div', { class: 'stack' }, renewalTabs('schedule'), scopeBar, content));
  let selected = null;
  let data = null;
  const out = h('div', { class: 'detail-grid sched-grid' });
  content.append(out);

  const view = asyncView(content, async () => {
    const [items, sched] = await Promise.all([api.get('/api/schedule', { days: 90 }), api.get('/api/scheduler')]);
    return { items, sched };
  }, (d) => { data = d; return draw(); }, { skeleton: () => tableSkeleton(8, 5) });

  function filtered() {
    const cl = state.clusters.find((c) => c.id === state.cluster);
    if (scopeBar.firstChild) scopeBar.firstChild.update(scope, scopeCounts(data.items));
    else scopeBar.append(scopeFilter({ value: scope, counts: scopeCounts(data.items), onChange: (v) => { scope = v; replaceQuery({ sys: scopeQuery(v) }); view.reload(true); } }));
    return data.items.filter((i) => (!cl || i.cluster_name === cl.name) && inScope(i, scope));
  }

  function heat(items) {
    const counts = {};
    items.forEach((i) => { if (!i.overdue) counts[dayKey(i.planned_at)] = (counts[dayKey(i.planned_at)] || 0) + 1; });
    const today = new Date();
    const start = new Date(today); start.setHours(0, 0, 0, 0);
    const dow = (start.getDay() + 6) % 7; // monday first
    start.setDate(start.getDate() - dow);
    const weeks = 14; const max = Math.max(1, ...Object.values(counts));
    const grid = h('div', { class: 'heat', role: 'grid', 'aria-label': t('sch.heat') });
    const names = h('div', { class: 'heat-names', 'aria-hidden': 'true' });
    for (let r = 0; r < 7; r++) { const d = new Date(start); d.setDate(d.getDate() + r); names.appendChild(h('span', null, r % 2 === 0 ? fmtWeekday(d) : '')); }
    for (let w = 0; w < weeks; w++) {
      const col = h('div', { class: 'heat-col', role: 'row' });
      const first = new Date(start); first.setDate(first.getDate() + w * 7);
      col.appendChild(h('span', { class: 'heat-month', 'aria-hidden': 'true' }, first.getDate() <= 7 ? new Intl.DateTimeFormat(locale(), { month: 'short' }).format(first) : ''));
      for (let r = 0; r < 7; r++) {
        const d = new Date(start); d.setDate(d.getDate() + w * 7 + r);
        const k = dayKey(d); const n = counts[k] || 0;
        const past = d < new Date(new Date().setHours(0, 0, 0, 0));
        const lvl = n === 0 ? 0 : Math.min(4, Math.ceil((n / max) * 4));
        col.appendChild(h('button', { type: 'button', class: `heat-cell lvl-${lvl}${past ? ' is-past' : ''}${selected === k ? ' is-sel' : ''}${n >= 5 ? ' is-busy' : ''}`, role: 'gridcell', 'aria-label': `${fmtDate(d)}: ${tn('sch.n_renewals', n)}`, title: `${fmtDate(d)}: ${tn('sch.n_renewals', n)}`, disabled: n === 0,
          onclick: () => { selected = selected === k ? null : k; rerender(); } }));
      }
      grid.appendChild(col);
    }
    const busyDays = Object.entries(counts).filter(([, n]) => n >= 5);
    return panel(t('sch.heat'), [h('div', { class: 'heat-wrap' }, names, grid),
      h('div', { class: 'heat-legend' }, h('span', { class: 'muted' }, t('sch.less')), [0, 1, 2, 3, 4].map((l) => h('span', { class: `heat-cell lvl-${l}`, 'aria-hidden': 'true' })), h('span', { class: 'muted' }, t('sch.more'))),
      busyDays.length ? h('div', { class: 'pad-top' }, alertBox('warn', t('sch.busy', { days: busyDays.map(([k, n]) => `${fmtDate(k + 'T12:00:00Z')} (${n})`).join(', ') }))) : null]);
  }

  function agenda(items) {
    const overdue = items.filter((i) => i.overdue);
    let upcoming = items.filter((i) => !i.overdue);
    if (selected) upcoming = upcoming.filter((i) => dayKey(i.planned_at) === selected);
    const cols = [
      { key: 'name', label: t('cert.col_name'), cls: 'col-main', render: (r) => h('a', { class: 'cell-main', href: certHref(r.uid) }, truncate(`${r.namespace}/${r.name}`, 34)) },
      { key: 'cluster', label: t('cert.col_cluster'), render: (r) => r.cluster_name },
      { key: 'policy', label: t('common.policy'), render: (r) => (r.policy ? [r.policy, ' ', r.mode ? modeBadge(r.mode) : null] : h('span', { class: 'muted' }, t('sch.no_policy'))) },
      { key: 'planned', label: t('sch.planned'), render: (r) => h('span', { title: fmtDateTime(r.planned_at) }, fmtDate(r.planned_at)) },
      { key: 'window', label: t('sch.next_window'), render: (r) => (r.next_window ? [timeEl(r.next_window)] : h('span', { class: 'muted' }, t('sch.no_window'))) },
      { key: 'req', label: t('cert.col_request'), render: (r) => (r.request ? h('a', { href: requestHref(r.request.id) }, phaseBadge(r.request.status)) : '') },
    ];
    const tbl = (rows, cls) => h('div', { class: `panel ${cls || ''}` }, table({ columns: cols, rows, rowKey: (r) => r.uid, rowHref: (r) => certHref(r.uid), ariaLabel: t('sch.agenda') }));
    return h('div', { class: 'stack' },
      overdue.length && !selected ? h('section', null, h('h2', { class: 'section-title tone-bad' }, `${t('sch.overdue')} (${overdue.length})`), h('p', { class: 'muted pad-bottom' }, t('sch.overdue_text')), tbl(overdue, 'panel-bad')) : null,
      h('section', null, h('h2', { class: 'section-title' }, selected ? `${fmtDate(selected + 'T12:00:00Z')}` : t('sch.upcoming'), selected ? btn(t('sch.show_all'), { small: true, variant: 'ghost', onClick: () => { selected = null; rerender(); } }) : null),
        upcoming.length ? tbl(upcoming) : h('div', { class: 'panel' }, emptyState(t('sch.none'), t('sch.none_text')))));
  }

  function jobs(sched) {
    const eng = sched.engine || {};
    const rows = sched.jobs.map((j) => h('li', { class: 'job' },
      h('div', { class: 'job-head' }, h('strong', null, label('job', j.name)), j.running ? badge(t('sch.running'), 'info') : (j.last_error ? badge(t('sch.failed'), 'bad') : j.last_run ? badge(t('sch.ok'), 'ok') : badge(t('sch.idle'), 'mute'))),
      h('div', { class: 'job-meta muted' }, t('sch.every', { d: duration(j.interval_seconds * 1000) }), ' · ', t('sch.last_run'), ' ', j.last_run ? timeEl(j.last_run) : t('common.never'), ' · ', t('sch.next_run'), ' ', j.next_run ? timeEl(j.next_run) : '-'),
      j.last_error ? h('div', { class: 'tone-bad job-err' }, j.last_error) : null,
      can('admin') ? btn(t('sch.run_now'), { small: true, icon: 'play', onClick: (e, b) => busy(b, async () => { try { await api.post('/api/scheduler/' + encodeURIComponent(j.name) + '/run'); toast(t('sch.started'), 'ok'); setTimeout(() => view.reload(true), 1200); } catch (x) { toastError(x); } }) }) : null));
    return panel(t('sch.scheduler'), [h('ul', { class: 'jobs' }, rows), h('div', { class: 'job-meta muted pad-top' }, t('sch.engine_tick'), ' ', eng.last_tick ? timeEl(eng.last_tick) : t('common.never'), ' · ', tn('sch.inflight', eng.inflight || 0)), eng.last_error ? h('div', { class: 'tone-bad job-err' }, eng.last_error) : null], { flush: false });
  }

  function nextWindow(items) {
    const now = Date.now();
    const next = items.map((i) => i.next_window).filter((w) => w && new Date(w).getTime() > now).sort()[0];
    return panel(t('sch.next_window_title'), next ? h('div', null, h('div', { class: 'big-time' }, fmtDateTime(next)), h('div', { class: 'muted' }, timeEl(next))) : h('p', { class: 'muted' }, t('sch.no_window_text')));
  }

  function draw() {
    const items = filtered();
    out.replaceChildren(h('div', { class: 'stack' }, heat(items), agenda(items)), h('div', { class: 'stack' }, nextWindow(items), jobs(data.sched)));
    return out;
  }
  function rerender() { draw(); }
  return () => view.destroy();
}
