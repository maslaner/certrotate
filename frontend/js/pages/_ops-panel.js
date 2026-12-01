import { h, panel, emptyState, segmented, table, btn } from '../ui.js';
import { t, tn } from '../i18n.js';
import { href } from '../router.js';
import { fmtNum, fmtDuration, SEVERITIES, SEV_TONE } from '../format.js';
import { columns, barRows, legend } from '../charts.js';
import { sevBadge } from './_findings.js';

// ---- certificate health card (dashboard) ----
export function healthCard(fs) {
  if (!fs) return null;
  const rows = SEVERITIES.map((sev) => h('li', null, h('a', { href: href('/health', { severity: sev }) }, sevBadge(sev)), h('span', { class: `num scope-val${fs.by_severity[sev] && SEV_TONE[sev] !== 'mute' ? ' tone-' + (SEV_TONE[sev] === 'bad' ? 'bad' : SEV_TONE[sev]) : ''}` }, fmtNum(fs.by_severity[sev] || 0))));
  const top = (fs.top || []).slice(0, 3);
  return panel(t('dashboard.health'), [
    h('ul', { class: 'scope-list' }, rows),
    h('p', { class: 'chart-note' }, tn('dashboard.health_certs', fs.certificates, {})),
    top.length ? h('ul', { class: 'health-top' }, top.map((x) => h('li', null, h('a', { href: href('/health', { code: x.code }) }, t(`finding.${x.code}.name`)), h('span', { class: 'num muted' }, fmtNum(x.count))))) : null,
  ], { flush: false, actions: btn(t('dashboard.view_all'), { small: true, variant: 'ghost', href: href('/health') }) });
}

// ---- renewal operations (dashboard) ----
const pct = (x) => (x === null || x === undefined ? '-' : `${fmtNum(x * 100, { maximumFractionDigits: 1 })}%`);

function stat(label, value, tone) {
  return h('div', { class: 'ops-stat' }, h('span', { class: `ops-num num${tone ? ' tone-' + tone : ''}` }, value), h('span', { class: 'act-lbl' }, label));
}

function rateRows(title, rowsData) {
  const rows = rowsData.filter((r) => r.completed > 0).slice(0, 6);
  if (!rows.length) return null;
  return h('div', { class: 'bd' }, h('h3', null, title), barRows({
    ariaLabel: title, max: 100,
    rows: rows.map((r) => ({ label: `${r.name} (${r.completed})`, value: Math.round((r.success_rate || 0) * 100), tone: r.success_rate >= 0.95 ? 'ok' : r.success_rate >= 0.8 ? 'warn' : 'bad' })),
  }));
}

export function opsSection(metrics) {
  if (!metrics) return null;
  let win = '30';
  const body = h('div', { class: 'stack' });
  const draw = () => {
    const w = metrics.windows[win];
    const o = w.overall;
    if (!o.completed) { body.replaceChildren(emptyState(t('ops.none'), t('ops.none_text'))); return; }
    const m = w.mttr;
    body.replaceChildren(
      h('div', { class: 'ops-stats' },
        stat(t('ops.success_rate'), pct(o.success_rate), o.success_rate >= 0.95 ? 'ok' : o.success_rate >= 0.8 ? 'warn' : 'bad'),
        stat(t('ops.rollback_rate'), pct(o.rollback_rate), o.rolled_back ? 'crit' : null),
        stat(t('ops.tti_median'), fmtDuration(o.time_to_issue.median)),
        stat(t('ops.tti_p95'), fmtDuration(o.time_to_issue.p95)),
        stat(t('ops.tta_median'), fmtDuration(o.time_to_active.median)),
        stat(t('ops.tta_p95'), fmtDuration(o.time_to_active.p95)),
        stat(t('ops.mttr'), fmtDuration(m.mean), m.unrecovered ? 'warn' : null)),
      h('p', { class: 'chart-note' }, t('ops.counts', { done: o.completed, ok: o.succeeded, failed: o.failed, rb: o.rolled_back, open: m.unrecovered })),
      h('div', { class: 'dash-grid dash-2-1' },
        h('div', null, h('h3', { class: 'ops-h' }, t('ops.per_day')),
          columns({ ariaLabel: t('ops.per_day'), height: 90, thin: true, items: w.per_day.map((d, i) => ({ label: i % 5 === 0 ? d.day.slice(8) : '', title: `${d.day}: ${d.succeeded} / ${d.failed}`, value: d.succeeded + d.failed, tone: d.failed ? 'bad' : 'ok' })) }),
          legend([{ label: t('ops.legend_ok'), tone: 'ok', value: o.succeeded }, { label: t('ops.legend_bad'), tone: 'bad', value: o.failed + o.rolled_back }])),
        h('div', { class: 'bd-grid ops-bd' }, rateRows(t('ops.by_issuer'), w.by_issuer), rateRows(t('ops.by_cluster'), w.by_cluster), rateRows(t('ops.by_policy'), w.by_policy))));
  };
  const seg = segmented([{ value: '30', label: t('ops.days', { n: 30 }) }, { value: '90', label: t('ops.days', { n: 90 }) }], win, (v) => { win = v; draw(); }, t('ops.window'));
  draw();
  return panel(t('ops.title'), body, { actions: seg });
}
