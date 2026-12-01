import { h, icon, panel, pageHeader, btn, busy, asyncView, tableSkeleton, table, tabs, phaseBadge, modeBadge, kindTag, truncate, emptyState, alertBox, input, segmented, field, select, toggle, formModal, toast, toastError, setTitle, debounce, sortRows, dl, badge, paginate, pager } from '../ui.js';
import { t, tn, label } from '../i18n.js';
import { api } from '../api.js';
import { state, can } from '../store.js';
import { href, navigate, replaceQuery, enc } from '../router.js';
import { timeEl, daysText, daysTone, certHref, requestHref, ownerText, fmtDateTime } from '../format.js';
import { viewsControl } from '../views.js';
import { renewForm, createRequest, ALGOS } from './_renew.js';
import { scopeFilter, scopeValue, scopeQuery, inScope, scopeCounts, systemBadge } from '../ui.js';
import { cancelRequests, postponeRequests, approveRequests, CANCELLABLE, POSTPONABLE, APPROVABLE } from './_actions.js';

export const QUEUES = [
  ['needs', []], ['ca', ['Requested', 'PendingCA']], ['approval', ['AwaitingApproval']], ['waiting', ['Issued', 'Waiting']], ['running', ['Applying', 'Verifying']],
  ['done', ['Active', 'DryRunComplete', 'Cancelled']], ['problems', ['Failed', 'RolledBack']],
];

export function renewalTabs(active) {
  return tabs([{ id: 'queue', label: t('ren.tab_queue'), href: href('/renewals') }, { id: 'schedule', label: t('nav.schedule'), href: href('/schedule') }], active, { ariaLabel: t('nav.renewals') });
}

export default function mount(root, route) {
  if (route.segments[1] === 'new') return wizard(root, route);
  return queue(root, route);
}

const issuerName = (id) => { const i = ((state.clusterMeta || {}).issuers || []).find((x) => x.id === id); return i ? i.name : id || ''; };

function queue(root, route) {
  setTitle(t('nav.renewals'));
  let tab = QUEUES.some(([k]) => k === route.query.tab) ? route.query.tab : 'needs';
  const sel = new Set();
  let data = null;
  let scope = scopeValue(route.query);
  const scopeBar = h('div', { class: 'scope-bar', hidden: true });
  const body = h('div');
  const bulk = h('div', { class: 'bulkbar', hidden: true });
  const content = h('div');
  const views = viewsControl({ page: 'renewals', path: '/renewals', get: () => ({ tab }),
    apply: (flt) => { tab = flt && QUEUES.some(([k]) => k === flt.tab) ? flt.tab : 'needs'; sel.clear(); if (data) draw(); } });
  const head = pageHeader(t('nav.renewals'), { actions: [views, ...(can('operate') ? [btn(t('ren.wizard'), { variant: 'primary', icon: 'plus', href: href('/renewals/new') })] : [])] });
  root.append(head, h('div', { class: 'stack' }, renewalTabs('queue'), body));
  views.autoApply(route);
  body.append(h('div', { class: 'stack' }, h('div', { class: 'tabs-seg' }), scopeBar, bulk, content));

  const meta = state.clusterMeta || {};
  const rb = meta.renew_before_days || 30;

  function needsAll() { return data.certs.filter((c) => c.rotatable && !c.readonly && !c.ignored && !c.request && c.days_left !== null && c.days_left <= rb); }
  function needs() { return needsAll().filter((c) => inScope(c, scope)); }
  function listFor(k) { const st = QUEUES.find(([x]) => x === k)[1]; return data.reqs.filter((r) => st.includes(r.status)); }
  const countOf = (k) => (k === 'needs' ? needs().length : listFor(k).length);

  function draw() {
    replaceQuery({ tab, sys: scopeQuery(scope) });
    views.refresh();
    scopeBar.hidden = tab !== 'needs';
    scopeBar.replaceChildren(scopeFilter({ value: scope, counts: scopeCounts(needsAll()), onChange: (v) => { scope = v; sel.clear(); draw(); } }));
    const segWrap = body.querySelector('.tabs-seg');
    segWrap.replaceChildren(tabs(QUEUES.map(([k]) => ({ id: k, label: t('ren.q_' + k), count: countOf(k), alert: k === 'problems' && countOf(k) > 0, onClick: () => { tab = k; sel.clear(); draw(); } })), tab, { ariaLabel: t('ren.queue') }));
    const isNeeds = tab === 'needs';
    const rows = isNeeds ? needs() : listFor(tab);
    const selection = can('operate') || can('approve') ? { set: sel, onChange: () => { drawBulk(rows); content.querySelectorAll('tbody tr').forEach((tr) => tr.classList.toggle('row-selected', sel.has(tr.dataset.key))); } } : null;
    drawBulk(rows);
    if (!rows.length) { content.replaceChildren(panel(null, emptyState(t('ren.empty_' + tab), t('ren.empty_' + tab + '_text'), tab === 'needs' ? null : (can('operate') ? btn(t('ren.wizard'), { href: href('/renewals/new') }) : null)))); return; }
    let cols;
    if (isNeeds) {
      cols = [
        { key: 'name', label: t('cert.col_name'), cls: 'col-main', sort: true, render: (r) => h('span', null, h('a', { class: 'cell-main', href: certHref(r.uid) }, truncate(`${r.namespace}/${r.name}`, 38)), systemBadge(r)) },
        { key: 'kind', label: t('cert.col_kind'), render: (r) => kindTag(r.kind) },
        { key: 'cluster', label: t('cert.col_cluster'), render: (r) => r.cluster_name },
        { key: 'owner', label: t('cert.col_owner'), render: (r) => ownerText(r.owner) },
        { key: 'phase', label: t('cert.col_phase'), render: (r) => phaseBadge(r.phase) },
        { key: 'days', label: t('cert.col_days'), align: 'right', render: (r) => h('span', { class: `days-val tone-${daysTone(r.days_left)}` }, daysText(r.days_left)) },
      ];
    } else {
      cols = [
        { key: 'name', label: t('cert.col_name'), cls: 'col-main', render: (r) => h('a', { class: 'cell-main', href: requestHref(r.id) }, truncate(`${r.namespace}/${r.cert_name}`, 38)) },
        { key: 'cluster', label: t('cert.col_cluster'), render: (r) => r.cluster_name },
        { key: 'policy', label: t('common.policy'), render: (r) => r.policy_name || h('span', { class: 'muted' }, '-') },
        { key: 'issuer', label: t('common.issuer'), render: (r) => issuerName(r.issuer_id) },
        { key: 'mode', label: t('common.mode'), render: (r) => modeBadge(r.mode) },
        { key: 'planned', label: t('ren.planned'), render: (r) => (r.scheduled_for ? timeEl(r.scheduled_for) : r.not_before ? timeEl(r.not_before) : h('span', { class: 'muted' }, '-')) },
        { key: 'status', label: t('cert.col_phase'), render: (r) => phaseBadge(r.status) },
        { key: 'age', label: t('ren.age'), render: (r) => timeEl(r.created_at) },
      ];
    }
    const tw = table({ columns: cols, rows: isNeeds ? sortRows(rows, 'days_left', 'asc') : rows, rowKey: (r) => (isNeeds ? r.uid : r.id), rowHref: (r) => (isNeeds ? certHref(r.uid) : requestHref(r.id)), selection, ariaLabel: t('ren.q_' + tab) });
    content.replaceChildren(h('div', { class: 'panel' }, tw));
  }

  function drawBulk(rows) {
    const chosen = rows.filter((r) => sel.has(tab === 'needs' ? r.uid : r.id));
    bulk.hidden = chosen.length === 0;
    if (!chosen.length) return;
    const acts = [h('span', { class: 'bulk-count' }, tn('req.selected_count', chosen.length))];
    if (tab === 'needs') {
      if (can('operate')) acts.push(btn(t('ren.bulk_start'), { variant: 'primary', small: true, icon: 'renew', onClick: () => bulkStart(chosen) }));
    } else {
      if (can('approve')) acts.push(btn(t('bulk.approve'), { variant: 'primary', small: true, icon: 'check', disabled: !chosen.some((r) => APPROVABLE.includes(r.status)), onClick: () => approveRequests(chosen, reload) }));
      if (can('operate')) {
        acts.push(btn(t('req.postpone'), { small: true, icon: 'clock', disabled: !chosen.some((r) => POSTPONABLE.includes(r.status)), onClick: () => postponeRequests(chosen, reload) }));
        acts.push(btn(t('req.cancel'), { small: true, icon: 'ban', disabled: !chosen.some((r) => CANCELLABLE.includes(r.status)), onClick: () => cancelRequests(chosen, reload) }));
      }
    }
    acts.push(btn(t('ren.clear_selection'), { small: true, variant: 'ghost', onClick: () => { sel.clear(); draw(); } }));
    bulk.replaceChildren(...acts);
  }

  function bulkStart(certs) {
    const form = renewForm(null, meta.issuers || []);
    formModal({ title: t('ren.bulk_start'), subtitle: tn('req.selected_count', certs.length), body: form.el, submitLabel: t('renew.start'),
      submit: async () => {
        const v = form.values(); let ok = 0; const errs = [];
        for (const c of certs) { try { await createRequest(c, v); ok += 1; } catch (e) { errs.push(`${c.name}: ${e.message}`); } }
        if (ok) toast(tn('ren.bulk_created', ok), 'ok');
        if (errs.length) toastError({ message: errs.slice(0, 3).join('\n') });
        sel.clear(); reload();
      } });
  }

  const load = async () => {
    const [reqs, certs] = await Promise.all([api.get('/api/requests', { cluster: state.cluster, limit: 1000 }), api.get('/api/certificates', { cluster: state.cluster })]);
    return { reqs, certs };
  };
  const view = asyncView(content, load, (d) => { data = d; setTimeout(draw, 0); return h('div'); }, { skeleton: () => tableSkeleton(8, 6) });
  function reload() { view.reload(true); }
  return () => view.destroy();
}

// ---------- wizard ----------
function wizard(root, route) {
  setTitle(t('ren.wizard'));
  if (!can('operate')) { root.append(emptyState(t('error.forbidden'), t('ren.need_operator'))); return; }
  const meta = state.clusterMeta || { issuers: [] };
  let step = 1;
  const st = { cert: null, issuer: (meta.issuers.find((i) => i.id === 'manual') || meta.issuers[0] || {}).id, algo: meta.key_algorithm || 'RSA-3072', mode: 'Manual' };
  let certs = [];
  let q = '';
  let scope = scopeValue(route.query);
  const syncScopeUrl = () => replaceQuery({ ...route.query, sys: scopeQuery(scope) });
  const stepsEl = h('ol', { class: 'steps' });
  const body = h('div', { class: 'panel' });
  root.append(pageHeader(t('ren.wizard'), { crumbs: [{ label: t('nav.renewals'), href: href('/renewals') }, { label: t('ren.wizard') }] }), h('div', { class: 'wizard' }, stepsEl, body));

  const drawSteps = () => stepsEl.replaceChildren(...['ren.step_cert', 'ren.step_settings', 'ren.step_review'].map((k, i) => h('li', { class: i + 1 === step ? 'is-current' : i + 1 < step ? 'is-done' : '', 'aria-current': i + 1 === step ? 'step' : null }, h('span', { class: 'step-n num' }, i + 1), t(k))));

  function stepCert() {
    syncScopeUrl();
    const filter = input({ type: 'search', value: q, placeholder: t('cert.search_ph'), onInput: debounce((v) => { q = v; list(); }, 150) });
    filter.setAttribute('aria-label', t('common.search'));
    const out = h('div', { class: 'pick-list', role: 'radiogroup', 'aria-label': t('ren.step_cert') });
    function list() {
      const ql = q.trim().toLowerCase();
      const rows = certs.filter((c) => inScope(c, scope)).filter((c) => !ql || `${c.namespace}/${c.name} ${(c.hosts || []).join(' ')} ${c.cluster_name} ${c.owner}`.toLowerCase().includes(ql)).slice(0, 60);
      out.replaceChildren(...(rows.length ? rows.map((c) => {
        const open = !!c.request;
        const id = `pick-${c.uid}`;
        return h('label', { class: `pick${st.cert && st.cert.uid === c.uid ? ' is-on' : ''}${open ? ' is-disabled' : ''}` },
          h('input', { type: 'radio', name: 'pick', value: c.uid, checked: !!st.cert && st.cert.uid === c.uid, disabled: open, onchange: () => { st.cert = c; list(); nextBtn.disabled = false; } }),
          h('span', { class: 'pick-main' }, h('strong', null, `${c.namespace}/${c.name}`), h('span', { class: 'muted' }, ` ${c.cluster_name} · ${kindLbl(c)}`), systemBadge(c)),
          h('span', { class: `pick-days tone-${daysTone(c.days_left)} num` }, c.days_left === null ? '' : daysText(c.days_left)),
          open ? badge(t('ren.has_open'), 'info') : null);
      }) : [emptyState(t('cert.no_match'))]));
    }
    list();
    return h('div', { class: 'stack' }, h('div', { class: 'row' }, scopeFilter({ value: scope, counts: scopeCounts(certs), onChange: (v) => { scope = v; syncScopeUrl(); list(); } })), field(t('common.search'), filter), out);
  }
  const kindLbl = (c) => label('kind', c.kind);

  const MODES = () => [{ value: 'Manual', label: t('mode.Manual') }, { value: 'Auto', label: t('mode.Auto') }, { value: 'DryRun', label: t('mode.DryRun') }];
  function stepSettings() {
    const issuerSel = select(meta.issuers.map((i) => ({ value: i.id, label: `${i.name} (${i.type})` })), { value: st.issuer, onChange: (v) => { st.issuer = v; }, ariaLabel: t('common.issuer') });
    const algoSel = select(ALGOS.map((a) => ({ value: a, label: a })), { value: st.algo, onChange: (v) => { st.algo = v; }, ariaLabel: t('renew.algorithm') });
    const desc = h('p', { class: 'field-hint' }, t('ren.mode_desc_' + st.mode));
    const seg = segmented(MODES(), st.mode, (v) => { st.mode = v; desc.textContent = t('ren.mode_desc_' + v); }, t('common.mode'));
    return h('div', { class: 'form' }, h('div', { class: 'form-grid' }, field(t('common.issuer'), issuerSel, { hint: t('renew.issuer_hint') }), field(t('renew.algorithm'), algoSel)), h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('common.mode')), seg, desc));
  }

  function stepReview() {
    const c = st.cert;
    const issuer = meta.issuers.find((i) => i.id === st.issuer);
    const targets = [].concat(c.used_by || [], c.hosts || []);
    return h('div', { class: 'stack' },
      c.critical ? alertBox('crit', t('renew.critical_text'), { title: t('renew.critical_title') }) : null,
      dl([
        { label: t('common.certificate'), value: `${c.namespace}/${c.name}` },
        { label: t('common.cluster'), value: c.cluster_name },
        { label: t('common.issuer'), value: issuer ? issuer.name : st.issuer },
        { label: t('renew.algorithm'), value: st.algo },
        { label: t('common.mode'), value: label('mode', st.mode) },
        { label: t('ren.plan_expiry'), value: `${fmtDateTime(c.not_after)} (${daysText(c.days_left)})` },
      ]),
      h('div', null, h('h3', null, t('ren.plan')), h('ol', { class: 'plan-list' },
        h('li', null, t('ren.plan_1', { algo: st.algo })),
        h('li', null, issuer && issuer.type === 'manual' ? t('ren.plan_2_manual') : t('ren.plan_2_ca', { issuer: issuer ? issuer.name : st.issuer })),
        st.mode === 'DryRun' ? h('li', null, t('ren.plan_dry')) : [h('li', null, c.critical ? t('ren.plan_approval') : (st.mode === 'Auto' ? t('ren.plan_auto') : t('ren.plan_manual'))), h('li', null, t('ren.plan_apply', { target: targets[0] || `${c.kind} ${c.namespace}/${c.name}` })), h('li', null, t('ren.plan_verify'))])));
  }

  const nextBtn = btn(t('common.next_step'), { variant: 'primary', icon: 'chevron-right', disabled: true, onClick: next });
  const backBtn = btn(t('common.back'), { onClick: () => { step -= 1; draw(); } });
  const confirmBtn = btn(t('ren.confirm'), { variant: 'primary', icon: 'check', onClick: (e, b) => busy(b, async () => {
    try {
      const req = await createRequest(st.cert, { issuer_id: st.issuer, key_algorithm: st.algo, mode: st.mode === 'DryRun' ? null : st.mode, dry_run: st.mode === 'DryRun' });
      toast(t('renew.created'), 'ok'); navigate('/renewals/' + enc(req.id));
    } catch (x) { toastError(x); }
  }) });

  function next() { step += 1; draw(); }
  function draw() {
    drawSteps();
    const content = step === 1 ? stepCert() : step === 2 ? stepSettings() : stepReview();
    nextBtn.disabled = step === 1 && !st.cert;
    body.replaceChildren(h('div', { class: 'panel-body' }, content), h('div', { class: 'panel-foot' }, step > 1 ? backBtn : h('span'), step < 3 ? nextBtn : confirmBtn));
  }

  const view = { destroy() {} };
  api.get('/api/certificates', { cluster: state.cluster }).then((d) => {
    certs = d.filter((c) => c.rotatable && !c.readonly && !c.ignored).sort((a, b) => (a.request ? 1 : 0) - (b.request ? 1 : 0));
    const pre = route.query.cert && certs.find((c) => c.uid === route.query.cert);
    if (pre && !pre.request) { st.cert = pre; step = 2; }
    draw();
  }).catch((e) => body.replaceChildren(h('div', { class: 'panel-body' }, alertBox('bad', e.message))));
  body.replaceChildren(h('div', { class: 'panel-body' }, t('common.loading')));
  drawSteps();
}
