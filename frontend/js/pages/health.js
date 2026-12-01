import { h, panel, pageHeader, emptyState, btn, asyncView, select, input, table, kindTag, truncate, setTitle, tableSkeleton, debounce, icon } from '../ui.js';
import { t, tn } from '../i18n.js';
import { api } from '../api.js';
import { state } from '../store.js';
import { href, parse, replaceQuery } from '../router.js';
import { certHref, daysText, daysTone, fmtNum, SEVERITIES, SEV_TONE } from '../format.js';
import { scopeFilter, scopeValue, scopeQuery, rememberScope } from '../ui.js';
import { sevBadge, findingMsg, findingFix, CODES } from './_findings.js';

const SHOW = 50;

export default function mount(root, route) {
  setTitle(t('nav.health'));
  const f = { ...route.query };
  f.sys = scopeQuery(scopeValue(route.query));
  const out = h('div', { class: 'stack' });
  root.append(pageHeader(t('nav.health'), { sub: t('health.sub') }), out);
  const holder = h('div');
  const expanded = new Set();
  let data = null;

  const syncUrl = () => replaceQuery({ severity: f.severity || '', code: f.code || '', q: f.q || '', kind: f.kind || '', sys: f.sys || '' });

  const bar = h('div', { class: 'filters' });
  const res = h('div', { class: 'stack' });
  const sevRow = h('div');
  out.append(sevRow, bar, res);

  function drawBar() {
    const q = input({ value: f.q || '', placeholder: t('health.search_ph'), type: 'search', onInput: debounce((v) => { f.q = v; reload(); }, 250) });
    q.setAttribute('aria-label', t('common.search'));
    bar.replaceChildren(
      h('div', { class: 'filter-search' }, icon('search'), q),
      scopeFilter({ value: f.sys || 'all', onChange: (v) => { f.sys = scopeQuery(v); reload(); } }),
      select([{ value: '', label: t('health.f_severity') }, ...SEVERITIES.map((v) => ({ value: v, label: t('severity.' + v) }))], { value: f.severity || '', onChange: (v) => { f.severity = v; reload(); }, ariaLabel: t('health.f_severity'), cls: 'filter-sel' }),
      select([{ value: '', label: t('health.f_code') }, ...CODES.map((c) => ({ value: c, label: t(`finding.${c}.name`) })).sort((x, y) => x.label.localeCompare(y.label))], { value: f.code || '', onChange: (v) => { f.code = v; reload(); }, ariaLabel: t('health.f_code'), cls: 'filter-sel' }),
      select([{ value: '', label: t('cert.f_kind') }, ...['Route', 'Secret', 'TrustBundle'].map((k) => ({ value: k, label: k }))], { value: f.kind || '', onChange: (v) => { f.kind = v; reload(); }, ariaLabel: t('cert.f_kind'), cls: 'filter-sel' }),
      btn(t('common.reset'), { variant: 'ghost', small: true, onClick: () => { Object.keys(f).forEach((k) => delete f[k]); rememberScope('all'); drawBar(); reload(); } }));
  }

  function draw() {
    syncUrl();
    const s = data.summary;
    sevRow.replaceChildren(h('div', { class: 'panel kpis kpis-5' }, SEVERITIES.map((sev) => h('button', { type: 'button', class: `kpi kpi-btn${s.by_severity[sev] && SEV_TONE[sev] !== 'mute' ? ' kpi-' + SEV_TONE[sev] : ''}${f.severity === sev ? ' is-active' : ''}`, 'aria-pressed': f.severity === sev ? 'true' : 'false',
      onclick: () => { f.severity = f.severity === sev ? '' : sev; drawBar(); reload(); } },
    h('span', { class: 'kpi-label' }, t('severity.' + sev)), h('span', { class: 'kpi-value num' }, fmtNum(s.by_severity[sev] || 0))))));
    const groups = SEVERITIES.map((sev) => ({ sev, rows: data.items.filter((i) => i.severity === sev) })).filter((g) => g.rows.length);
    const body = groups.length ? groups.map(({ sev, rows }) => {
      const open = expanded.has(sev);
      const shown = open ? rows : rows.slice(0, SHOW);
      const tbl = table({
        ariaLabel: t('severity.' + sev), rowKey: (r) => r.uid + r.code, rowHref: (r) => certHref(r.uid),
        columns: [
          { key: 'cert', label: t('cert.col_name'), cls: 'col-main', width: '28%', render: (r) => h('div', null, h('a', { class: 'cell-main', href: certHref(r.uid) }, truncate(`${r.namespace}/${r.name}`, 40)), h('span', { class: 'cell-sub' }, r.cluster_name)) },
          { key: 'kind', label: t('cert.col_kind'), width: '88px', render: (r) => kindTag(r.kind) },
          { key: 'finding', label: t('health.col_finding'), cls: 'wrap', render: (r) => h('div', null, findingMsg(r), h('span', { class: 'cell-sub' }, findingFix(r))) },
          { key: 'days', label: t('cert.col_days'), align: 'right', width: '168px', render: (r) => (r.days_left === null ? '' : h('span', { class: `days-val tone-${daysTone(r.days_left)}` }, daysText(r.days_left))) },
        ], rows: shown });
      return h('section', { class: 'panel health-group', 'aria-labelledby': `hg-${sev}` },
        h('div', { class: 'panel-head' }, h('h2', { id: `hg-${sev}` }, sevBadge(sev), ' ', tn('health.count', rows.length))),
        tbl,
        rows.length > SHOW ? h('div', { class: 'panel-foot' }, btn(open ? t('health.show_less') : t('health.show_more', { n: rows.length - SHOW }), { small: true, variant: 'ghost', onClick: () => { if (open) expanded.delete(sev); else expanded.add(sev); draw(); } })) : null);
    }) : [panel(null, emptyState(t('health.none'), s.scanned ? t('health.none_text') : t('cert.none_text')))];
    res.replaceChildren(h('p', { class: 'muted' }, tn('health.summary', s.certificates, { total: s.total, scanned: s.scanned })), ...body);
  }

  let view;
  function reload() { view.reload(true); }
  drawBar();
  out.append(holder);
  view = asyncView(holder, async () => {
    const r = await api.get('/api/findings', { severity: f.severity, code: f.code, q: f.q, kind: f.kind, cluster: state.cluster, scope: f.sys });
    return r;
  }, (r) => { data = r; setTimeout(draw, 0); return h('div'); }, { skeleton: () => tableSkeleton(8, 4) });
  return () => view.destroy();
}
