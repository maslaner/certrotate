import { h, icon, panel, pageHeader, btn, asyncView, table, modeBadge, badge, emptyState, alertBox, confirmDialog, toast, toastError, setTitle, truncate, tableSkeleton, sortRows } from '../ui.js';
import { t, tn, label } from '../i18n.js';
import { api } from '../api.js';
import { state, can } from '../store.js';
import { href, enc } from '../router.js';
import { timeEl, requestHref, fmtNum } from '../format.js';
import { windowSummary } from '../cron.js';
import { phaseBadge } from '../ui.js';
import { openSimulation } from './_simulate.js';
import { exportMenu, openImport } from './_policy-io.js';

export default function mount(root) {
  setTitle(t('nav.policies'));
  const admin = can('admin');
  const body = h('div');
  const sel = new Set();
  const acts = [btn(t('sim.all_button'), { icon: 'play', onClick: () => openSimulation({}) }), exportMenu(() => sel)];
  if (admin) acts.push(btn(t('pio.import'), { icon: 'upload', onClick: () => openImport(() => view.reload(true)) }), btn(t('pol.new'), { variant: 'primary', icon: 'plus', href: href('/policies/new') }));
  root.append(pageHeader(t('nav.policies'), { sub: t('pol.sub'), actions: acts }), body);
  const issuers = () => ((state.clusterMeta || {}).issuers || []);
  const view = asyncView(body, () => api.get('/api/policies'), (list) => {
    sel.clear();
    if (!list.length) return panel(null, emptyState(t('pol.none'), t('pol.none_text'), admin ? btn(t('pol.new'), { variant: 'primary', href: href('/policies/new') }) : null));
    const rows = sortRows(list, 'priority', 'desc');
    const cols = [
      { key: 'name', label: t('common.name'), cls: 'col-main', render: (p) => h('div', null, h('a', { class: 'cell-main', href: href('/policies/' + enc(p.id)) }, p.name, p.enabled ? null : [' ', badge(t('common.disabled'), 'mute', { dot: false })]), p.description ? h('span', { class: 'cell-sub' }, truncate(p.description, 46)) : null) },
      { key: 'mode', label: t('common.mode'), render: (p) => modeBadge(p.mode) },
      { key: 'priority', label: t('pol.priority'), align: 'right', render: (p) => p.priority },
      { key: 'issuer', label: t('common.issuer'), render: (p) => { const i = issuers().find((x) => x.id === p.issuer_id); return i ? i.name : (p.issuer_id || h('span', { class: 'muted' }, '-')); } },
      { key: 'renew', label: t('pol.renew_before'), align: 'right', render: (p) => `${p.renew_before_days} ${t('fmt.unit_d')}` },
      { key: 'window', label: t('pol.window'), render: (p) => h('span', null, p.window.enabled ? h('span', { class: `status-dot ${p.window_open ? 'tone-ok' : ''}`, title: p.window_open ? t('pol.open_now') : t('pol.closed_now') }) : null, windowSummary(p.window), p.window.enabled && p.window_open ? h('span', { class: 'cell-sub' }, t('pol.open_now')) : null) },
      { key: 'covered', label: t('pol.covered'), align: 'right', render: (p) => fmtNum(p.covered) },
      { key: 'last', label: t('pol.last_request'), render: (p) => (p.last_request ? h('a', { href: requestHref(p.last_request.id) }, phaseBadge(p.last_request.status), ' ', timeEl(p.last_request.at)) : h('span', { class: 'muted' }, '-')) },
    ];
    if (admin) cols.push({ key: 'x', label: '', align: 'right', render: (p) => h('span', { class: 'row nowrap' }, btn('', { icon: 'edit', small: true, variant: 'ghost', title: t('common.edit'), href: href('/policies/' + enc(p.id)) }),
      btn('', { icon: 'trash', small: true, variant: 'ghost', title: t('common.delete'), onClick: async () => {
        if (!(await confirmDialog({ title: t('pol.delete_title'), message: t('pol.delete_text', { name: p.name }), confirmLabel: t('common.delete'), danger: true }))) return;
        try { await api.del('/api/policies/' + enc(p.id)); toast(t('common.deleted'), 'ok'); view.reload(true); } catch (e) { toastError(e); }
      } })) });
    return h('div', { class: 'stack' }, h('div', { class: 'panel' }, table({ columns: cols, rows, rowKey: (p) => p.id, rowHref: (p) => href('/policies/' + enc(p.id)), selection: { set: sel, onChange: () => {} }, ariaLabel: t('nav.policies') })), h('p', { class: 'muted' }, icon('info', { size: 14 }), ' ', t('pol.priority_note')));
  }, { skeleton: () => tableSkeleton(5, 7) });
  return () => view.destroy();
}
