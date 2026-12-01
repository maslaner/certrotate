import { h, icon, pageHeader, dropdown, roleBadge, emptyState, errorState, setTitle, clear, btn, toast, select } from './ui.js';
import { state, set, subscribe, can } from './store.js';
import { t, lang, LANGS, detectLang } from './i18n.js';
import { parse, onRoute, start, navigate, href } from './router.js';
import { setUnauthorizedHandler } from './api.js';
import { installPalette, openPalette } from './palette.js';
import { installShortcuts, installOfflineBanner } from './shortcuts.js';
import { bootstrap, logout, applyTheme, applyLang, savePrefs, refreshQueue, refreshClusters } from './session.js';

const app = document.getElementById('app');

// route table: first segment -> loader, nav group, capability
const ROUTES = {
  dashboard: { load: () => import('./pages/dashboard.js'), nav: 'dashboard', title: 'nav.dashboard', cluster: true },
  certificates: { load: (r) => (r.segments[1] ? import('./pages/certificate.js') : import('./pages/certificates.js')), nav: 'certificates', title: 'nav.certificates', cluster: true },
  renewals: { load: (r) => (r.segments[1] && r.segments[1] !== 'new' ? import('./pages/request.js') : import('./pages/renewals.js')), nav: 'renewals', title: 'nav.renewals', cluster: true },
  health: { load: () => import('./pages/health.js'), nav: 'health', title: 'nav.health', cluster: true },
  schedule: { load: () => import('./pages/schedule.js'), nav: 'renewals', title: 'nav.schedule', cluster: true },
  approvals: { load: () => import('./pages/approvals.js'), nav: 'approvals', title: 'nav.approvals' },
  policies: { load: (r) => (r.segments[1] ? import('./pages/policy-edit.js') : import('./pages/policies.js')), nav: 'policies', title: 'nav.policies' },
  notifications: { load: () => import('./pages/notifications.js'), nav: 'notifications', title: 'nav.notifications', need: 'admin' },
  audit: { load: () => import('./pages/audit.js'), nav: 'audit', title: 'nav.audit' },
  users: { load: () => import('./pages/users.js'), nav: 'users', title: 'nav.users', need: 'admin' },
  settings: { load: (r) => import('./pages/settings.js'), nav: 'settings', title: 'nav.settings', need: 'admin' },
  calendar: { load: () => import('./pages/calendar.js'), nav: 'certificates', title: 'nav.calendar', cluster: true },
  help: { load: () => import('./pages/help.js'), nav: 'help', title: 'nav.help' },
  profile: { load: () => import('./pages/profile.js'), nav: 'profile', title: 'nav.profile' },
};

let cleanup = null;
let main = null;
let topbar = null;
let drawerOpen = false;
let current = null;
let renderToken = 0;

setUnauthorizedHandler(() => {
  if (!state.user) return;
  set({ user: null });
  showLogin(location.hash);
});

function langSwitch() {
  const wrap = h('div', { class: 'lang-switch', role: 'group', 'aria-label': t('nav.language') });
  LANGS.forEach((l) => wrap.appendChild(h('button', { type: 'button', 'aria-pressed': lang() === l ? 'true' : 'false', lang: l, onclick: () => changeLang(l) }, l.toUpperCase())));
  return wrap;
}

async function changeLang(l) {
  if (l === lang()) return;
  await savePrefs({ lang: l });
  rerenderAll();
}

function navLink(id, route, text, ic, extra) {
  return h('a', { class: `nav-link${current && current.nav === id ? ' is-active' : ''}`, href: href(route), 'aria-current': current && current.nav === id ? 'page' : null, onclick: closeDrawer }, ic ? icon(ic) : null, h('span', null, text), extra || null);
}

function buildTopbar() {
  const admin = can('admin');
  const items = [
    h('li', null, navLink('dashboard', '/dashboard', t('nav.dashboard'), 'dashboard')),
    h('li', null, navLink('certificates', '/certificates', t('nav.certificates'), 'certificate')),
    h('li', null, navLink('health', '/health', t('nav.health'), 'shield')),
    h('li', null, navLink('renewals', '/renewals', t('nav.renewals'), 'renew')),
    h('li', null, navLink('approvals', '/approvals', t('nav.approvals'), 'approve', state.pending ? h('span', { class: 'nav-count num', 'aria-label': t('nav.pending_count', { n: state.pending }) }, state.pending) : null)),
    h('li', null, navLink('policies', '/policies', t('nav.policies'), 'policy')),
    admin ? h('li', null, navLink('notifications', '/notifications/channels', t('nav.notifications'), 'bell')) : null,
    h('li', null, navLink('audit', '/audit', t('nav.audit'), 'audit')),
    admin ? h('li', null, navLink('users', '/users', t('nav.users'), 'user')) : null,
  ];
  if (admin) {
    const tabs = [['general', 'settings.general'], ['ldap', 'settings.ldap'], ['sso', 'settings.sso'], ['security', 'settings.security'], ['clusters', 'settings.clusters'], ['issuers', 'settings.issuers'], ['audit-export', 'settings.audit_export'], ['system', 'settings.system']];
    const trg = h('button', { type: 'button', class: `nav-link${current && current.nav === 'settings' ? ' is-active' : ''}` }, icon('settings'), h('span', null, t('nav.settings')), icon('chevron-down', { size: 12 }));
    items.push(h('li', null, dropdown(trg, () => tabs.map(([id, k]) => ({ label: t(k), href: href('/settings/' + id), active: parse().segments[0] === 'settings' && parse().segments[1] === id })))));
  }
  const clusterSel = select([{ value: '', label: t('nav.all_clusters') }, ...state.clusters.map((c) => ({ value: c.id, label: c.name }))], { value: state.cluster, ariaLabel: t('nav.cluster_filter'), cls: 'cluster-select', onChange: (v) => { set({ cluster: v }); rerenderPage(); } });
  clusterSel.labelTarget.id = 'cluster-filter';
  const initial = (state.user.display || state.user.username || '?').slice(0, 2);
  const userTrg = h('button', { type: 'button', class: 'user-btn', 'aria-label': t('nav.user_menu') }, h('span', { class: 'avatar', 'aria-hidden': 'true' }, initial), h('span', { class: 'user-name' }, state.user.display || state.user.username), icon('chevron-down', { size: 12 }));
  const userMenu = dropdown(userTrg, () => [
    { heading: state.user.display || state.user.username },
    { heading: state.user.roles.map((r) => t('role.' + r)).join(', ') },
    { divider: true },
    { label: t('nav.profile'), href: href('/profile'), icon: 'user', active: parse().segments[0] === 'profile' },
    { label: t('nav.help'), href: href('/help'), icon: 'info', active: parse().segments[0] === 'help' },
    ...(admin ? [{ label: t('settings.general'), href: href('/settings/general'), icon: 'settings' }] : []),
    { label: t('nav.sign_out'), icon: 'logout', onClick: doLogout },
  ], { align: 'right' });
  const nav = h('ul', { class: `nav${drawerOpen ? ' is-open' : ''}`, id: 'main-nav' }, items);
  nav.prepend(h('li', { class: 'nav-drawer-close' }, btn('', { icon: 'x', variant: 'ghost', title: t('common.close'), onClick: closeDrawer })));
  const scrim = h('div', { class: 'drawer-scrim', hidden: !drawerOpen, onclick: closeDrawer });
  const bar = h('header', { class: 'topbar' }, h('div', { class: 'topbar-inner' },
    h('button', { type: 'button', class: 'btn btn-ghost btn-icon nav-toggle', 'aria-label': t('nav.menu'), 'aria-controls': 'main-nav', 'aria-expanded': String(drawerOpen), onclick: toggleDrawer }, icon('menu')),
    h('a', { class: 'brand', href: href('/' + state.landing), 'aria-label': 'CertRotate' }, brandMark(), h('span', { class: 'brand-text' }, 'CertRotate')),
    h('nav', { class: 'nav-landmark', 'aria-label': t('nav.main') }, nav), h('div', { class: 'topbar-spacer' }),
    h('div', { class: 'topbar-right' }, btn('', { icon: 'search', variant: 'ghost', title: t('palette.open'), aria: t('palette.open'), cls: 'palette-btn', onClick: openPalette }), current && current.cluster && (state.clusters.length > 1 || state.cluster) ? clusterSel : null, langSwitch(), userMenu)), scrim);
  return bar;
}

function brandMark() {
  const s = h('svg', { class: 'brand-mark', viewBox: '0 0 24 24', 'aria-hidden': 'true', __svg: true });
  s.appendChild(h('circle', { cx: 12, cy: 12, r: 8, class: 'bm-ring', __svg: true }));
  s.appendChild(h('circle', { cx: 12, cy: 12, r: 2.6, class: 'bm-dot', __svg: true }));
  return s;
}

function toggleDrawer() { drawerOpen = !drawerOpen; renderTopbar(); if (drawerOpen) { const f = document.querySelector('#main-nav .nav-link'); if (f) f.focus(); } }
function closeDrawer() { if (drawerOpen) { drawerOpen = false; renderTopbar(); } }

function renderTopbar() {
  if (!topbar) return;
  const focusId = document.activeElement && document.activeElement.id;
  const fresh = buildTopbar();
  topbar.replaceWith(fresh);
  topbar = fresh;
  if (focusId === 'cluster-filter') { const c = document.getElementById('cluster-filter'); if (c) c.focus(); }
}

async function doLogout() {
  if (cleanup) { try { cleanup(); } catch (e) { /* ignore */ } cleanup = null; }
  await logout();
  history.replaceState(null, '', '#/login');
  showLogin('');
}

function skipLink() { return h('a', { class: 'skip-link', href: '#main', onclick: (e) => { e.preventDefault(); main.focus(); } }, t('nav.skip')); }

function showShell() {
  clear(app);
  topbar = buildTopbar();
  main = h('main', { class: 'main', id: 'main', tabindex: '-1' });
  app.append(skipLink(), topbar, main);
}

async function showLogin(redirect) {
  if (cleanup) { try { cleanup(); } catch (e) { /* ignore */ } cleanup = null; }
  topbar = null; main = null;
  clear(app);
  setTitle(t('login.title'));
  const mod = await import('./pages/login.js');
  const box = h('div', { class: 'login-root' });
  app.append(h('a', { class: 'skip-link', href: '#login-user' }, t('nav.skip')), box);
  mod.default(box, { redirect, onSuccess: () => { const r = redirect && !/^#\/login/.test(redirect) ? redirect : href('/' + (state.landing || 'dashboard')); showShell(); history.replaceState(null, '', r); start(); } });
}

async function renderRoute(route) {
  if (!state.user || !main) return;
  const token = ++renderToken;
  if (cleanup) { try { cleanup(); } catch (e) { console.error(e); } cleanup = null; }
  closeDrawer();
  const seg = route.segments[0];
  if (!seg || seg === 'login') { navigate('/' + (state.landing || 'dashboard'), null, { replace: true }); return; }
  if (state.user.mfa_enroll_required && seg !== 'profile') { navigate('/profile', null, { replace: true }); return; }
  const def = ROUTES[seg];
  current = def || null;
  if (!def) {
    clear(main).append(emptyState(t('error.not_found'), t('error.not_found_text'), btn(t('nav.dashboard'), { variant: 'primary', href: href('/dashboard') })));
    setTitle(t('error.not_found'));
    renderTopbar();
    return;
  }
  renderTopbar();
  setTitle(t(def.title));
  clear(main);
  if (def.need && !can(def.need)) {
    main.append(pageHeader(t(def.title)), h('div', { class: 'panel' }, emptyState(t('error.requires_admin'), t('error.requires_admin_text'))));
    return;
  }
  try {
    const mod = await def.load(route);
    if (token !== renderToken) return;
    const result = mod.default(main, route, def);
    cleanup = typeof result === 'function' ? result : null;
    window.scrollTo(0, 0);
  } catch (e) {
    console.error(e);
    clear(main).append(errorState(e, () => renderRoute(parse())));
  }
}

function rerenderPage() { renderRoute(parse()); }

function rerenderAll() {
  applyLang();
  if (!state.user) return;
  renderTopbar();
  rerenderPage();
}

subscribe((changed) => {
  if (!state.user || !topbar) return;
  if (changed.includes('pending') || changed.includes('clusters')) renderTopbar();
});

onRoute((route) => { if (state.user && main) renderRoute(route); });

async function boot() {
  applyTheme();
  applyLang();
  app.append(h('div', { class: 'boot', role: 'status' }, t('common.loading')));
  let ok = false;
  try { ok = await bootstrap(); } catch (e) {
    clear(app).append(errorState(e, () => location.reload()));
    return;
  }
  if (!ok) { showLogin(location.hash); return; }
  showShell();
  start();
  setInterval(() => { if (state.user) refreshQueue(); }, 60000);
}

// Expose theme changes to settings page without import cycles.
window.addEventListener('cr:theme', () => applyTheme());
window.addEventListener('cr:rerender', () => rerenderAll());
window.addEventListener('cr:clusters', async () => { await refreshClusters(); renderTopbar(); });

installPalette();
installShortcuts();
installOfflineBanner();
boot();
