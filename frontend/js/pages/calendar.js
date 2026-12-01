// Expiry calendar: month grid (keyboard operable grid, agenda list on phones), week columns and a year overview.
// Overlays maintenance windows (from policies) and pending renewal requests; the day panel lists what expires.
import { h, icon, panel, pageHeader, btn, busy, skeleton, table, statusBadge, kindTag, truncate, input, checkbox, segmented, emptyState, setTitle, toastError, debounce } from '../ui.js';
import { t, tn, locale } from '../i18n.js';
import { api, download } from '../api.js';
import { state } from '../store.js';
import { href, replaceQuery } from '../router.js';
import { certHref, requestHref, fmtTime, ownerText, daysText } from '../format.js';
import { certTabs } from './_certtabs.js';

const MS = 86400000;
const URG = ['expired', 'critical', 'expiring', 'ok'];
const pad = (n) => String(n).padStart(2, '0');
const iso = (d) => `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())}`;
const parseIso = (s) => { const [y, m, d] = s.split('-').map(Number); return new Date(Date.UTC(y, m - 1, d)); };
const addDays = (d, n) => new Date(d.getTime() + n * MS);
const mondayOf = (d) => addDays(d, -((d.getUTCDay() + 6) % 7));
const fmt = (d, o) => new Intl.DateTimeFormat(locale(), { timeZone: 'UTC', ...o }).format(d);
const tz = () => state.timezone || (Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC');
const todayIso = () => new Intl.DateTimeFormat('en-CA', { timeZone: tz(), year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date());

const urgLabel = (u) => t('cal.u_' + u);

export default function mount(root, route) {
  setTitle(t('nav.calendar'));
  const q0 = route.query || {};
  let mode = ['month', 'week', 'year'].includes(q0.view) ? q0.view : 'month';
  let cursor = /^\d{4}-\d{2}-\d{2}$/.test(q0.date || '') ? parseIso(q0.date) : parseIso(todayIso());
  let selected = /^\d{4}-\d{2}-\d{2}$/.test(q0.day || '') ? q0.day : '';
  let showWin = q0.windows !== '0';
  let showRen = q0.renewals !== '0';
  let text = q0.q || '';
  let data = null;
  let focusDay = null;
  const body = h('div', { class: 'stack' });
  const bar = h('div', { class: 'cal-bar' });
  const detail = h('div');

  function range() {
    if (mode === 'year') { const y = cursor.getUTCFullYear(); return { from: `${y}-01-01`, to: `${y}-12-31`, group: 'month' }; }
    if (mode === 'week') { const s = mondayOf(cursor); return { from: iso(s), to: iso(addDays(s, 6)), group: 'day' }; }
    const first = new Date(Date.UTC(cursor.getUTCFullYear(), cursor.getUTCMonth(), 1));
    const s = mondayOf(first);
    return { from: iso(s), to: iso(addDays(s, 41)), group: 'day' };
  }
  const include = () => [showWin ? 'windows' : '', showRen ? 'renewals' : ''].filter(Boolean).join(',');
  const params = () => { const r = range(); return { from: r.from, to: r.to, group: r.group, tz: tz(), include: include() || undefined, cluster: state.cluster, q: text.trim() || undefined }; };

  const actions = [btn(t('cal.export_ics'), { icon: 'download', onClick: (e, b) => busy(b, () => download('/api/calendar.ics', { ...params(), group: undefined }, 'certrotate-calendar.ics').catch(toastError)) })];
  root.append(pageHeader(t('nav.calendar'), { actions, sub: t('cal.sub') }), h('div', { class: 'stack' }, certTabs('calendar'), bar, body, detail));

  function syncUrl() { replaceQuery({ view: mode === 'month' ? '' : mode, date: iso(cursor), day: selected, windows: showWin ? '' : '0', renewals: showRen ? '' : '0', q: text.trim() }); }

  const title = () => (mode === 'year' ? String(cursor.getUTCFullYear()) : mode === 'week'
    ? `${fmt(mondayOf(cursor), { day: 'numeric', month: 'short' })} - ${fmt(addDays(mondayOf(cursor), 6), { day: 'numeric', month: 'short', year: 'numeric' })}`
    : fmt(cursor, { month: 'long', year: 'numeric' }));

  function shift(dir) {
    if (mode === 'year') cursor = new Date(Date.UTC(cursor.getUTCFullYear() + dir, cursor.getUTCMonth(), 1));
    else if (mode === 'week') cursor = addDays(cursor, 7 * dir);
    else cursor = new Date(Date.UTC(cursor.getUTCFullYear(), cursor.getUTCMonth() + dir, 1));
    selected = '';
    reload();
  }

  let titleEl = null;
  let seg = null;
  function drawBar() {
    const search = input({ value: text, type: 'search', placeholder: t('cal.search_ph'), onInput: debounce((v) => { text = v; reload(); }, 300) });
    search.setAttribute('aria-label', t('common.search'));
    bar.replaceChildren(
      h('div', { class: 'cal-nav', role: 'group', 'aria-label': t('cal.nav') },
        btn('', { icon: 'chevron-left', title: t('cal.prev'), aria: t('cal.prev'), onClick: () => shift(-1) }),
        btn(t('cal.today'), { onClick: () => { cursor = parseIso(todayIso()); selected = ''; reload(); } }),
        btn('', { icon: 'chevron-right', title: t('cal.next'), aria: t('cal.next'), onClick: () => shift(1) })),
      (titleEl = h('h2', { class: 'cal-title', id: 'cal-title', 'aria-live': 'polite' }, title())),
      (seg = segmented([{ value: 'month', label: t('cal.m_month') }, { value: 'week', label: t('cal.m_week') }, { value: 'year', label: t('cal.m_year') }], mode, (v) => { mode = v; selected = ''; reload(); }, t('cal.mode'))),
      h('div', { class: 'filter-search' }, icon('search'), search),
      h('div', { class: 'cal-opts' },
        checkbox(t('cal.show_windows'), { checked: showWin, onChange: (v) => { showWin = v; reload(); } }),
        checkbox(t('cal.show_renewals'), { checked: showRen, onChange: (v) => { showRen = v; reload(); } })));
  }

  const legend = () => h('div', { class: 'cal-legend', 'aria-label': t('cal.legend') },
    URG.map((u) => h('span', null, h('span', { class: `cal-sw u-${u}`, 'aria-hidden': 'true' }), urgLabel(u))),
    showWin ? h('span', null, h('span', { class: 'cal-mark', 'aria-hidden': 'true' }, 'W'), t('cal.windows')) : null,
    showRen ? h('span', null, h('span', { class: 'cal-mark', 'aria-hidden': 'true' }, 'R'), t('cal.renewals')) : null);

  // ---- indexes over the response
  function index() {
    const byDay = {}; const wins = {}; const ren = {}; const frz = {};
    data.items.forEach((i) => { (byDay[i.date] = byDay[i.date] || []).push(i); });
    data.windows.forEach((w) => { (wins[w.date] = wins[w.date] || []).push(w); });
    data.renewals.forEach((r) => { (ren[r.date] = ren[r.date] || []).push(r); });
    data.freezes.forEach((f) => {
      for (let d = parseIso(f.from.slice(0, 10)); iso(d) <= f.to.slice(0, 10); d = addDays(d, 1)) { (frz[iso(d)] = frz[iso(d)] || []).push(f); }
    });
    return { byDay, wins, ren, frz };
  }

  function worst(list) { return URG.find((u) => list.some((i) => i.urgency === u)); }

  function cellLabel(day, ix) {
    const items = ix.byDay[day] || [];
    const parts = [fmt(parseIso(day), { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })];
    parts.push(items.length ? `${tn('cal.n_expire', items.length)}, ${urgLabel(worst(items))}` : t('cal.none_day'));
    if ((ix.wins[day] || []).length) parts.push(tn('cal.n_windows', ix.wins[day].length));
    if ((ix.ren[day] || []).length) parts.push(tn('cal.n_renewals', ix.ren[day].length));
    if ((ix.frz[day] || []).length) parts.push(t('cal.freeze'));
    return parts.join('. ');
  }

  function select(day) { selected = day; syncUrl(); drawGridSelection(); drawDetail(); }

  // ---- month grid
  let gridEl = null;
  function drawMonth(ix) {
    const first = new Date(Date.UTC(cursor.getUTCFullYear(), cursor.getUTCMonth(), 1));
    const start = mondayOf(first);
    const today = data.today;
    const monthDays = [];
    for (let i = 0; i < 42; i++) monthDays.push(iso(addDays(start, i)));
    const rows = [];
    const head = h('div', { class: 'cal-row', role: 'row' }, Array.from({ length: 7 }, (_, i) => h('div', { class: 'cal-head', role: 'columnheader', 'aria-label': fmt(addDays(start, i), { weekday: 'long' }) }, fmt(addDays(start, i), { weekday: 'short' }))));
    const tabDay = focusDay && monthDays.includes(focusDay) ? focusDay : (selected && monthDays.includes(selected) ? selected : (monthDays.includes(today) && today.slice(0, 7) === iso(first).slice(0, 7) ? today : iso(first)));
    for (let r = 0; r < 6; r++) {
      rows.push(h('div', { class: 'cal-row', role: 'row' }, monthDays.slice(r * 7, r * 7 + 7).map((day) => {
        const items = ix.byDay[day] || [];
        const inMonth = day.slice(0, 7) === iso(first).slice(0, 7);
        const u = items.length ? worst(items) : '';
        const marks = [];
        if ((ix.wins[day] || []).length) marks.push(h('span', { class: 'cal-mark', 'aria-hidden': 'true', title: t('cal.windows') }, 'W'));
        if ((ix.frz[day] || []).length) marks.push(h('span', { class: 'cal-mark is-freeze', 'aria-hidden': 'true', title: t('cal.freeze') }, 'F'));
        if ((ix.ren[day] || []).length) marks.push(h('span', { class: 'cal-mark', 'aria-hidden': 'true', title: t('cal.renewals') }, `R${ix.ren[day].length > 1 ? ix.ren[day].length : ''}`));
        return h('div', { class: `cal-cell${inMonth ? '' : ' is-out'}${day === today ? ' is-today' : ''}${day === selected ? ' is-selected' : ''}`, role: 'gridcell', tabindex: day === tabDay ? '0' : '-1', 'data-day': day, 'aria-selected': day === selected ? 'true' : 'false',
          'aria-label': cellLabel(day, ix), onclick: () => select(day), onfocus: () => { focusDay = day; } },
        h('span', { class: 'cal-day', 'aria-hidden': 'true' }, String(Number(day.slice(8)))),
        items.length ? h('span', { class: `cal-count u-${u}`, 'aria-hidden': 'true' }, items.length) : null,
        marks.length ? h('span', { class: 'cal-marks' }, marks) : null);
      })));
    }
    gridEl = h('div', { class: 'cal-grid', role: 'grid', 'aria-labelledby': 'cal-title', 'aria-multiselectable': 'false' }, head, rows);
    gridEl.addEventListener('keydown', onGridKey);
    return gridEl;
  }

  function onGridKey(e) {
    const cell = e.target.closest('[data-day]');
    if (!cell) return;
    const day = parseIso(cell.dataset.day);
    let next = null;
    if (e.key === 'ArrowRight') next = addDays(day, 1);
    else if (e.key === 'ArrowLeft') next = addDays(day, -1);
    else if (e.key === 'ArrowDown') next = addDays(day, 7);
    else if (e.key === 'ArrowUp') next = addDays(day, -7);
    else if (e.key === 'Home') next = addDays(day, -((day.getUTCDay() + 6) % 7));
    else if (e.key === 'End') next = addDays(day, 6 - ((day.getUTCDay() + 6) % 7));
    else if (e.key === 'PageDown' || e.key === 'PageUp') next = new Date(Date.UTC(day.getUTCFullYear(), day.getUTCMonth() + (e.key === 'PageDown' ? 1 : -1), day.getUTCDate()));
    else if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); select(cell.dataset.day); return; }
    if (!next) return;
    e.preventDefault();
    const nd = iso(next);
    const el = gridEl.querySelector(`[data-day="${nd}"]`);
    if (el) { gridEl.querySelectorAll('[tabindex="0"]').forEach((x) => x.setAttribute('tabindex', '-1')); el.setAttribute('tabindex', '0'); el.focus(); return; }
    // moved outside the 6 weeks shown: change the month and keep the focus on that day
    cursor = new Date(Date.UTC(next.getUTCFullYear(), next.getUTCMonth(), 1));
    focusDay = nd;
    reload(true);
  }

  function drawGridSelection() {
    if (!gridEl) return;
    gridEl.querySelectorAll('[data-day]').forEach((c) => { const on = c.dataset.day === selected; c.classList.toggle('is-selected', on); c.setAttribute('aria-selected', on ? 'true' : 'false'); });
  }

  // ---- agenda (phones) and week columns
  function itemLink(i) {
    return h('li', { class: 'cal-agenda-item' }, h('span', null, h('a', { href: certHref(i.uid) }, truncate(`${i.namespace}/${i.name}`, 32)), ' ', kindTag(i.kind)), h('span', { class: `cal-count u-${i.urgency}` }, daysText(i.days_left)));
  }
  function dayHeading(day, ix) {
    return fmt(parseIso(day), { weekday: 'short', day: 'numeric', month: 'short' }) + ((ix.wins[day] || []).length ? ` · ${t('cal.windows')}` : '');
  }
  function drawAgenda(ix) {
    const inMonth = (d) => d.slice(0, 7) === iso(cursor).slice(0, 7);
    const days = [...new Set([...Object.keys(ix.byDay), ...Object.keys(ix.ren)])].filter(inMonth).sort();
    const nWin = Object.keys(ix.wins).filter(inMonth).reduce((n, d) => n + ix.wins[d].length, 0);
    if (!days.length) return h('div', { class: 'cal-agenda panel' }, emptyState(t('cal.empty_month'), t('cal.empty_month_text')));
    return h('div', { class: 'cal-agenda panel' }, showWin && nWin ? h('p', { class: 'muted', style: { padding: '8px 12px', margin: 0 } }, tn('cal.n_windows', nWin)) : null, days.map((d) => h('section', { 'aria-label': dayHeading(d, ix) }, h('h3', null, dayHeading(d, ix)),
      h('ul', null, (ix.byDay[d] || []).map(itemLink), (ix.wins[d] || []).map((w) => h('li', { class: 'cal-agenda-item' }, h('span', null, `${t('cal.window')}: ${w.policy_name}`), h('span', { class: 'muted' }, `${fmtTime(w.start)} - ${fmtTime(w.end)}${w.frozen ? ` (${t('cal.freeze')})` : ''}`))),
        (ix.ren[d] || []).map((r) => h('li', { class: 'cal-agenda-item' }, h('a', { href: requestHref(r.id) }, `${t('cal.renewal')} ${r.id}`), h('span', { class: 'muted' }, `${r.namespace}/${r.name}`)))))));
  }
  function drawWeek(ix) {
    const s = mondayOf(cursor);
    const cols = Array.from({ length: 7 }, (_, i) => {
      const day = iso(addDays(s, i));
      const items = ix.byDay[day] || [];
      return h('section', { class: `cal-week-col${day === data.today ? ' is-today' : ''}`, 'aria-label': cellLabel(day, ix) }, h('h3', null, dayHeading(day, ix), items.length ? ` (${items.length})` : ''),
        h('ul', null, items.map(itemLink), (ix.wins[day] || []).map((w) => h('li', null, h('span', { class: 'cal-mark' }, 'W'), ` ${w.policy_name} ${fmtTime(w.start)}`)),
          (ix.ren[day] || []).map((r) => h('li', null, h('span', { class: 'cal-mark' }, 'R'), ' ', h('a', { href: requestHref(r.id) }, r.id)))));
    });
    return h('div', null, h('div', { class: 'cal-week' }, cols), h('div', { class: 'cal-agenda panel' }, cols.map((c) => { const k = c.cloneNode(true); k.removeAttribute('class'); return k; })));
  }
  function drawYear() {
    const y = cursor.getUTCFullYear();
    const by = Object.fromEntries(data.buckets.map((b) => [b.key, b]));
    return h('div', { class: 'cal-year' }, Array.from({ length: 12 }, (_, m) => {
      const key = `${y}-${pad(m + 1)}`;
      const b = by[key];
      const name = fmt(new Date(Date.UTC(y, m, 1)), { month: 'long' });
      return h('button', { type: 'button', class: 'cal-month-card', 'aria-label': `${name} ${y}: ${b ? tn('cal.n_expire', b.count) + ', ' + urgLabel(b.urgency) : t('cal.none_day')}`,
        onclick: () => { mode = 'month'; cursor = new Date(Date.UTC(y, m, 1)); selected = ''; reload(); } },
      h('span', { class: 'cal-month-name' }, name), b ? h('span', { class: `cal-count u-${b.urgency}` }, b.count) : h('span', { class: 'muted' }, '0'));
    }));
  }

  function drawDetail() {
    if (!data || mode === 'year' || !selected) { detail.replaceChildren(); return; }
    const ix = index();
    const items = ix.byDay[selected] || [];
    const wins = ix.wins[selected] || [];
    const ren = ix.ren[selected] || [];
    const blocks = [];
    blocks.push(items.length ? table({ ariaLabel: t('cal.day_expiring'), rowKey: (r) => r.uid, rowHref: (r) => certHref(r.uid), columns: [
      { key: 'name', label: t('cert.col_name'), cls: 'col-main', render: (r) => h('a', { class: 'cell-main', href: certHref(r.uid) }, truncate(`${r.namespace}/${r.name}`, 38)) },
      { key: 'kind', label: t('cert.col_kind'), render: (r) => kindTag(r.kind) },
      { key: 'cluster', label: t('cert.col_cluster'), render: (r) => r.cluster_name },
      { key: 'owner', label: t('cert.col_owner'), render: (r) => ownerText(r.owner) },
      { key: 'time', label: t('cal.col_time'), render: (r) => fmtTime(r.not_after) },
      { key: 'status', label: t('cal.col_urgency'), render: (r) => statusBadge(r.status === 'invalid' ? 'invalid' : r.urgency) },
    ], rows: items }) : emptyState(t('cal.none_day_title'), t('cal.none_day_text')));
    if (wins.length || ren.length) {
      blocks.push(h('div', { class: 'panel-body' },
        wins.length ? h('div', null, h('strong', null, t('cal.windows')), h('ul', { class: 'plain-list' }, wins.map((w) => h('li', null, `${w.policy_name}: ${fmtTime(w.start)} - ${fmtTime(w.end)}${w.frozen ? ` (${t('cal.freeze')})` : ''}`)))) : null,
        ren.length ? h('div', null, h('strong', null, t('cal.renewals')), h('ul', { class: 'plain-list' }, ren.map((r) => h('li', null, h('a', { href: requestHref(r.id) }, r.id), ` ${r.namespace}/${r.name} · ${fmtTime(r.at)}`)))) : null));
    }
    detail.replaceChildren(panel(fmt(parseIso(selected), { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' }), blocks, { flush: true, cls: 'cal-detail' }));
  }

  function render() {
    const ix = index();
    const parts = [legend()];
    if (data.unscheduled && showRen) parts.push(h('p', { class: 'muted' }, tn('cal.unscheduled', data.unscheduled)));
    if (data.truncated) parts.push(h('p', { class: 'muted' }, t('cal.truncated')));
    if (mode === 'month') parts.push(drawMonth(ix), drawAgenda(ix));
    else if (mode === 'week') parts.push(drawWeek(ix));
    else parts.push(drawYear());
    if (mode === 'month') parts.push(h('p', { class: 'muted', id: 'cal-help' }, t('cal.keys')));
    body.replaceChildren(...parts);
    drawDetail();
  }

  let seq = 0;
  function reload(refocus) {
    titleEl.textContent = title();
    seg.setValue(mode);
    syncUrl();
    const my = ++seq;
    body.replaceChildren(h('div', { class: 'panel', 'aria-busy': 'true' }, skeleton(8)));
    detail.replaceChildren();
    api.get('/api/calendar', params()).then((res) => {
      if (my !== seq) return;
      data = res; render();
      if (refocus && focusDay && gridEl) { const el = gridEl.querySelector(`[data-day="${focusDay}"]`); if (el) { gridEl.querySelectorAll('[tabindex="0"]').forEach((x) => x.setAttribute('tabindex', '-1')); el.setAttribute('tabindex', '0'); el.focus(); } }
    }).catch((e) => { if (my === seq) body.replaceChildren(h('div', { class: 'panel' }, emptyState(t('error.load_failed'), e.message, btn(t('common.retry'), { onClick: () => reload() })))); });
  }

  drawBar();
  reload();
  return () => { seq++; };
}
