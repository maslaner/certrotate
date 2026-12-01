import { h, icon, panel, pageHeader, btn, busy, table, badge, emptyState, alertBox, input, select, tabs, toast, toastError, setTitle, tableSkeleton, debounce, dropdown, pager, confirmDialog, modal, dl, truncate, roleBadge } from '../ui.js';
import { t, tn } from '../i18n.js';
import { api } from '../api.js';
import { href } from '../router.js';
import { fmtDateTime, relTime } from '../format.js';

const SIZE = 50;

export default function mount(root, route) {
  const seg = route.segments[1];
  const tab = seg === 'directory' || seg === 'tokens' ? seg : 'people';
  setTitle(t('usr.title'));
  const body = h('div', { class: 'stack' });
  const tabBar = h('div');
  const syncBtn = btn(t('usr.resync'), { icon: 'renew', onClick: (e, b) => busy(b, async () => {
    try { const r = await api.post('/api/admin/users/resync'); toast(t('usr.resync_done', { n: r.checked, changed: r.updated + r.roles_changed, denied: r.denied }), 'ok'); } catch (x) { toastError(x); }
  }) });
  syncBtn.hidden = true;
  root.append(pageHeader(t('usr.title'), { sub: t('usr.sub'), actions: [syncBtn] }), h('div', { class: 'stack' }, tabBar, body));
  let dead = false;
  const drawTabs = (ldap) => {
    const items = [{ id: 'people', label: t('usr.tab_people'), href: href('/users') }];
    if (ldap) items.push({ id: 'directory', label: t('usr.tab_directory'), href: href('/users/directory') });
    items.push({ id: 'tokens', label: t('usr.tab_tokens'), href: href('/users/tokens') });
    tabBar.replaceChildren(tabs(items, tab, { ariaLabel: t('usr.title') }));
  };
  drawTabs(tab === 'directory');
  api.get('/api/auth/config').then((c) => { if (!dead) { drawTabs(c.mode === 'ldap'); syncBtn.hidden = c.mode !== 'ldap'; } }).catch(() => {});
  if (tab === 'directory') directoryTab(body);
  else if (tab === 'tokens') tokensTab(body);
  else peopleTab(body);
  return () => { dead = true; };
}

// ---- shared ---------------------------------------------------------------------------------------------------------
function pageOf(res) {
  const from = res.total ? (res.page - 1) * res.size + 1 : 0;
  return { page: res.page, pages: res.pages, total: res.total, from, to: Math.min(res.total, res.page * res.size) };
}

function sourceBadge(s) { return badge(t('prof.source.' + s), s === 'local' ? 'warn' : 'mute', { dot: false }); }
function when(ts) { return ts ? h('span', { title: fmtDateTime(ts * 1000) }, relTime(ts * 1000)) : h('span', { class: 'muted' }, t('common.never')); }

function filterBar(parts) { return h('div', { class: 'filters', role: 'search' }, parts); }
function searchBox(label, value, onInput) {
  const i = input({ type: 'search', value, placeholder: label, onInput });
  i.setAttribute('aria-label', label);
  return h('div', { class: 'filter-search' }, icon('search'), i);
}

// ---- permissions drawer -----------------------------------------------------------------------------------------------
export function permissionsDrawer(d, title) {
  const basisText = t('usr.basis.' + d.basis);
  const roleBlocks = d.role_details.map((r) => h('section', { class: `perm-role${r.granted ? ' is-granted' : ''}` },
    h('h3', null, t('role.' + r.role), ' ', r.granted ? badge(t('usr.granted'), 'ok', { dot: false }) : badge(t('usr.not_granted'), 'mute', { dot: false })),
    h('p', { class: 'muted' }, t('usr.caps'), ': ', r.caps.map((c) => t('usr.cap.' + c)).join(', ')),
    d.basis === 'mapping' ? h('div', null,
      r.via.length ? [h('div', { class: 'muted' }, t('usr.via')), h('ul', { class: 'perm-groups mono' }, r.via.map((g) => h('li', null, g)))] : h('div', { class: 'muted' }, r.patterns.length ? t('usr.no_match') : t('usr.no_mapping')),
      r.patterns.length ? h('details', null, h('summary', null, t('usr.patterns', { n: r.patterns.length })), h('ul', { class: 'perm-groups mono' }, r.patterns.map((g) => h('li', null, g)))) : null) : null));
  const m = modal({
    title, size: 'drawer', subtitle: d.username,
    body: h('div', { class: 'stack perm-drawer' },
      d.disabled ? alertBox('bad', t('usr.perm_disabled')) : null,
      d.stale ? alertBox('warn', t('usr.perm_stale', { roles: d.roles_now.length ? d.roles_now.map((r) => t('role.' + r)).join(', ') : t('usr.denied') })) : null,
      dl([{ label: t('usr.col_source'), value: t('prof.source.' + d.source) }, { label: t('usr.perm_role'), value: d.role ? t('role.' + d.role) : t('usr.denied') }, { label: t('usr.perm_caps'), value: d.caps.map((c) => t('usr.cap.' + c)).join(', ') || t('common.none') }]),
      h('p', null, basisText),
      roleBlocks,
      d.groups.length ? h('details', null, h('summary', null, t('usr.all_groups', { n: d.groups.length })), h('ul', { class: 'perm-groups mono' }, d.groups.map((g) => h('li', null, g)))) : null),
    actions: [btn(t('common.close'), { onClick: () => m.close() })],
  });
  return m;
}

// ---- people ---------------------------------------------------------------------------------------------------------
function peopleTab(root) {
  const f = { q: '', source: '', role: '', status: '', sort: 'username', dir: 'asc', page: 1 };
  const out = h('div');
  const dq = debounce((v) => { f.q = v; f.page = 1; load(); }, 300);
  const sel = (key, label, opts) => select([{ value: '', label }, ...opts], { value: f[key], ariaLabel: label, cls: 'filter-sel', onChange: (v) => { f[key] = v; f.page = 1; load(); } });
  root.append(filterBar([
    searchBox(t('usr.search_ph'), f.q, dq),
    sel('source', t('usr.col_source'), ['local', 'ldap', 'oidc'].map((s) => ({ value: s, label: t('prof.source.' + s) }))),
    sel('role', t('usr.col_role'), ['admin', 'approver', 'operator', 'viewer'].map((r) => ({ value: r, label: t('role.' + r) }))),
    sel('status', t('common.status'), ['active', 'disabled', 'online', 'never'].map((s) => ({ value: s, label: t('usr.status.' + s) }))),
  ]), out);
  let seq = 0;
  async function load() {
    const my = ++seq;
    out.replaceChildren(tableSkeleton(6, 7));
    try {
      const res = await api.get('/api/users', { q: f.q, source: f.source, role: f.role, status: f.status, sort: f.sort, dir: f.dir, page: f.page, size: SIZE });
      if (my === seq) draw(res);
    } catch (e) { if (my === seq) out.replaceChildren(panel(null, emptyState(t('error.load_failed'), e.message, btn(t('common.retry'), { onClick: load })))); }
  }
  const onSort = (key) => { if (f.sort === key) f.dir = f.dir === 'asc' ? 'desc' : 'asc'; else { f.sort = key; f.dir = key === 'last_login' || key === 'login_count' || key === 'sessions' ? 'desc' : 'asc'; } f.page = 1; load(); };

  async function act(fn, okKey) { try { await fn(); if (okKey) toast(t(okKey), 'ok'); load(); } catch (x) { toastError(x); } }
  async function toggle(u) {
    if (u.disabled) { await act(() => api.post(`/api/users/${u.uid}/enable`), 'usr.enabled_toast'); return; }
    if (!(await confirmDialog({ title: t('usr.disable_title', { name: u.username }), message: t('usr.disable_text'), confirmLabel: t('usr.disable'), danger: true }))) return;
    await act(() => api.post(`/api/users/${u.uid}/disable`), 'usr.disabled_toast');
  }
  async function revoke(u) {
    if (!(await confirmDialog({ title: t('usr.revoke_title', { name: u.username }), message: t('usr.revoke_text'), confirmLabel: t('usr.revoke_sessions'), danger: true }))) return;
    try { const r = await api.post(`/api/users/${u.uid}/sessions/revoke`); toast(t('usr.revoked_toast', { n: r.revoked }), 'ok'); load(); } catch (x) { toastError(x); }
  }
  async function resetTotp(u) {
    if (!(await confirmDialog({ title: t('usr.reset_title', { name: u.username }), message: t('usr.reset_text'), confirmLabel: t('usr.reset_totp'), danger: true }))) return;
    await act(() => api.del(`/api/users/${u.uid}/totp`), 'usr.reset_toast');
  }
  async function showPerms(u) {
    try { permissionsDrawer(await api.get(`/api/users/${u.uid}/permissions`), t('usr.perm_title', { name: u.display })); } catch (x) { toastError(x); }
  }
  const menu = (u) => {
    const trg = btn('', { icon: 'more', small: true, variant: 'ghost', title: t('usr.more_aria', { name: u.username }), aria: t('usr.more_aria', { name: u.username }) });
    return dropdown(trg, () => [
      { label: t('usr.perm_open'), icon: 'shield', onClick: () => showPerms(u) },
      { label: t('usr.revoke_sessions'), icon: 'logout', onClick: () => revoke(u) },
      ...(u.totp ? [{ label: t('usr.reset_totp'), icon: 'lock', onClick: () => resetTotp(u) }] : []),
      { divider: true },
      u.break_glass ? { heading: t('usr.break_glass_note') } : { label: u.disabled ? t('usr.enable') : t('usr.disable'), icon: 'ban', onClick: () => toggle(u) },
    ], { align: 'right' });
  };

  function draw(res) {
    if (!res.items.length) { out.replaceChildren(panel(null, emptyState(t('usr.none'), t('usr.none_text')))); return; }
    const cols = [
      { key: 'username', label: t('usr.col_user'), sort: true, cls: 'col-main', render: (u) => h('div', { class: 'user-cell' }, h('strong', null, u.display), u.display !== u.username ? h('span', { class: 'mono muted' }, ` ${u.username}`) : null, u.email ? h('div', { class: 'muted' }, truncate(u.email, 32)) : null) },
      { key: 'source', label: t('usr.col_source'), sort: true, render: (u) => h('span', null, sourceBadge(u.source), u.break_glass ? [' ', badge(t('usr.break_glass'), 'info', { dot: false, title: t('usr.break_glass_note') })] : null) },
      { key: 'role', label: t('usr.col_role'), sort: true, render: (u) => h('span', null, u.disabled ? badge(t('usr.status.disabled'), 'bad') : (u.role ? roleBadge(u.role) : h('span', { class: 'muted' }, '-'))) },
      { key: 'last_login', label: t('usr.col_last'), sort: true, render: (u) => when(u.last_login) },
      { key: 'login_count', label: t('usr.col_logins'), sort: true, align: 'right', render: (u) => u.login_count },
      { key: 'sessions', label: t('usr.col_sessions'), sort: true, align: 'right', render: (u) => u.sessions },
      { key: 'totp', label: t('usr.col_totp'), render: (u) => (u.totp === null ? h('span', { class: 'muted', title: t('usr.totp_idp') }, '-') : badge(u.totp ? t('prof.totp_on') : t('prof.totp_off'), u.totp ? 'ok' : 'mute')) },
      { key: 'tokens', label: t('usr.col_tokens'), align: 'right', render: (u) => u.tokens || '' },
      { key: 'actions', label: t('common.actions'), render: (u) => h('span', { class: 'row-actions' }, btn('', { icon: 'shield', small: true, variant: 'ghost', title: t('usr.perm_open_for', { name: u.username }), aria: t('usr.perm_open_for', { name: u.username }), onClick: () => showPerms(u) }), menu(u)) },
    ];
    out.replaceChildren(h('div', { class: 'panel' }, table({ columns: cols, rows: res.items, rowKey: (u) => u.uid, sort: { key: f.sort, dir: f.dir }, onSort, ariaLabel: t('usr.tab_people'), rowClass: (u) => (u.disabled ? 'row-warn' : '') }),
      pager(pageOf(res), (p) => { f.page = p; load(); })));
  }
  load();
}

// ---- directory ------------------------------------------------------------------------------------------------------
function directoryTab(root) {
  const f = { q: '', page: 1 };
  const out = h('div');
  const dq = debounce((v) => { f.q = v; f.page = 1; load(); }, 400);
  root.append(filterBar([searchBox(t('usr.dir_search_ph'), f.q, dq)]), out);
  let seq = 0;
  async function load() {
    const my = ++seq;
    out.replaceChildren(tableSkeleton(8, 6));
    try {
      const res = await api.get('/api/users/directory', { q: f.q, page: f.page, size: SIZE });
      if (my === seq) draw(res);
    } catch (e) { if (my === seq) out.replaceChildren(panel(null, emptyState(t('error.load_failed'), e.message, btn(t('common.retry'), { onClick: load })))); }
  }
  async function toggle(it) {
    try {
      if (it.disabled) await api.post(`/api/users/${it.uid}/enable`);
      else {
        if (!(await confirmDialog({ title: t('usr.disable_title', { name: it.username }), message: t('usr.disable_text'), confirmLabel: t('usr.disable'), danger: true }))) return;
        const stub = await api.post('/api/users', { source: 'ldap', username: it.username, display: it.display, email: it.email, dn: it.dn });
        await api.post(`/api/users/${stub.uid}/disable`);
      }
      toast(t(it.disabled ? 'usr.enabled_toast' : 'usr.disabled_toast'), 'ok');
      load();
    } catch (x) { toastError(x); }
  }
  function draw(res) {
    const notes = [];
    if (res.truncated) notes.push(alertBox('warn', t('usr.dir_truncated', { n: res.cap })));
    if (!res.mapping_configured) notes.push(alertBox('info', t('usr.dir_no_mapping')));
    if (!res.items.length) { out.replaceChildren(h('div', { class: 'stack' }, ...notes, panel(null, emptyState(t('usr.dir_none'), t('usr.dir_none_text'))))); return; }
    const cols = [
      { key: 'username', label: t('usr.col_user'), cls: 'col-main', render: (u) => h('div', { class: 'user-cell' }, h('strong', null, u.display), u.display !== u.username ? h('span', { class: 'mono muted' }, ` ${u.username}`) : null, u.email ? h('div', { class: 'muted' }, truncate(u.email, 32)) : null) },
      { key: 'groups', label: t('usr.col_groups'), align: 'right', render: (u) => u.groups_count },
      { key: 'role', label: t('usr.col_would_be'), render: (u) => (u.denied ? badge(t('usr.denied'), 'bad') : roleBadge(u.role)) },
      { key: 'logged', label: t('usr.col_logged_in'), render: (u) => (u.logged_in ? h('span', null, badge(t('common.yes'), 'ok', { dot: false }), ' ', when(u.last_login)) : badge(t('common.no'), 'mute', { dot: false })) },
      { key: 'state', label: t('common.status'), render: (u) => (u.disabled ? badge(t('usr.status.disabled'), 'bad') : badge(t('usr.status.active'), 'mute', { dot: false })) },
      { key: 'actions', label: t('common.actions'), render: (u) => h('span', { class: 'row-actions' },
        btn('', { icon: 'shield', small: true, variant: 'ghost', title: t('usr.perm_open_for', { name: u.username }), aria: t('usr.perm_open_for', { name: u.username }), onClick: () => permissionsDrawer(u.permissions, t('usr.perm_title', { name: u.display })) }),
        btn('', { icon: 'ban', small: true, variant: 'ghost', title: u.disabled ? t('usr.enable_for', { name: u.username }) : t('usr.disable_for', { name: u.username }), aria: u.disabled ? t('usr.enable_for', { name: u.username }) : t('usr.disable_for', { name: u.username }), onClick: () => toggle(u) })) },
    ];
    out.replaceChildren(h('div', { class: 'stack' }, ...notes, h('div', { class: 'panel' }, table({ columns: cols, rows: res.items, rowKey: (u) => u.dn, ariaLabel: t('usr.tab_directory'), rowClass: (u) => (u.denied ? 'row-warn' : '') }),
      pager(pageOf(res), (p) => { f.page = p; load(); }), h('p', { class: 'muted pad' }, t('usr.dir_base', { base: res.base })))));
  }
  load();
}

// ---- API token overview -------------------------------------------------------------------------------------------------
export function tokenStatus(r) { return badge(t('tok.status.' + r.status), { active: 'ok', expired: 'mute', revoked: 'bad' }[r.status] || 'mute'); }

function tokensTab(root) {
  const f = { q: '', status: '' };
  const out = h('div');
  const dq = debounce((v) => { f.q = v; load(); }, 300);
  root.append(filterBar([searchBox(t('tok.search_ph'), f.q, dq), select([{ value: '', label: t('common.status') }, ...['active', 'expired', 'revoked'].map((s) => ({ value: s, label: t('tok.status.' + s) }))], { value: f.status, ariaLabel: t('common.status'), cls: 'filter-sel', onChange: (v) => { f.status = v; load(); } })]), out);
  let seq = 0;
  async function load() {
    const my = ++seq;
    out.replaceChildren(tableSkeleton(6, 7));
    try { const rows = await api.get('/api/users/tokens', { q: f.q, status: f.status }); if (my === seq) draw(rows); } catch (e) { if (my === seq) out.replaceChildren(panel(null, emptyState(t('error.load_failed'), e.message, btn(t('common.retry'), { onClick: load })))); }
  }
  async function revoke(r) {
    if (!(await confirmDialog({ title: t('tok.revoke_title', { name: r.name }), message: t('tok.revoke_text_admin', { owner: r.owner }), confirmLabel: t('tok.revoke'), danger: true }))) return;
    try { await api.del('/api/tokens/' + r.id); toast(t('tok.revoked_toast'), 'ok'); load(); } catch (x) { toastError(x); }
  }
  function draw(rows) {
    if (!rows.length) { out.replaceChildren(panel(null, emptyState(t('tok.none_all'), t('tok.none_all_text')))); return; }
    const cols = tokenColumns({ owner: true, onRevoke: revoke });
    out.replaceChildren(h('div', { class: 'panel' }, table({ columns: cols, rows, rowKey: (r) => r.id, ariaLabel: t('usr.tab_tokens') }), h('div', { class: 'pager' }, h('span', { class: 'muted num' }, tn('common.rows_count', rows.length)))));
  }
  load();
}

export function tokenColumns({ owner, onRevoke }) {
  return [
    { key: 'name', label: t('tok.col_name'), cls: 'col-main', render: (r) => h('span', null, h('strong', null, r.name), ' ', h('span', { class: 'mono muted' }, r.hint)) },
    owner ? { key: 'owner', label: t('tok.col_owner'), render: (r) => h('span', null, r.owner, ' ', sourceBadge(r.owner_source)) } : null,
    { key: 'role', label: t('tok.col_role'), render: (r) => roleBadge(r.role) },
    { key: 'cidrs', label: t('tok.col_cidrs'), render: (r) => (r.allowed_cidrs.length ? h('span', { class: 'mono' }, r.allowed_cidrs.join(', ')) : h('span', { class: 'muted' }, t('tok.any_ip'))) },
    { key: 'expires_at', label: t('tok.col_expires'), render: (r) => h('span', { title: fmtDateTime(r.expires_at * 1000) }, fmtDateTime(r.expires_at * 1000)) },
    { key: 'last_used_at', label: t('tok.col_last_used'), render: (r) => (r.last_used_at ? h('span', { title: fmtDateTime(r.last_used_at * 1000) }, relTime(r.last_used_at * 1000), r.last_used_ip ? h('span', { class: 'mono muted' }, ` ${r.last_used_ip}`) : null) : h('span', { class: 'muted' }, t('tok.never_used')) ) },
    { key: 'status', label: t('common.status'), render: (r) => tokenStatus(r) },
    { key: 'actions', label: t('common.actions'), render: (r) => { if (r.status !== 'active') return ''; const b = btn(t('tok.revoke'), { small: true, icon: 'ban', onClick: () => onRevoke(r) }); b.setAttribute('aria-label', t('tok.revoke_aria', { name: r.name })); return b; } },
  ].filter(Boolean);
}
