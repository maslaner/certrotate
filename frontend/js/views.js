// Saved views: named filter sets stored on the server (private, or shared by an administrator), with a per-user default.
// A page hands over how to read and apply its filters; this module owns the menu, dialogs and API calls.
import { h, icon, dropdown, formModal, confirmDialog, field, input, toggle, toast, toastError } from './ui.js';
import { t } from './i18n.js';
import { api } from './api.js';
import { can } from './store.js';
import { href } from './router.js';

export const VIEW_KEYS = {
  certificates: ['q', 'status', 'kind', 'cluster', 'phase', 'owner', 'renewable', 'critical', 'expiring', 'scope', 'sys', 'tag', 'sort', 'dir'],
  renewals: ['tab'],
  audit: ['actor', 'action', 'cluster', 'since', 'until', 'q'],
};

const same = (a, b) => {
  const ka = Object.keys(a || {}).filter((k) => a[k]); const kb = Object.keys(b || {}).filter((k) => b[k]);
  return ka.length === kb.length && ka.every((k) => String(a[k]) === String(b[k]));
};

async function copyText(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) await navigator.clipboard.writeText(text);
    else {
      const ta = h('textarea', { style: { position: 'fixed', opacity: '0' } }, text);
      document.body.appendChild(ta); ta.select(); document.execCommand('copy'); ta.remove();
    }
    toast(t('common.copied'), 'ok');
  } catch (e) { toast(t('common.copy_failed'), 'bad'); }
}

/**
 * opts: { page, path, get(): current filters (plain object of strings), apply(filters, viewId), active(): view id from the URL/page }
 * Returns an element; call `.autoApply(route)` once the page can accept filters (applies ?view=<id> or the user's default).
 */
export function viewsControl(opts) {
  const { page, path } = opts;
  const keys = VIEW_KEYS[page];
  let list = [];
  let activeId = '';
  const label = h('span', null, t('views.label'));
  const trigger = h('button', { type: 'button', class: 'btn btn-default', 'aria-label': t('views.label') }, icon('bookmark'), label);
  const pick = () => { const cur = opts.get() || {}; return Object.fromEntries(keys.filter((k) => cur[k]).map((k) => [k, String(cur[k])])); };
  const byId = (id) => list.find((v) => v.id === id);

  function paint() {
    const v = byId(activeId);
    const modified = v && !same(v.filters, pick());
    label.textContent = v ? `${v.name}${modified ? ' *' : ''}` : t('views.label');
    trigger.setAttribute('aria-label', v ? t('views.active', { name: v.name }) + (modified ? ' ' + t('views.modified') : '') : t('views.label'));
    trigger.title = trigger.getAttribute('aria-label');
  }

  async function load() {
    try { list = await api.get('/api/views', { page }); } catch (e) { list = []; }
    if (!byId(activeId)) activeId = '';
    paint();
  }

  function use(v) { activeId = v.id; opts.apply({ ...v.filters }, v.id); paint(); }
  function link(v) { return location.origin + location.pathname + href(path, { ...pick(), ...(v ? { view: v.id } : {}) }); }

  function nameForm(title, initial, submit, withShare) {
    let name = initial || '';
    let shared = false;
    const nameInput = input({ value: name, maxlength: 60, onInput: (v) => { name = v; } });
    const f = field(t('views.name'), nameInput);
    const body = h('div', { class: 'stack' }, f, withShare ? toggle(t('views.share'), { hint: t('views.share_hint'), onChange: (v) => { shared = v; } }) : null);
    formModal({ title, size: 'sm', body, submitLabel: t('common.save'), validate: () => { f.setError(name.trim() ? '' : t('views.name_required')); return !!name.trim(); }, submit: () => submit(name.trim(), shared) });
  }

  const items = () => {
    const out = [];
    const shared = list.filter((v) => v.shared); const mine = list.filter((v) => !v.shared);
    const row = (v) => ({ label: v.name + (v.is_default ? ` (${t('views.default')})` : ''), icon: v.shared ? 'user' : 'bookmark', active: v.id === activeId, onClick: () => use(v) });
    if (mine.length) { out.push({ heading: t('views.mine') }); mine.forEach((v) => out.push(row(v))); }
    if (shared.length) { out.push({ heading: t('views.shared') }); shared.forEach((v) => out.push(row(v))); }
    if (!list.length) out.push({ heading: t('views.none') });
    out.push({ divider: true });
    out.push({ label: t('views.save_new'), icon: 'plus', onClick: () => nameForm(t('views.save_new'), '', async (name, shared) => {
      try {
        const v = await api.post('/api/views', { page, name, filters: pick(), shared });
        await load(); use(byId(v.id) || v); toast(t('views.saved'), 'ok');
      } catch (e) { throw e; }
    }, can('admin')) });
    const v = byId(activeId);
    if (v) {
      out.push({ divider: true });
      out.push({ label: t('views.copy_link'), icon: 'link', onClick: () => copyText(link(v)) });
      if (v.can_edit) {
        out.push({ label: t('views.update'), icon: 'edit', onClick: async () => { try { await api.put('/api/views/' + encodeURIComponent(v.id), { filters: pick() }); await load(); toast(t('views.updated'), 'ok'); } catch (e) { toastError(e); } } });
        out.push({ label: t('views.rename'), icon: 'edit', onClick: () => nameForm(t('views.rename'), v.name, async (name) => { await api.put('/api/views/' + encodeURIComponent(v.id), { name }); await load(); toast(t('views.updated'), 'ok'); }, false) });
        if (can('admin')) out.push({ label: v.shared ? t('views.unshare') : t('views.share'), icon: 'user', onClick: async () => { try { await api.put('/api/views/' + encodeURIComponent(v.id), { shared: !v.shared }); await load(); toast(t('views.updated'), 'ok'); } catch (e) { toastError(e); } } });
      }
      out.push({ label: v.is_default ? t('views.unset_default') : t('views.set_default'), icon: 'check', onClick: async () => { try { await api.post('/api/views-default', { page, view_id: v.is_default ? null : v.id }); await load(); toast(t('views.updated'), 'ok'); } catch (e) { toastError(e); } } });
      if (v.can_edit) out.push({ label: t('views.delete'), icon: 'trash', onClick: async () => {
        if (!(await confirmDialog({ title: t('views.delete'), message: t('views.delete_text', { name: v.name }), confirmLabel: t('common.delete'), danger: true }))) return;
        try { await api.del('/api/views/' + encodeURIComponent(v.id)); activeId = ''; await load(); opts.apply(null, ''); toast(t('views.deleted'), 'ok'); } catch (e) { toastError(e); }
      } });
    }
    return out;
  };

  const el = h('div', { class: 'views-ctl' }, dropdown(trigger, items));
  el.refresh = paint;
  el.autoApply = async (route) => {
    await load();
    const q = route.query || {};
    activeId = q.view || '';
    if (activeId && byId(activeId)) { if (!keys.some((k) => q[k])) use(byId(activeId)); else paint(); return; }
    activeId = '';
    const hasFilter = keys.some((k) => q[k]);
    const def = list.find((v) => v.is_default);
    if (!hasFilter && def) use(def);
    paint();
  };
  el.setActive = (id) => { activeId = id || ''; paint(); };
  return el;
}
