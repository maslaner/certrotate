import { h, icon, panel, pageHeader, btn, busy, asyncView, skeleton, field, input, textarea, select, toggle, radioGroup, chipInput, chipToggle, alertBox, badge, confirmDialog, toast, toastError, emptyState, setTitle, debounce, kindTag, statusBadge } from '../ui.js';
import { t, tn, label } from '../i18n.js';
import { api } from '../api.js';
import { state, can } from '../store.js';
import { href, navigate, enc } from '../router.js';
import { fmtDateTime, toLocalInput, fromLocalInput, fmtNum, certHref, daysText, timeEl } from '../format.js';
import { parseSimple, buildCron, dayName, pad } from '../cron.js';
import { ALGOS } from './_renew.js';
import { openSimulation } from './_simulate.js';
import { scopeFilter, scopeValue, scopeQuery, systemBadge } from '../ui.js';
import { parse, replaceQuery } from '../router.js';

const KINDS = ['Route', 'Secret', 'TrustBundle'];
const DEFAULT = () => ({
  name: '', description: '', enabled: true, priority: 100,
  selector: { kinds: [], clusters: [], namespaces: [], exclude_namespaces: [], name_patterns: [], namespace_labels: {}, issuer_cn_pattern: '' },
  issuer_id: '', renew_before_days: 30, key_algorithm: 'RSA-3072',
  window: { enabled: false, cron: '0 2 * * 6', duration_minutes: 180, timezone: 'UTC', freeze: [] },
  approval: { required: false, min_approvals: 1, expires_hours: 72 },
  mode: 'Manual', post_apply: { restart_consumers: true, verify_retries: 3, verify_timeout: 10 }, notify_before: [30, 14, 7, 1],
});

const clone = (o) => JSON.parse(JSON.stringify(o));
const num = (v, d) => { const n = parseInt(v, 10); return Number.isFinite(n) ? n : d; };

export default function mount(root, route) {
  const id = route.segments[1];
  const isNew = id === 'new';
  const admin = can('admin');
  setTitle(t('nav.policies'));
  if (isNew && !admin) { root.append(pageHeader(t('pol.new')), emptyState(t('error.requires_admin'), t('error.requires_admin_text'))); return; }
  const body = h('div');
  root.append(body);
  const view = asyncView(body, async () => {
    const [pols, issuers] = await Promise.all([isNew ? [] : api.get('/api/policies'), api.get('/api/issuers')]);
    const found = isNew ? null : pols.find((p) => p.id === id);
    if (!isNew && !found) { const e = new Error(t('pol.not_found')); e.status = 404; throw e; }
    return { policy: found, issuers };
  }, ({ policy, issuers }) => editor(policy, issuers, admin), { skeleton: () => h('div', { class: 'stack' }, panel(null, skeleton(4)), panel(null, skeleton(6))) });
  return () => { view.destroy(); };
}

function editor(existing, issuers, admin) {
  const p = existing ? (() => { const c = clone(existing); ['covered', 'window_open', 'next_windows', 'last_request'].forEach((k) => delete c[k]); return { ...DEFAULT(), ...c }; })() : DEFAULT();
  if (!existing) p.window.timezone = (state.timezone || Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC');
  setTitle(existing ? existing.name : t('pol.new'));
  const fields = {};
  const reg = (key, f) => { fields[key] = f; return f; };
  const errTop = h('div', { hidden: true });
  const previewBox = h('div');
  let pvScope = scopeValue(parse().query);
  const pvBar = h('div', { class: 'scope-bar' });
  const drawPvBar = (counts) => pvBar.replaceChildren(scopeFilter({ value: pvScope, counts, onChange: (v) => { pvScope = v; replaceQuery({ ...parse().query, sys: scopeQuery(v) }); loadPreview(); } }));
  drawPvBar();
  const windowsBox = h('div');
  const schedulePreview = debounce(() => loadWindows(), 350);
  const impactPreview = debounce(() => loadPreview(), 450);

  // ----- general -----
  const nameIn = input({ value: p.name, onInput: (v) => { p.name = v; } });
  const descIn = textarea({ value: p.description, rows: 2, onInput: (v) => { p.description = v; } });
  const enabled = toggle(t('pol.enabled'), { checked: p.enabled, onChange: (v) => { p.enabled = v; impactPreview(); } });
  const prio = input({ type: 'number', value: p.priority, min: 0, max: 10000, onInput: (v) => { p.priority = num(v, 100); } });
  const general = panel(t('pol.sec_general'), h('div', { class: 'form' },
    h('div', { class: 'form-grid' }, reg('name', field(t('common.name'), nameIn)), reg('priority', field(t('pol.priority'), prio, { hint: t('pol.priority_hint') }))),
    field(t('pol.description'), descIn, { optional: true }), enabled));

  // ----- selector -----
  const labelsList = () => Object.entries(p.selector.namespace_labels).map(([k, v]) => `${k}=${v}`);
  const clusterOpts = state.clusters.map((c) => ({ value: c.id, label: c.name }));
  const selector = panel(t('pol.sec_selector'), h('div', { class: 'form' }, h('p', { class: 'muted' }, t('pol.selector_text')),
    h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('pol.kinds')), chipToggle(KINDS.map((k) => ({ value: k, label: label('kind', k) })), p.selector.kinds, (v) => { p.selector.kinds = v; impactPreview(); }, t('pol.kinds')), h('span', { class: 'field-hint' }, t('pol.kinds_hint'))),
    clusterOpts.length ? h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('pol.clusters')), chipToggle(clusterOpts, p.selector.clusters, (v) => { p.selector.clusters = v; impactPreview(); }, t('pol.clusters')), h('span', { class: 'field-hint' }, t('pol.clusters_hint'))) : null,
    h('div', { class: 'form-grid' },
      field(t('pol.namespaces'), chipInput(p.selector.namespaces, { placeholder: 'payments, team-*', ariaLabel: t('pol.namespaces'), onChange: (v) => { p.selector.namespaces = v; impactPreview(); } }), { hint: t('pol.glob_hint') }),
      field(t('pol.exclude_ns'), chipInput(p.selector.exclude_namespaces, { placeholder: 'openshift-*', ariaLabel: t('pol.exclude_ns'), onChange: (v) => { p.selector.exclude_namespaces = v; impactPreview(); } })),
      field(t('pol.name_patterns'), chipInput(p.selector.name_patterns, { placeholder: '*-tls', ariaLabel: t('pol.name_patterns'), onChange: (v) => { p.selector.name_patterns = v; impactPreview(); } })),
      field(t('pol.ns_labels'), chipInput(labelsList(), { placeholder: 'env=prod', ariaLabel: t('pol.ns_labels'), validate: (v) => /^[^=\s]+=[^=\s]*$/.test(v), onChange: (v) => { p.selector.namespace_labels = Object.fromEntries(v.map((x) => x.split('='))); impactPreview(); } }), { hint: t('pol.ns_labels_hint') })),
    reg('issuer_cn_pattern', field(t('pol.issuer_cn'), input({ value: p.selector.issuer_cn_pattern, placeholder: '^CN=Corp .* CA$', onInput: (v) => { p.selector.issuer_cn_pattern = v; impactPreview(); } }), { hint: t('pol.issuer_cn_hint') }))));

  // ----- issuer, algorithm, renew-before -----
  const issuerSel = select([{ value: '', label: t('pol.no_issuer') }, ...issuers.map((i) => ({ value: i.id, label: `${i.name} (${i.type})` }))], { value: p.issuer_id, onChange: (v) => { p.issuer_id = v; }, ariaLabel: t('common.issuer') });
  const algoSel = select(ALGOS.map((a) => ({ value: a, label: a })), { value: p.key_algorithm, onChange: (v) => { p.key_algorithm = v; }, ariaLabel: t('renew.algorithm') });
  const renew = input({ type: 'number', min: 1, max: 365, value: p.renew_before_days, onInput: (v) => { p.renew_before_days = num(v, 30); impactPreview(); } });
  const issuerPanel = panel(t('pol.sec_issuer'), h('div', { class: 'form-grid cols-3' },
    reg('issuer_id', field(t('common.issuer'), issuerSel, { hint: t('pol.issuer_hint') })), reg('key_algorithm', field(t('renew.algorithm'), algoSel)), reg('renew_before_days', field(t('pol.renew_before_days'), renew, { hint: t('pol.renew_before_hint') }))));

  // ----- window builder -----
  const simple = parseSimple(p.window.cron);
  const ws = { days: simple ? simple.days : [], hour: simple ? simple.hour : 2, minute: simple ? simple.minute : 0, custom: !simple };
  const cronIn = input({ value: p.window.cron, onInput: (v) => { p.window.cron = v; const s = parseSimple(v); ws.custom = !s; if (s) { ws.days = s.days; ws.hour = s.hour; ws.minute = s.minute; drawBuilder(); } schedulePreview(); } });
  cronIn.classList.add('mono');
  const timeIn = input({ type: 'time', value: `${pad(ws.hour)}:${pad(ws.minute)}`, onInput: (v) => { const m = /^(\d\d):(\d\d)/.exec(v); if (m) { ws.hour = +m[1]; ws.minute = +m[2]; sync(); } } });
  const durH = input({ type: 'number', min: 0, value: Math.floor(p.window.duration_minutes / 60), onInput: () => durChange() });
  durH.setAttribute('aria-label', `${t('win.duration')} (${t('fmt.unit_h')})`);
  const durM = input({ type: 'number', min: 0, max: 59, value: p.window.duration_minutes % 60, onInput: () => durChange() });
  durM.setAttribute('aria-label', `${t('win.duration')} (${t('fmt.unit_min')})`);
  const durChange = () => { p.window.duration_minutes = Math.max(1, num(durH.value, 0) * 60 + num(durM.value, 0)); schedulePreview(); };
  const tzOptions = (() => { let z = []; try { z = Intl.supportedValuesOf('timeZone'); } catch (e) { z = ['UTC', 'Europe/Istanbul', 'Europe/London']; } if (!z.includes('UTC')) z.unshift('UTC'); if (!z.includes(p.window.timezone)) z.unshift(p.window.timezone); return z.map((x) => ({ value: x, label: x })); })();
  const tzSel = select(tzOptions, { value: p.window.timezone, searchable: true, onChange: (v) => { p.window.timezone = v; schedulePreview(); }, ariaLabel: t('win.timezone') });
  const daysBox = h('div');
  function sync() { p.window.cron = buildCron({ minute: ws.minute, hour: ws.hour, days: ws.days }); ws.custom = false; cronIn.value = p.window.cron; schedulePreview(); }
  function drawBuilder() {
    daysBox.replaceChildren(chipToggle([1, 2, 3, 4, 5, 6, 0].map((d) => ({ value: d, label: dayName(d), title: dayName(d, true) })), ws.days, (v) => { ws.days = v; sync(); }, t('win.weekdays')));
    timeIn.value = `${pad(ws.hour)}:${pad(ws.minute)}`;
  }
  drawBuilder();
  const freezeBox = h('div', { class: 'freeze-list' });
  function drawFreeze() {
    freezeBox.replaceChildren(...p.window.freeze.map((f, i) => {
      const a = input({ type: 'datetime-local', value: toLocalInput(f.from), onInput: (v) => { f.from = v ? fromLocalInput(v) : ''; schedulePreview(); } });
      const b = input({ type: 'datetime-local', value: toLocalInput(f.to), onInput: (v) => { f.to = v ? fromLocalInput(v) : ''; schedulePreview(); } });
      a.setAttribute('aria-label', t('win.freeze_from')); b.setAttribute('aria-label', t('win.freeze_to'));
      return h('div', { class: 'freeze-row' }, field(t('win.freeze_from'), a), field(t('win.freeze_to'), b), btn('', { icon: 'trash', variant: 'ghost', title: t('common.remove'), onClick: () => { p.window.freeze.splice(i, 1); drawFreeze(); schedulePreview(); } }));
    }));
  }
  drawFreeze();
  const winEnabled = toggle(t('win.enable'), { checked: p.window.enabled, hint: t('win.enable_hint'), onChange: (v) => { p.window.enabled = v; winBody.hidden = !v; schedulePreview(); } });
  const winBody = h('div', { class: 'form' },
    h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('win.weekdays')), daysBox, h('span', { class: 'field-hint' }, t('win.weekdays_hint'))),
    h('div', { class: 'form-grid cols-3' }, field(t('win.start_time'), timeIn),
      h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('win.duration')), h('div', { class: 'row nowrap' }, durH, h('span', null, t('fmt.unit_h')), durM, h('span', null, t('fmt.unit_min')))),
      reg('window.timezone', field(t('win.timezone'), tzSel))),
    reg('window.cron', field(t('win.cron'), cronIn, { hint: t('win.cron_hint') })),
    reg('window.duration_minutes', h('div')),
    h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('win.freeze')), h('span', { class: 'field-hint' }, t('win.freeze_hint')), freezeBox,
      btn(t('win.freeze_add'), { icon: 'plus', small: true, onClick: () => { const n = new Date(); p.window.freeze.push({ from: new Date(n.getTime() + 7 * 86400000).toISOString(), to: new Date(n.getTime() + 9 * 86400000).toISOString() }); drawFreeze(); schedulePreview(); } })));
  winBody.hidden = !p.window.enabled;
  const windowPanel = panel(t('pol.sec_window'), h('div', { class: 'form' }, winEnabled, winBody, windowsBox));

  // ----- approval, mode, post apply, notify -----
  const apprReq = toggle(t('pol.approval_required'), { checked: p.approval.required, hint: t('pol.approval_hint'), onChange: (v) => { p.approval.required = v; apprBody.hidden = !v; } });
  const apprBody = h('div', { class: 'form-grid' },
    field(t('pol.min_approvals'), input({ type: 'number', min: 1, value: p.approval.min_approvals, onInput: (v) => { p.approval.min_approvals = Math.max(1, num(v, 1)); } })),
    field(t('pol.approval_expires'), input({ type: 'number', min: 1, value: p.approval.expires_hours, onInput: (v) => { p.approval.expires_hours = Math.max(1, num(v, 72)); } }), { hint: t('pol.approval_expires_hint') }));
  apprBody.hidden = !p.approval.required;
  const approvalPanel = panel(t('pol.sec_approval'), h('div', { class: 'form' }, apprReq, apprBody, h('p', { class: 'field-hint' }, t('pol.approval_critical'))));

  const modePanel = panel(t('pol.sec_mode'), reg('mode', field('', radioGroup('mode', ['Auto', 'DryRun', 'Manual'].map((m) => ({ value: m, label: label('mode', m), hint: t('pol.mode_' + m) })), p.mode, (v) => { p.mode = v; }))));

  const postPanel = panel(t('pol.sec_post'), h('div', { class: 'form' },
    toggle(t('pol.restart_consumers'), { checked: p.post_apply.restart_consumers, hint: t('pol.restart_hint'), onChange: (v) => { p.post_apply.restart_consumers = v; } }),
    h('div', { class: 'form-grid' },
      field(t('pol.verify_retries'), input({ type: 'number', min: 0, value: p.post_apply.verify_retries, onInput: (v) => { p.post_apply.verify_retries = num(v, 3); } })),
      field(t('pol.verify_timeout'), input({ type: 'number', min: 1, value: p.post_apply.verify_timeout, onInput: (v) => { p.post_apply.verify_timeout = num(v, 10); } }), { hint: t('pol.seconds') }))));

  const notifyPanel = panel(t('pol.sec_notify'), field(t('pol.notify_before'), chipInput(p.notify_before, { type: 'number', suffix: t('fmt.unit_d'), placeholder: '30', ariaLabel: t('pol.notify_before'), validate: (v) => Number.isInteger(v) && v > 0 && v <= 365, onChange: (v) => { p.notify_before = v; } }), { hint: t('pol.notify_hint') }));

  // ----- previews -----
  async function loadPreview() {
    previewBox.replaceChildren(h('p', { class: 'muted' }, t('common.loading')));
    try {
      const r = await api.post('/api/policies/preview?scope=' + pvScope, { ...p, window: { ...p.window } });
      drawPvBar({ all: r.scope_counts.all, user: r.scope_counts.user, system: r.scope_counts.system });
      previewBox.replaceChildren(h('div', { class: 'preview-stats' }, h('div', null, h('span', { class: 'act-num num' }, fmtNum(r.count)), h('span', { class: 'act-lbl' }, t('pol.pv_covered'))), h('div', null, h('span', { class: `act-num num${r.due ? ' tone-warn' : ''}` }, fmtNum(r.due)), h('span', { class: 'act-lbl' }, t('pol.pv_due')))),
        r.items.length ? h('ul', { class: 'pv-list' }, r.items.slice(0, 40).map((i) => h('li', null, h('a', { href: certHref(i.uid) }, `${i.namespace}/${i.name}`), systemBadge(i), h('span', { class: 'muted' }, ` ${i.cluster_name}`), h('span', { class: 'pv-days num' }, i.days_left === null ? '' : daysText(i.days_left))))) : h('p', { class: 'muted' }, t('pol.pv_none')),
        r.items.length > 40 ? h('p', { class: 'muted' }, t('pol.pv_more', { n: r.items.length - 40 })) : null);
    } catch (e) { previewBox.replaceChildren(alertBox('bad', e.message)); }
  }
  async function loadWindows() {
    if (!p.window.enabled) { windowsBox.replaceChildren(h('p', { class: 'muted' }, t('win.always_text'))); return; }
    try {
      const r = await api.post('/api/policies/windows', p.window);
      windowsBox.replaceChildren(h('div', { class: 'win-preview' }, h('div', { class: 'row between' }, h('strong', null, t('win.next_windows')), r.open_now ? badge(t('pol.open_now'), 'ok') : badge(t('pol.closed_now'), 'mute')),
        h('ol', { class: 'win-list' }, r.windows.map((w) => h('li', { class: w.frozen ? 'is-frozen' : '' }, h('span', { class: 'num' }, `${fmtDateTime(w.start)} - ${fmtDateTime(w.end).replace(/^.*?,? (\d\d:\d\d)$/, '$1')}`), w.frozen ? badge(t('win.frozen'), 'warn', { dot: false }) : null)))));
    } catch (e) { windowsBox.replaceChildren(alertBox('bad', e.message)); }
  }

  // ----- save -----
  const FIELD_MAP = [['name is required', 'name'], ['mode must', 'mode'], ['key_algorithm', 'key_algorithm'], ['renew_before_days', 'renew_before_days'], ['issuer_cn_pattern', 'issuer_cn_pattern'], ['window.cron', 'window.cron'], ['window.timezone', 'window.timezone'], ['window.duration', 'window.duration_minutes'], ['issuer', 'issuer_id']];
  function showError(e) {
    Object.values(fields).forEach((f) => f.setError && f.setError(''));
    const msg = e.message || '';
    const hit = FIELD_MAP.find(([k]) => (e.detail || msg).includes(k));
    if (hit && fields[hit[1]] && fields[hit[1]].setError) { fields[hit[1]].setError(msg); fields[hit[1]].scrollIntoView({ block: 'center' }); }
    errTop.hidden = false;
    errTop.replaceChildren(alertBox('bad', msg, { title: t('pol.save_failed') }));
    errTop.scrollIntoView({ block: 'nearest' });
  }
  async function save(e, b) {
    errTop.hidden = true;
    const payload = clone(p);
    payload.window = { ...payload.window, freeze: payload.window.freeze.filter((f) => f.from && f.to) };
    await busy(b, async () => {
      try {
        if (existing) await api.put('/api/policies/' + enc(existing.id), payload); else await api.post('/api/policies', payload);
        toast(t('pol.saved'), 'ok');
        navigate('/policies');
      } catch (x) { showError(x); }
    });
  }

  const actions = [btn(t('sim.button'), { icon: 'play', onClick: () => { const body = clone(p); body.window = { ...body.window, freeze: body.window.freeze.filter((x) => x.from && x.to) }; if (existing) body.id = existing.id; openSimulation({ policy: body, title: p.name || t('pol.new') }); } })];
  if (admin) {
    if (existing) actions.push(btn(t('common.delete'), { variant: 'danger', icon: 'trash', onClick: async () => {
      if (!(await confirmDialog({ title: t('pol.delete_title'), message: t('pol.delete_text', { name: existing.name }), confirmLabel: t('common.delete'), danger: true }))) return;
      try { await api.del('/api/policies/' + enc(existing.id)); toast(t('common.deleted'), 'ok'); navigate('/policies'); } catch (x) { toastError(x); }
    } }));
    actions.push(btn(t('common.cancel'), { href: href('/policies') }));
    actions.push(btn(t('common.save'), { variant: 'primary', icon: 'check', onClick: save }));
  } else actions.push(btn(t('common.back'), { href: href('/policies') }));

  const form = h('fieldset', { class: 'editor-fields', disabled: !admin }, general, selector, issuerPanel, windowPanel, modePanel, approvalPanel, postPanel, notifyPanel);
  const aside = h('aside', { class: 'editor-aside' }, panel(t('pol.impact'), h('div', { class: 'stack' }, pvBar, previewBox), { cls: 'sticky-panel' }));
  loadPreview(); loadWindows();
  return h('div', { class: 'stack' },
    pageHeader(existing ? existing.name : t('pol.new'), { crumbs: [{ label: t('nav.policies'), href: href('/policies') }, { label: existing ? t('common.edit') : t('pol.new') }], actions, sub: admin ? null : t('pol.readonly') }),
    errTop,
    h('div', { class: 'editor-grid' }, form, aside));
}
