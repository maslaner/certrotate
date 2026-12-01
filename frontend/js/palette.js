// Command palette: Ctrl/Cmd+K (or the header button) opens a modal combobox that searches the API and the app's own pages/actions.
// All text goes through text nodes (h()); results are role-aware and the recent list lives in localStorage (guarded).
import { h, icon, modal, debounce, nextId, statusBadge, toast, toastError, scopeFilter, scopeValue, scopeQuery } from './ui.js';
import { t, tn } from './i18n.js';
import { api } from './api.js';
import { can, state } from './store.js';
import { href, navigate } from './router.js';
import { certHref, requestHref } from './format.js';

const RECENT_KEY = 'cr.recent';
const MAX_RECENT = 6;
const MIN_QUERY = 2;
let current = null;

export function readRecent() {
  try {
    const v = JSON.parse(localStorage.getItem(RECENT_KEY) || '[]');
    return Array.isArray(v) ? v.filter((x) => x && typeof x.label === 'string' && typeof x.href === 'string').slice(0, MAX_RECENT) : [];
  } catch (e) { return []; }
}

function writeRecent(list) {
  try { localStorage.setItem(RECENT_KEY, JSON.stringify(list.slice(0, MAX_RECENT))); } catch (e) { /* storage unavailable */ }
}

export function remember(entry) {
  writeRecent([entry, ...readRecent().filter((x) => x.href !== entry.href)]);
}

// Navigation pages and actions, filtered by the signed-in user's capabilities.
export function localItems() {
  const pages = [
    { id: 'dashboard', label: t('nav.dashboard'), path: '/dashboard', icon: 'dashboard' },
    { id: 'certificates', label: t('nav.certificates'), path: '/certificates', icon: 'certificate' },
    { id: 'calendar', label: t('nav.calendar'), path: '/calendar', icon: 'calendar' },
    { id: 'renewals', label: t('nav.renewals'), path: '/renewals', icon: 'renew' },
    { id: 'schedule', label: t('nav.schedule'), path: '/schedule', icon: 'clock' },
    { id: 'approvals', label: t('nav.approvals'), path: '/approvals', icon: 'approve' },
    { id: 'policies', label: t('nav.policies'), path: '/policies', icon: 'policy' },
    { id: 'audit', label: t('nav.audit'), path: '/audit', icon: 'audit' },
    { id: 'profile', label: t('nav.profile'), path: '/profile', icon: 'user' },
    { id: 'health', label: t('nav.health'), path: '/health', icon: 'shield' },
    { id: 'help', label: t('nav.help'), path: '/help', icon: 'info', keywords: 'help yardım sözlük glossary kısayol shortcuts' },
  ];
  const actions = [];
  if (can('operate')) {
    actions.push({ id: 'new-renewal', label: t('palette.new_renewal'), path: '/renewals/new', icon: 'plus', keywords: 'new renewal yenileme yeni talep request' });
    actions.push({ id: 'rescan', label: t('palette.rescan'), icon: 'renew', keywords: 'rescan discovery tara', run: async () => {
      try { await api.post('/api/discovery/run'); toast(t('cert.rescan_done'), 'ok'); window.dispatchEvent(new Event('cr:clusters')); } catch (e) { toastError(e); }
    } });
  }
  if (can('admin')) {
    pages.push({ id: 'notifications', label: t('nav.notifications'), path: '/notifications/channels', icon: 'bell' });
    actions.push({ id: 'settings', label: t('palette.go_settings'), path: '/settings/general', icon: 'settings', keywords: 'settings ayarlar' });
    for (const [id, k] of [['general', 'settings.general'], ['ldap', 'settings.ldap'], ['sso', 'settings.sso'], ['security', 'settings.security'], ['clusters', 'settings.clusters'], ['issuers', 'settings.issuers'], ['audit-export', 'settings.audit_export'], ['system', 'settings.system']]) {
      pages.push({ id: 'settings-' + id, label: `${t('nav.settings')}: ${t(k)}`, path: '/settings/' + id, icon: 'settings' });
    }
  }
  return { pages, actions };
}

function matches(item, q) {
  const hay = `${item.label} ${item.keywords || ''}`.toLowerCase();
  return q.toLowerCase().split(/\s+/).filter(Boolean).every((w) => hay.includes(w));
}

export function openPalette() {
  if (!state.user) return null;
  if (current) { current.input.focus(); return current; }
  if (document.querySelector('.overlay')) return null; // another dialog has the focus
  const listId = nextId('pal');
  const input = h('input', { class: 'input pal-input', type: 'text', role: 'combobox', 'aria-expanded': 'true', 'aria-controls': listId, 'aria-autocomplete': 'list', 'aria-activedescendant': '',
    'aria-label': t('palette.label'), placeholder: t('palette.placeholder'), autocomplete: 'off', spellcheck: 'false', autofocus: true, maxlength: 100 });
  const list = h('div', { class: 'pal-list', role: 'listbox', id: listId, 'aria-label': t('palette.results') });
  const status = h('div', { class: 'sr-only', role: 'status', 'aria-live': 'polite' });
  let scope = scopeValue();
  const scopeBar = h('div', { class: 'pal-scope' }, scopeFilter({ value: scope, onChange: (v) => { scope = v; const q = input.value.trim(); if (q.length >= MIN_QUERY) { server = null; loading = true; search(q); render(); } input.focus(); } }));
  const body = h('div', null, h('div', { class: 'pal-input-wrap' }, icon('search'), input), scopeBar, list, status,
    h('div', { class: 'pal-foot', 'aria-hidden': 'true' }, h('span', null, t('palette.hint_nav')), h('span', null, t('palette.hint_open')), h('span', null, t('palette.hint_close'))));
  let options = [];
  let active = -1;
  let server = null; // last server answer for the current query
  let loading = false;
  let seq = 0;
  let ctrl = null;

  const m = modal({ title: t('palette.title'), size: 'md', body, onClose: () => { if (ctrl) ctrl.abort(); search.cancel(); current = null; } });
  m.el.classList.add('modal-palette');

  function choose(opt) {
    if (!opt) return;
    const q = input.value.trim();
    if (opt.recentClear) { writeRecent([]); render(); input.focus(); return; }
    if (opt.path) remember({ label: opt.label, sub: opt.sub || '', href: href(opt.path), q });
    m.close();
    if (opt.run) opt.run();
    else if (opt.path) navigate(opt.path);
    else if (opt.href) navigate(opt.href.replace(/^#/, ''));
  }

  function setActive(i, scroll = true) {
    active = i;
    list.querySelectorAll('.pal-opt').forEach((el, idx) => {
      const on = idx === active;
      el.classList.toggle('is-active', on);
      el.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    const el = list.querySelectorAll('.pal-opt')[active];
    input.setAttribute('aria-activedescendant', el ? el.id : '');
    if (el && scroll && el.scrollIntoView) el.scrollIntoView({ block: 'nearest' });
  }

  function groups() {
    const q = input.value.trim();
    const { pages, actions } = localItems();
    const out = [];
    if (!q) {
      const recent = readRecent();
      if (recent.length) out.push({ id: 'recent', title: t('palette.g_recent'), items: [...recent.map((r) => ({ label: r.label, sub: r.sub, path: r.href.replace(/^#/, ''), icon: 'clock' })), { label: t('palette.clear_recent'), recentClear: true, icon: 'x' }] });
      out.push({ id: 'actions', title: t('palette.g_actions'), items: actions.map((a) => ({ ...a })) });
      out.push({ id: 'pages', title: t('palette.g_pages'), items: pages.slice(0, 8) });
      return out;
    }
    const la = actions.filter((a) => matches(a, q));
    const lp = pages.filter((p) => matches(p, q)).slice(0, 6);
    if (la.length) out.push({ id: 'actions', title: t('palette.g_actions'), items: la });
    if (lp.length) out.push({ id: 'pages', title: t('palette.g_pages'), items: lp });
    if (server && server.q === q && server.scope === scope) {
      const g = server.groups;
      const add = (id, titleKey, items, total, mk) => { if (items && items.length) out.push({ id, title: t(titleKey), total, items: items.map(mk) }); };
      add('certificates', 'palette.g_certificates', g.certificates.items, g.certificates.total, (c) => ({ label: `${c.namespace}/${c.name}`, sub: [c.kind, c.cluster_name, c.host, c.owner && c.owner !== 'unknown' ? c.owner : ''].filter(Boolean).join(' · '), path: certHref(c.uid).replace(/^#/, ''), icon: 'certificate', badge: c.status }));
      add('requests', 'palette.g_requests', g.requests.items, g.requests.total, (r) => ({ label: r.id, sub: `${r.certificate} · ${r.cluster_name}`, path: requestHref(r.id).replace(/^#/, ''), icon: 'renew', badge: null }));
      add('policies', 'palette.g_policies', g.policies.items, g.policies.total, (p) => ({ label: p.name, sub: p.mode, path: '/policies/' + encodeURIComponent(p.id), icon: 'policy' }));
      add('issuers', 'palette.g_issuers', g.issuers.items, g.issuers.total, (i) => ({ label: i.name, sub: i.type, path: can('admin') ? '/settings/issuers' : '/renewals', icon: 'key' }));
      add('clusters', 'palette.g_clusters', g.clusters.items, g.clusters.total, (c) => ({ label: c.name, sub: c.id, path: '/certificates?cluster=' + encodeURIComponent(c.id), icon: 'server' }));
    }
    return out;
  }

  function render() {
    const gs = groups();
    options = [];
    const kids = [];
    gs.forEach((g) => {
      const hid = `${listId}-g-${g.id}`;
      const rows = g.items.map((it) => {
        const idx = options.length;
        options.push(it);
        return h('div', { class: 'pal-opt', role: 'option', id: `${listId}-o-${idx}`, 'aria-selected': 'false', onmousedown: (e) => e.preventDefault(), onclick: () => choose(it), onmousemove: () => { if (active !== idx) setActive(idx, false); } },
          icon(it.icon || 'search'), h('span', { class: 'pal-opt-main' }, h('span', { class: 'pal-opt-label' }, it.label), it.sub ? h('span', { class: 'pal-opt-sub' }, it.sub) : null), it.badge ? statusBadge(it.badge) : null);
      });
      kids.push(h('div', { role: 'group', 'aria-labelledby': hid }, h('div', { class: 'pal-group-title', id: hid }, g.title, g.total > g.items.length ? ` (${g.total})` : ''), rows));
    });
    const q = input.value.trim();
    if (!options.length) kids.push(h('div', { class: 'pal-empty', role: 'presentation' }, loading ? t('palette.searching') : q.length >= MIN_QUERY ? t('palette.none', { q }) : t('palette.type_more')));
    list.replaceChildren(...kids);
    list.setAttribute('aria-busy', loading ? 'true' : 'false');
    setActive(options.length ? Math.min(Math.max(active, 0), options.length - 1) : -1, false);
    if (active === -1 && options.length) setActive(0, false);
    status.textContent = options.length ? tn('palette.count', options.length) : (loading ? t('palette.searching') : t('palette.none', { q }));
  }

  const search = debounce(async (q) => {
    const my = ++seq;
    if (ctrl) ctrl.abort();
    ctrl = new AbortController();
    loading = true;
    render();
    try {
      const res = await api.get('/api/search', { q, limit: 5, scope: scopeQuery(scope) }, { signal: ctrl.signal });
      if (my !== seq) return;
      server = { ...res, q, scope };
    } catch (e) {
      if (e && e.name === 'AbortError') return;
      if (my !== seq) return;
      server = null;
      status.textContent = t('palette.failed');
    }
    loading = false;
    active = 0;
    render();
  }, 180);

  input.addEventListener('input', () => {
    const q = input.value.trim();
    active = 0;
    server = null;
    if (q.length >= MIN_QUERY) { loading = true; search(q); } else { loading = false; search.cancel(); seq++; if (ctrl) ctrl.abort(); }
    render();
  });
  input.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); if (options.length) setActive((active + 1) % options.length); } else if (e.key === 'ArrowUp') { e.preventDefault(); if (options.length) setActive((active - 1 + options.length) % options.length); } else if (e.key === 'Enter') {
      e.preventDefault();
      if (options[active]) choose(options[active]);
    }
  });
  current = { input, close: () => m.close() };
  render();
  return current;
}

export function installPalette() {
  document.addEventListener('keydown', (e) => {
    if (!(e.ctrlKey || e.metaKey) || e.shiftKey || e.altKey || e.key.toLowerCase() !== 'k') return;
    if (!state.user) return;
    e.preventDefault();
    if (current) { current.close(); return; }
    openPalette();
  });
}
