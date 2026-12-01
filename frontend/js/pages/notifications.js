import { h, icon, panel, pageHeader, btn, busy, asyncView, table, tabs, badge, emptyState, alertBox, field, input, textarea, select, toggle, checkbox, chipInput, chipToggle, segmented, formModal, modal, confirmDialog, toast, toastError, setTitle, tableSkeleton, truncate, skeleton } from '../ui.js';
import { t, tn, label } from '../i18n.js';
import { api } from '../api.js';
import { state } from '../store.js';
import { href, enc } from '../router.js';
import { timeEl, fmtDateTime, ownerText } from '../format.js';
import { secretField, tzSelect, resultBox } from './_forms.js';

const TABS = ['channels', 'rules', 'history', 'settings'];
const EVENTS = ['expiry', 'rotation_succeeded', 'rotation_failed', 'rotation_rolled_back', 'approval_requested', 'approval_decided', 'discovery_failed'];
const TYPES = ['slack', 'teams', 'webhook', 'email'];

export default function mount(root, route) {
  const tab = TABS.includes(route.segments[1]) ? route.segments[1] : 'channels';
  setTitle(t('nav.notifications'));
  const body = h('div');
  root.append(pageHeader(t('nav.notifications')), h('div', { class: 'stack' }, tabs(TABS.map((x) => ({ id: x, label: t('notif.tab_' + x), href: href('/notifications/' + x) })), tab, { ariaLabel: t('nav.notifications') }), body));
  const fn = { channels, rules, history, settings }[tab];
  return fn(body);
}

// ---------- channels ----------
function channelSummary(c) {
  if (c.type === 'email') return `${c.host || ''}${c.port ? ':' + c.port : ''} → ${c.to || ''}`;
  return c.has_url ? t('common.stored') : '-';
}

function channelModal(existing, done) {
  const c = { type: 'slack', enabled: true, port: 587, security: 'starttls', ...(existing || {}) };
  const v = { name: c.name || '', type: c.type, url: '', host: c.host || '', port: c.port || 587, security: c.security || 'starttls', username: c.username || '', password: '', from: c.from || '', to: c.to || '', enabled: c.enabled !== false };
  const fieldsBox = h('div', { class: 'form' });
  const resBox = h('div');
  const typeSel = select(TYPES.map((x) => ({ value: x, label: label('channel', x) })), { value: v.type, disabled: !!existing, onChange: (x) => { v.type = x; draw(); }, ariaLabel: t('common.type') });
  function draw() {
    const kids = [];
    if (v.type === 'email') {
      kids.push(h('div', { class: 'form-grid' },
        field(t('notif.smtp_host'), input({ value: v.host, onInput: (x) => { v.host = x; } })),
        field(t('notif.smtp_port'), input({ type: 'number', value: v.port, onInput: (x) => { v.port = Number(x) || 587; } })),
        field(t('notif.smtp_security'), select([{ value: 'none', label: t('notif.sec_none') }, { value: 'starttls', label: 'STARTTLS' }, { value: 'ssl', label: 'SSL/TLS' }], { value: v.security, onChange: (x) => { v.security = x; }, ariaLabel: t('notif.smtp_security') })),
        field(t('notif.smtp_user'), input({ value: v.username, onInput: (x) => { v.username = x; } }), { optional: true }),
        secretField(t('notif.smtp_password'), c.has_password, (x) => { v.password = x; }),
        field(t('notif.mail_from'), input({ value: v.from, type: 'email', onInput: (x) => { v.from = x; } })),
        field(t('notif.mail_to'), input({ value: v.to, onInput: (x) => { v.to = x; } }), { hint: t('notif.mail_to_hint') })));
    } else {
      kids.push(secretField(v.type === 'webhook' ? t('notif.webhook_url') : t('notif.hook_url'), c.has_url, (x) => { v.url = x; }, { placeholder: 'https://' }));
    }
    fieldsBox.replaceChildren(...kids);
  }
  draw();
  const body = h('div', { class: 'form' }, h('div', { class: 'form-grid' }, field(t('common.name'), input({ value: v.name, onInput: (x) => { v.name = x; } })), field(t('common.type'), typeSel)), fieldsBox, toggle(t('common.enabled'), { checked: v.enabled, onChange: (x) => { v.enabled = x; } }), resBox);
  const payload = () => {
    const p = { name: v.name, type: v.type, enabled: v.enabled };
    if (v.type === 'email') Object.assign(p, { host: v.host, port: v.port, security: v.security, username: v.username, from: v.from, to: v.to, password: v.password });
    else p.url = v.url;
    return p;
  };
  const testBtn = btn(t('common.test'), { icon: 'send', onClick: (e, b) => busy(b, async () => {
    try { const r = await api.post('/api/notifications/channels/test', { ...payload(), ...(existing ? { id: existing.id } : {}), lang: state.lang || 'en' }); resBox.replaceChildren(resultBox(r, t('notif.test_sent'))); } catch (x) { resBox.replaceChildren(resultBox({ ok: false, error: x.message })); }
  }) });
  formModal({ title: existing ? t('notif.edit_channel') : t('notif.add_channel'), size: 'md', body, extraActions: [testBtn], submitLabel: t('common.save'),
    submit: async () => { if (existing) await api.put('/api/notifications/channels/' + enc(existing.id), payload()); else await api.post('/api/notifications/channels', payload()); toast(t('common.saved'), 'ok'); }, onDone: done });
}

function channels(body) {
  const view = asyncView(body, () => api.get('/api/notifications/channels'), (list) => {
    const add = btn(t('notif.add_channel'), { variant: 'primary', icon: 'plus', onClick: () => channelModal(null, () => view.reload(true)) });
    if (!list.length) return panel(null, emptyState(t('notif.no_channels'), t('notif.no_channels_text'), add));
    return h('div', { class: 'stack' }, h('div', { class: 'row between' }, h('p', { class: 'muted' }, t('notif.channels_text')), add), h('div', { class: 'panel' }, table({ ariaLabel: t('notif.tab_channels'), rows: list, rowKey: (c) => c.id, columns: [
      { key: 'name', label: t('common.name'), cls: 'col-main', render: (c) => h('strong', null, c.name) },
      { key: 'type', label: t('common.type'), render: (c) => label('channel', c.type) },
      { key: 'target', label: t('notif.target'), render: (c) => truncate(channelSummary(c), 40) },
      { key: 'enabled', label: t('common.status'), render: (c) => badge(c.enabled ? t('common.enabled') : t('common.disabled'), c.enabled ? 'ok' : 'mute') },
      { key: 'x', label: '', align: 'right', render: (c) => h('span', { class: 'row nowrap' },
        btn(t('common.test'), { small: true, icon: 'send', onClick: (e, b) => busy(b, async () => { try { const r = await api.post('/api/notifications/channels/test', { id: c.id, type: c.type, name: c.name, lang: state.lang || 'en' }); r.ok ? toast(t('notif.test_sent'), 'ok') : toastError({ message: r.error || t('common.test_failed') }); } catch (x) { toastError(x); } }) }),
        btn('', { small: true, variant: 'ghost', icon: 'edit', title: t('common.edit'), onClick: () => channelModal(c, () => view.reload(true)) }),
        btn('', { small: true, variant: 'ghost', icon: 'trash', title: t('common.delete'), onClick: async () => { if (!(await confirmDialog({ title: t('notif.delete_channel'), message: t('notif.delete_channel_text', { name: c.name }), confirmLabel: t('common.delete'), danger: true }))) return; try { await api.del('/api/notifications/channels/' + enc(c.id)); toast(t('common.deleted'), 'ok'); view.reload(true); } catch (x) { toastError(x); } } })) },
    ] })));
  }, { skeleton: () => tableSkeleton(4, 5) });
  return () => view.destroy();
}

// ---------- rules ----------
function ruleModal(existing, chans, done) {
  const r = { name: '', enabled: true, events: [], channels: [], scope: {}, quiet_hours: null, lang: '', ...(existing || {}) };
  const v = { ...r, scope: { clusters: [], kinds: [], owners: [], ...(r.scope || {}) }, quiet: r.quiet_hours ? { ...r.quiet_hours } : null };
  const quietBody = h('div', { class: 'form-grid cols-3' });
  const drawQuiet = () => { quietBody.hidden = !v.quiet; if (!v.quiet) return; quietBody.replaceChildren(field(t('notif.q_from'), input({ type: 'time', value: v.quiet.from || '22:00', onInput: (x) => { v.quiet.from = x; } })), field(t('notif.q_to'), input({ type: 'time', value: v.quiet.to || '07:00', onInput: (x) => { v.quiet.to = x; } })), field(t('win.timezone'), tzSelect(v.quiet.timezone || 'UTC', (x) => { v.quiet.timezone = x; }, t('win.timezone')))); if (!v.quiet.from) v.quiet.from = '22:00'; if (!v.quiet.to) v.quiet.to = '07:00'; if (!v.quiet.timezone) v.quiet.timezone = 'UTC'; };
  drawQuiet();
  const evBox = h('div', { class: 'check-list' }, EVENTS.map((e) => checkbox(label('event', e), { checked: v.events.includes(e), hint: t('event_desc.' + e), onChange: (on) => { v.events = on ? [...v.events, e] : v.events.filter((x) => x !== e); } })));
  const chBox = chans.length ? h('div', { class: 'check-list' }, chans.map((c) => checkbox(`${c.name} (${label('channel', c.type)})`, { checked: v.channels.includes(c.id), onChange: (on) => { v.channels = on ? [...v.channels, c.id] : v.channels.filter((x) => x !== c.id); } }))) : h('p', { class: 'muted' }, t('notif.no_channels'));
  const body = h('div', { class: 'form' },
    h('div', { class: 'form-grid' }, field(t('common.name'), input({ value: v.name, onInput: (x) => { v.name = x; } })), field(t('notif.rule_lang'), select([{ value: '', label: t('notif.lang_default') }, { value: 'tr', label: 'Türkçe' }, { value: 'en', label: 'English' }], { value: v.lang || '', onChange: (x) => { v.lang = x; }, ariaLabel: t('notif.rule_lang') }))),
    h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('notif.events')), evBox),
    h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('notif.channels_pick')), chBox),
    h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('notif.scope')), h('span', { class: 'field-hint' }, t('notif.scope_hint')),
      h('div', { class: 'form' },
        state.clusters.length ? chipToggle(state.clusters.map((c) => ({ value: c.id, label: c.name })), v.scope.clusters, (x) => { v.scope.clusters = x; }, t('pol.clusters')) : null,
        chipToggle(['Route', 'Secret', 'TrustBundle'].map((k) => ({ value: k, label: label('kind', k) })), v.scope.kinds, (x) => { v.scope.kinds = x; }, t('pol.kinds')),
        chipInput(v.scope.owners, { placeholder: t('notif.owners_ph'), ariaLabel: t('cert.col_owner'), onChange: (x) => { v.scope.owners = x; } }))),
    h('div', { class: 'field' }, toggle(t('notif.quiet'), { checked: !!v.quiet, hint: t('notif.quiet_hint'), onChange: (on) => { v.quiet = on ? { from: '22:00', to: '07:00', timezone: 'UTC' } : null; drawQuiet(); } }), quietBody),
    toggle(t('common.enabled'), { checked: v.enabled, onChange: (x) => { v.enabled = x; } }));
  const m = formModal({ title: existing ? t('notif.edit_rule') : t('notif.add_rule'), size: 'lg', body, submitLabel: t('common.save'),
    validate: () => { if (!v.events.length) { m.showError(t('notif.need_event')); return false; } return true; },
    submit: async () => {
      const scope = {}; ['clusters', 'kinds', 'owners'].forEach((k) => { if (v.scope[k].length) scope[k] = v.scope[k]; });
      const payload = { name: v.name || t('notif.rule_default'), enabled: v.enabled, events: v.events, channels: v.channels, scope, quiet_hours: v.quiet, lang: v.lang };
      if (existing) await api.put('/api/notifications/rules/' + enc(existing.id), payload); else await api.post('/api/notifications/rules', payload);
      toast(t('common.saved'), 'ok');
    }, onDone: done });
}

function rules(body) {
  const view = asyncView(body, async () => { const [r, c] = await Promise.all([api.get('/api/notifications/rules'), api.get('/api/notifications/channels')]); return { r, c }; }, ({ r, c }) => {
    const add = btn(t('notif.add_rule'), { variant: 'primary', icon: 'plus', onClick: () => ruleModal(null, c, () => view.reload(true)) });
    if (!r.length) return panel(null, emptyState(t('notif.no_rules'), t('notif.no_rules_text'), add));
    const cname = (id) => (c.find((x) => x.id === id) || {}).name || id;
    const scopeText = (s) => [s.clusters && s.clusters.length ? s.clusters.map((id) => (state.clusters.find((x) => x.id === id) || {}).name || id).join(', ') : null, s.kinds && s.kinds.length ? s.kinds.map((k) => label('kind', k)).join(', ') : null, s.owners && s.owners.length ? s.owners.join(', ') : null].filter(Boolean).join(' · ') || t('notif.scope_all');
    return h('div', { class: 'stack' }, h('div', { class: 'row between' }, h('p', { class: 'muted' }, t('notif.rules_text')), add), h('div', { class: 'panel' }, table({ ariaLabel: t('notif.tab_rules'), rows: r, rowKey: (x) => x.id, columns: [
      { key: 'name', label: t('common.name'), cls: 'col-main', render: (x) => h('strong', null, x.name) },
      { key: 'events', label: t('notif.events'), cls: 'wrap', render: (x) => h('span', { class: 'tagrow' }, x.events.map((e) => h('span', { class: 'tag' }, label('event', e)))) },
      { key: 'scope', label: t('notif.scope'), cls: 'wrap', render: (x) => scopeText(x.scope || {}) },
      { key: 'channels', label: t('notif.channels_pick'), cls: 'wrap', render: (x) => (x.channels.length ? x.channels.map(cname).join(', ') : h('span', { class: 'muted' }, '-')) },
      { key: 'quiet', label: t('notif.quiet'), render: (x) => (x.quiet_hours ? `${x.quiet_hours.from}-${x.quiet_hours.to} ${x.quiet_hours.timezone || ''}` : '-') },
      { key: 'enabled', label: t('common.status'), render: (x) => badge(x.enabled ? t('common.enabled') : t('common.disabled'), x.enabled ? 'ok' : 'mute') },
      { key: 'x', label: '', align: 'right', render: (x) => h('span', { class: 'row nowrap' }, btn('', { small: true, variant: 'ghost', icon: 'edit', title: t('common.edit'), onClick: () => ruleModal(x, c, () => view.reload(true)) }),
        btn('', { small: true, variant: 'ghost', icon: 'trash', title: t('common.delete'), onClick: async () => { if (!(await confirmDialog({ title: t('notif.delete_rule'), message: t('notif.delete_rule_text', { name: x.name }), confirmLabel: t('common.delete'), danger: true }))) return; try { await api.del('/api/notifications/rules/' + enc(x.id)); toast(t('common.deleted'), 'ok'); view.reload(true); } catch (e) { toastError(e); } } })) },
    ] })));
  }, { skeleton: () => tableSkeleton(4, 5) });
  return () => view.destroy();
}

// ---------- history ----------
function history(body) {
  let filter = '';
  const view = asyncView(body, () => api.get('/api/notifications/history', { limit: 500 }), (list) => {
    const out = h('div');
    const draw = () => {
      const rows = list.filter((x) => !filter || x.result === filter);
      out.replaceChildren(rows.length ? h('div', { class: 'panel' }, table({ ariaLabel: t('notif.tab_history'), rows, rowKey: (x) => x.id, columns: [
        { key: 'at', label: t('common.time'), render: (x) => timeEl(x.at) },
        { key: 'event', label: t('notif.event'), render: (x) => label('event', x.event) },
        { key: 'channel', label: t('notif.channel'), render: (x) => `${x.channel} (${label('channel', x.channel_type)})` },
        { key: 'subject', label: t('notif.message'), cls: 'wrap', render: (x) => truncate(x.subject, 60) },
        { key: 'result', label: t('common.result'), render: (x) => badge(label('result', x.result), x.result === 'sent' ? 'ok' : x.result === 'failed' ? 'bad' : 'mute') },
        { key: 'detail', label: t('common.details'), render: (x) => truncate(x.detail || '', 40) },
      ] })) : panel(null, emptyState(t('notif.no_history'), t('notif.no_history_text'))));
    };
    const seg = segmented([{ value: '', label: t('common.all') }, { value: 'sent', label: label('result', 'sent') }, { value: 'failed', label: label('result', 'failed') }, { value: 'suppressed', label: label('result', 'suppressed') }], '', (v) => { filter = v; draw(); }, t('common.result'));
    draw();
    return h('div', { class: 'stack' }, h('div', { class: 'row between' }, seg, btn(t('common.refresh'), { icon: 'renew', onClick: () => view.reload(true) })), out);
  }, { skeleton: () => tableSkeleton(8, 6) });
  return () => view.destroy();
}

// ---------- settings ----------
const TPL_CHANNELS = ['default', 'slack', 'teams', 'webhook', 'email'];

function previewModal(r, channelType) {
  const rows = [field(t('notif.tpl_subject'), h('p', { class: 'mono' }, r.subject)), field(t('notif.tpl_body'), h('pre', { class: 'preview-box', tabindex: '0' }, r.body))];
  if (r.html) rows.push(field(t('notif.tpl_preview_html'), h('pre', { class: 'preview-box', tabindex: '0' }, r.html)));
  const m = modal({ title: t('notif.tpl_preview_title'), subtitle: t('notif.tpl_preview_note'), size: 'md', body: h('div', { class: 'form' }, ...rows), actions: [] });
  m.setActions([btn(t('common.close'), { variant: 'primary', onClick: () => m.close() })]);
}

function settings(body) {
  const view = asyncView(body, async () => {
    const [s, c, d] = await Promise.all([api.get('/api/notifications/settings'), api.get('/api/notifications/channels'), api.get('/api/notifications/templates/defaults')]);
    return { s, c, d };
  }, ({ s, c, d }) => {
    const v = {
      lang: s.lang || 'tr', thresholds: [...(s.thresholds || [])], templates: JSON.parse(JSON.stringify(s.templates || {})), notifyOwners: !!s.notify_owners, ownerLang: s.owner_lang || '', ownerChannel: s.owner_email_channel || '',
      routes: Object.entries(s.owner_routes || {}).map(([owner, channel]) => ({ owner, channel })),
      teams: Object.entries(s.team_routes || {}).map(([team, x]) => ({ team, channel: x.channel || '', emails: (x.emails || []).join(', ') })),
    };
    let tplLang = v.lang; let tplCh = 'default';
    const tplBox = h('div', { class: 'form' });
    const slot = (ev) => (((v.templates[tplCh] || {})[tplLang] || {})[ev]) || {};
    const setSlot = (ev, key, val) => {
      const e = ((v.templates[tplCh] = v.templates[tplCh] || {})[tplLang] = (v.templates[tplCh][tplLang] || {}))[ev] = { ...slot(ev) };
      if (val.trim()) e[key] = val; else delete e[key];
      if (!e.subject && !e.body) delete v.templates[tplCh][tplLang][ev];
    };
    const drawTpl = () => {
      tplBox.replaceChildren(
        h('div', { class: 'row wrap' },
          segmented(TPL_CHANNELS.map((x) => ({ value: x, label: x === 'default' ? t('notif.tpl_all_channels') : label('channel', x) })), tplCh, (x) => { tplCh = x; drawTpl(); }, t('notif.tpl_channel')),
          segmented([{ value: 'tr', label: 'Türkçe' }, { value: 'en', label: 'English' }], tplLang, (x) => { tplLang = x; drawTpl(); }, t('notif.tpl_lang'))),
        ...EVENTS.map((e) => {
          const cur = slot(e); const def = d.defaults[tplLang][e];
          const sub = input({ value: cur.subject || '', placeholder: def.subject, maxlength: d.limits.subject, onInput: (x) => setSlot(e, 'subject', x) });
          sub.setAttribute('aria-label', `${label('event', e)}: ${t('notif.tpl_subject')}`);
          const ta = textarea({ rows: 3, mono: true, value: cur.body || '', placeholder: def.body, onInput: (x) => setSlot(e, 'body', x) });
          ta.setAttribute('aria-label', `${label('event', e)}: ${t('notif.tpl_body')}`);
          ta.maxLength = d.limits.body;
          const prev = btn(t('notif.tpl_preview'), { small: true, icon: 'search', onClick: (_e, b) => busy(b, async () => {
            try { const r = await api.post('/api/notifications/templates/preview', { channel_type: tplCh, lang: tplLang, event: e, subject: sub.value, body: ta.value }); previewModal(r, tplCh); } catch (x) { toastError(x); }
          }) });
          const reset = btn(t('notif.tpl_reset'), { small: true, variant: 'ghost', onClick: () => { const l = ((v.templates[tplCh] || {})[tplLang] || {}); delete l[e]; drawTpl(); } });
          return h('fieldset', { class: 'tpl-event' }, h('legend', null, label('event', e), cur.subject || cur.body ? h('span', { class: 'tag' }, t('notif.tpl_custom')) : null),
            field(t('notif.tpl_subject'), sub), field(t('notif.tpl_body'), ta), h('div', { class: 'row' }, prev, reset));
        }));
    };
    drawTpl();
    const routeBox = h('div', { class: 'stack' });
    const chanOpts = [{ value: '', label: t('notif.pick_channel') }, ...c.map((x) => ({ value: x.id, label: x.name }))];
    const drawRoutes = () => {
      routeBox.replaceChildren(...v.routes.map((r, i) => h('div', { class: 'route-row' },
        field(t('notif.route_owner'), input({ value: r.owner, placeholder: 'team-payments', onInput: (x) => { r.owner = x; } })),
        field(t('notif.route_channel'), select(chanOpts, { value: r.channel, onChange: (x) => { r.channel = x; }, ariaLabel: t('notif.route_channel') })),
        btn('', { icon: 'trash', variant: 'ghost', title: t('common.remove'), onClick: () => { v.routes.splice(i, 1); drawRoutes(); } }))),
      btn(t('notif.route_add'), { icon: 'plus', small: true, onClick: () => { v.routes.push({ owner: '', channel: '' }); drawRoutes(); } }));
    };
    drawRoutes();
    const teamBox = h('div', { class: 'stack' });
    const drawTeams = () => {
      teamBox.replaceChildren(...v.teams.map((r, i) => h('div', { class: 'route-row team-row' },
        field(t('notif.team_name'), input({ value: r.team, placeholder: 'payments', onInput: (x) => { r.team = x; } })),
        field(t('notif.team_channel'), select(chanOpts, { value: r.channel, onChange: (x) => { r.channel = x; }, ariaLabel: t('notif.team_channel') })),
        field(t('notif.team_emails'), input({ value: r.emails, placeholder: 'team@example.com', onInput: (x) => { r.emails = x; } })),
        btn('', { icon: 'trash', variant: 'ghost', title: t('common.remove'), onClick: () => { v.teams.splice(i, 1); drawTeams(); } }))),
      btn(t('notif.team_add'), { icon: 'plus', small: true, onClick: () => { v.teams.push({ team: '', channel: '', emails: '' }); drawTeams(); } }));
    };
    drawTeams();
    const emailChans = c.filter((x) => x.type === 'email');
    const saveBtn = btn(t('common.save'), { variant: 'primary', icon: 'check', onClick: (e, b) => busy(b, async () => {
      try {
        await api.put('/api/notifications/settings', {
          lang: v.lang, thresholds: v.thresholds, templates: v.templates, notify_owners: v.notifyOwners, owner_lang: v.ownerLang, owner_email_channel: v.ownerChannel,
          owner_routes: Object.fromEntries(v.routes.filter((r) => r.owner && r.channel).map((r) => [r.owner, r.channel])),
          team_routes: Object.fromEntries(v.teams.filter((r) => r.team.trim() && (r.channel || r.emails.trim())).map((r) => [r.team.trim(), { channel: r.channel, emails: r.emails.split(/[,;\s]+/).filter(Boolean) }])),
        });
        toast(t('common.saved'), 'ok');
      } catch (x) { toastError(x); }
    }) });
    return h('div', { class: 'stack narrow' },
      panel(t('notif.sec_general'), h('div', { class: 'form' },
        field(t('notif.default_lang'), select([{ value: 'tr', label: 'Türkçe' }, { value: 'en', label: 'English' }], { value: v.lang, onChange: (x) => { v.lang = x; }, ariaLabel: t('notif.default_lang') }), { hint: t('notif.default_lang_hint') }),
        field(t('notif.thresholds'), chipInput(v.thresholds, { type: 'number', suffix: t('fmt.unit_d'), placeholder: '30', ariaLabel: t('notif.thresholds'), validate: (x) => Number.isInteger(x) && x > 0 && x <= 365, onChange: (x) => { v.thresholds = x; } }), { hint: t('notif.thresholds_hint') }))),
      panel(t('notif.sec_owners'), h('div', { class: 'form' }, h('p', { class: 'muted' }, t('notif.owners_text')),
        toggle(t('notif.owners_on'), { checked: v.notifyOwners, hint: t('notif.owners_on_hint'), onChange: (x) => { v.notifyOwners = x; } }),
        field(t('notif.owner_lang'), select([{ value: '', label: t('notif.owner_lang_same') }, { value: 'tr', label: 'Türkçe' }, { value: 'en', label: 'English' }], { value: v.ownerLang, onChange: (x) => { v.ownerLang = x; }, ariaLabel: t('notif.owner_lang') })),
        field(t('notif.owner_channel'), select([{ value: '', label: t('notif.owner_channel_auto') }, ...emailChans.map((x) => ({ value: x.id, label: x.name }))], { value: v.ownerChannel, onChange: (x) => { v.ownerChannel = x; }, ariaLabel: t('notif.owner_channel') })),
        h('p', { class: 'muted' }, t('notif.teams_text')), teamBox)),
      panel(t('notif.sec_routes'), h('div', { class: 'form' }, h('p', { class: 'muted' }, t('notif.routes_text')), routeBox)),
      panel(t('notif.sec_templates'), h('div', { class: 'form' }, h('p', { class: 'muted' }, t('notif.tpl_text')), h('p', { class: 'muted' }, t('notif.tpl_vars_hint'), ' ', t('notif.tpl_limits', d.limits)),
        h('div', { class: 'var-help' }, d.placeholders.map((x) => h('code', { class: 'var' }, `{${x}}`))), tplBox)),
      h('div', { class: 'row' }, saveBtn));
  }, { skeleton: () => h('div', { class: 'stack narrow' }, panel(null, skeleton(4)), panel(null, skeleton(4))) });
  return () => view.destroy();
}
