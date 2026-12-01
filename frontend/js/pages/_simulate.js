import { h, modal, btn, tabs, table, badge, emptyState, alertBox, segmented, kindTag, truncate, skeleton } from '../ui.js';
import { t, tn } from '../i18n.js';
import { api } from '../api.js';
import { columns } from '../charts.js';
import { fmtDateTime, fmtNum, certHref, daysText } from '../format.js';
import { href, enc } from '../router.js';

const STATE_TONE = { auto: 'info', dry_run: 'warn', manual: 'mute', in_progress: 'mute', expired: 'bad', no_window: 'crit' };

function whenCell(iso) { return iso ? h('time', { datetime: iso }, fmtDateTime(iso)) : h('span', { class: 'muted' }, '-'); }

function notes(i) {
  const out = [];
  if (i.needs_approval && i.state === 'auto') out.push(badge(t('sim.needs_approval'), 'warn', { dot: false }));
  if (i.delayed_by) out.push(badge(t('sim.delayed_' + i.delayed_by), i.delayed_by === 'freeze' ? 'crit' : 'info', { dot: false }));
  if (i.expires_before_apply) out.push(badge(t('sim.expires_first'), 'bad', { dot: false }));
  i.conflicts.forEach((c) => out.push(badge(t('sim.conflict_' + c), 'bad', { dot: false })));
  if (i.role === 'shadowed') out.push(badge(t('sim.shadowed_by', { name: i.policy.name }), 'mute', { dot: false }));
  return h('span', { class: 'sim-notes' }, out);
}

function render(res, targetName) {
  const s = res.summary;
  const tab = { v: 'all' };
  const view = h('div', { class: 'stack' });
  const chip = (label, value, tone) => h('div', { class: 'ops-stat' }, h('span', { class: `ops-num num${value && tone ? ' tone-' + tone : ''}` }, fmtNum(value)), h('span', { class: 'act-lbl' }, label));
  const stats = h('div', { class: 'ops-stats sim-stats' },
    chip(t('sim.s_auto'), s.auto), chip(t('sim.s_dry'), s.dry_run), chip(t('sim.s_manual'), s.manual), chip(t('sim.s_delayed'), s.delayed, 'warn'),
    chip(t('sim.s_approval'), s.needs_approval, 'warn'), chip(t('sim.s_multi'), s.multi, 'warn'), chip(t('sim.s_conflicts'), s.conflicts, 'bad'), chip(t('sim.s_uncovered'), s.uncovered, 'warn'));

  const tl = res.timeline.length ? h('div', { class: 'sim-timeline' }, h('h3', { class: 'ops-h' }, t('sim.timeline')),
    columns({ ariaLabel: t('sim.timeline'), height: 80, thin: true, items: res.timeline.map((d) => ({ label: d.day.slice(8), title: `${d.day}: ${t('sim.tl_requests')} ${d.requests}, ${t('sim.tl_applies')} ${d.applies}`, value: d.requests + d.applies, tone: d.applies ? 'accent' : 'warn' })) }),
    h('p', { class: 'chart-note' }, t('sim.timeline_note'))) : null;

  const filters = {
    all: () => res.items,
    multi: () => res.items.filter((i) => i.also_matches.length),
    conflicts: () => res.items.filter((i) => i.conflicts.length || i.expires_before_apply),
    approval: () => res.items.filter((i) => i.needs_approval),
  };
  const tabItems = [
    { id: 'all', label: t('sim.tab_all'), count: res.items.length },
    { id: 'multi', label: t('sim.tab_multi'), count: s.multi },
    { id: 'conflicts', label: t('sim.tab_conflicts'), count: s.conflicts + s.expire_before_apply, alert: s.conflicts + s.expire_before_apply > 0 },
    ...(res.target ? [] : [{ id: 'uncovered', label: t('sim.tab_uncovered'), count: s.uncovered }]),
  ];
  const tabsEl = tabs(tabItems.map((x) => ({ ...x, onClick: (id) => { tab.v = id; drawTable(); } })), 'all', { ariaLabel: t('sim.tabs') });
  const tableBox = h('div');

  function drawTable() {
    tabsEl.querySelectorAll('.tab').forEach((b, idx) => { const on = tabItems[idx].id === tab.v; b.classList.toggle('is-active', on); b.setAttribute('aria-selected', on ? 'true' : 'false'); });
    if (tab.v === 'uncovered') {
      tableBox.replaceChildren(res.uncovered.length ? table({
        ariaLabel: t('sim.tab_uncovered'), rowKey: (r) => r.uid, rowHref: (r) => certHref(r.uid), rows: res.uncovered.slice(0, 300), columns: [
          { key: 'name', label: t('cert.col_name'), cls: 'col-main', render: (r) => h('a', { class: 'cell-main', href: certHref(r.uid) }, truncate(`${r.namespace}/${r.name}`, 44)) },
          { key: 'kind', label: t('cert.col_kind'), render: (r) => kindTag(r.kind) },
          { key: 'cluster', label: t('cert.col_cluster'), render: (r) => r.cluster_name },
          { key: 'days', label: t('cert.col_days'), align: 'right', render: (r) => daysText(r.days_left) },
        ] }) : emptyState(t('sim.none_uncovered')));
      return;
    }
    const rows = filters[tab.v]();
    tableBox.replaceChildren(rows.length ? table({
      ariaLabel: t('sim.results'), rowKey: (r) => r.uid, rowHref: (r) => certHref(r.uid), rows: rows.slice(0, 300), columns: [
        { key: 'name', label: t('cert.col_name'), cls: 'col-main', render: (r) => h('div', null, h('a', { class: 'cell-main', href: certHref(r.uid) }, truncate(`${r.namespace}/${r.name}`, 44)), h('span', { class: 'cell-sub' }, `${r.cluster_name} · ${daysText(r.days_left)}`)) },
        { key: 'policy', label: t('sim.col_policy'), render: (r) => h('div', null, h('a', { href: href('/policies/' + enc(r.policy.id)) }, r.policy.name), r.also_matches.length ? h('span', { class: 'cell-sub' }, t('sim.also', { names: r.also_matches.map((a) => a.name).join(', ') })) : null) },
        { key: 'state', label: t('sim.col_state'), render: (r) => badge(t('sim.state_' + r.state), STATE_TONE[r.state] || 'mute', { dot: false }) },
        { key: 'req', label: t('sim.col_pickup'), render: (r) => (r.state === 'manual' ? h('span', { class: 'muted' }, t('sim.manual_due', { when: fmtDateTime(r.planned_at) })) : whenCell(r.request_at)) },
        { key: 'apply', label: t('sim.col_apply'), render: (r) => whenCell(r.apply_at) },
        { key: 'notes', label: t('sim.col_notes'), render: notes },
      ] }) : emptyState(t('sim.none')));
  }
  drawTable();
  const more = res.items.length > 300 ? h('p', { class: 'muted' }, t('pol.pv_more', { n: res.items.length - 300 })) : null;
  view.append(stats, tl, tabsEl, tableBox, more, s.beyond_horizon ? h('p', { class: 'muted' }, tn('sim.beyond', s.beyond_horizon, { days: res.days })) : null,
    s.skipped ? h('p', { class: 'muted' }, tn('sim.skipped', s.skipped)) : null,
    alertBox('info', t('sim.engine_note')));
  return view;
}

// Opens the simulation dialog. `policy` is an (unsaved) draft body; `policyId` limits to a saved policy; with neither, all policies are simulated.
export function openSimulation({ policy, policyId, title }) {
  let days = 30;
  const out = h('div', { 'aria-live': 'polite' });
  const seg = segmented([7, 30, 90].map((d) => ({ value: String(d), label: t('sim.days', { n: d }) })), String(days), (v) => { days = Number(v); run(); }, t('sim.horizon'));
  const body = h('div', { class: 'stack' }, h('div', { class: 'row between' }, h('p', { class: 'muted sim-lead' }, title ? t('sim.lead_one', { name: title }) : t('sim.lead_all')), seg), out);
  const m = modal({ title: t('sim.title'), size: 'xl', body, actions: [btn(t('common.close'), { onClick: () => m.close() })] });
  let seq = 0;
  async function run() {
    const my = ++seq;
    out.replaceChildren(h('div', { class: 'sim-loading' }, skeleton(4), h('span', { class: 'sr-only', role: 'status' }, t('common.loading'))));
    try {
      const payload = { days };
      if (policy) payload.policy = policy; else if (policyId) payload.policy_id = policyId;
      const res = await api.post('/api/policies/simulate', payload);
      if (my !== seq) return;
      out.replaceChildren(render(res, title));
    } catch (e) { if (my === seq) out.replaceChildren(alertBox('bad', e.message)); }
  }
  run();
  return m;
}
