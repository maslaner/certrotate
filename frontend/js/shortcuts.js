// Global keyboard shortcuts, the shortcut help dialog and the offline banner.
import { h, modal, btn, icon } from './ui.js';
import { t } from './i18n.js';
import { state } from './store.js';
import { navigate } from './router.js';

const GO = { d: '/dashboard', c: '/certificates', h: '/health', r: '/renewals', a: '/approvals', p: '/policies', u: '/audit', y: '/help' };

const typing = (el) => !!el && (el.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName) || el.getAttribute('role') === 'combobox');

export function shortcutRows() {
  const kbd = (...k) => h('span', { class: 'kbd-group' }, k.map((x, i) => [i ? h('span', { class: 'muted' }, ' ') : null, h('kbd', null, x)]));
  return [
    [kbd('/'), t('sc.search')],
    [kbd('Ctrl', 'K'), t('sc.palette')],
    [kbd('?'), t('sc.help')],
    [kbd('Esc'), t('sc.close')],
    ...Object.keys(GO).map((k) => [kbd('g', k), `${t('sc.goto').split(' (')[0]}: ${t('sc.go_' + k)}`]),
  ];
}

export function shortcutsTable() {
  return h('table', { class: 'table shortcuts' }, h('tbody', null, shortcutRows().map(([k, d]) => h('tr', null, h('td', { class: 'sc-key' }, k), h('td', null, d)))));
}

let open = null;
export function openShortcuts() {
  if (open) return;
  open = modal({ title: t('sc.title'), size: 'sm', body: shortcutsTable(), actions: [btn(t('common.close'), { onClick: () => open.close() })], onClose: () => { open = null; } });
}

export function installShortcuts() {
  let pendingG = 0;
  document.addEventListener('keydown', (e) => {
    if (!state.user || e.ctrlKey || e.metaKey || e.altKey) return;
    if (typing(document.activeElement) || document.querySelector('.overlay')) return;
    if (e.key === '/') {
      const s = document.querySelector('#main .filter-search input, #main input[type=search]');
      if (s) { e.preventDefault(); s.focus(); s.select && s.select(); }
      return;
    }
    if (e.key === '?') { e.preventDefault(); openShortcuts(); return; }
    if (pendingG && Date.now() - pendingG < 1200 && GO[e.key.toLowerCase()]) {
      e.preventDefault(); pendingG = 0; navigate(GO[e.key.toLowerCase()]); return;
    }
    pendingG = e.key === 'g' ? Date.now() : 0;
  });
}

// Banner shown when the API does not answer. Pages keep their last data; Retry probes /api/health and reloads the page.
export function installOfflineBanner() {
  let banner = null;
  const retry = async (b) => {
    b.disabled = true; b.textContent = t('offline.checking');
    let ok = false;
    try { const r = await fetch('/api/health', { cache: 'no-store' }); ok = r.ok; } catch (e) { ok = false; }
    b.disabled = false; b.textContent = t('offline.retry');
    if (ok) { hide(); window.dispatchEvent(new Event('cr:rerender')); } else note.textContent = t('offline.still');
  };
  const note = h('span', { class: 'offline-note' });
  function show() {
    if (banner) return;
    note.textContent = '';
    const b = btn(t('offline.retry'), { small: true, onClick: (e, el) => retry(el) });
    banner = h('div', { class: 'offline-banner', role: 'alert' }, icon('alert'), h('strong', null, t('offline.title')), h('span', null, t('offline.text')), note, b);
    document.body.prepend(banner);
  }
  function hide() { if (banner) { banner.remove(); banner = null; } }
  window.addEventListener('cr:net', (e) => { if (e.detail.ok) hide(); else show(); });
  window.addEventListener('offline', show);
}
