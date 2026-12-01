import { h, panel, field, input, textarea, btn, alertBox, badge, table, select, formModal, modal, confirmDialog, copyButton, toast, toastError, codeBlock } from '../ui.js';
import { t } from '../i18n.js';
import { api } from '../api.js';
import { state } from '../store.js';
import { tokenColumns } from './users.js';

const CAPS = { viewer: ['read'], operator: ['read', 'operate'], approver: ['read', 'approve'], admin: ['read', 'operate', 'approve', 'admin'] };

function allowedRoles() {
  const mine = new Set(state.user.roles.flatMap((r) => CAPS[r] || []));
  return ['admin', 'approver', 'operator', 'viewer'].filter((r) => CAPS[r].every((c) => mine.has(c)));
}

// Profile page panel: the signed-in administrator's / operator's own API tokens.
export function tokensPanel() {
  const box = h('div');
  const canCreate = state.user.roles.some((r) => r === 'admin' || r === 'operator');
  async function load() {
    try {
      const rows = await api.get('/api/tokens');
      if (!rows.length) { box.replaceChildren(h('p', { class: 'muted' }, t('tok.none'))); return; }
      box.replaceChildren(table({ ariaLabel: t('tok.panel'), columns: tokenColumns({ owner: false, onRevoke: revoke }), rows, rowKey: (r) => r.id, stack: true }));
    } catch (x) { box.replaceChildren(alertBox('bad', x.message)); }
  }
  async function revoke(r) {
    if (!(await confirmDialog({ title: t('tok.revoke_title', { name: r.name }), message: t('tok.revoke_text'), confirmLabel: t('tok.revoke'), danger: true }))) return;
    try { await api.del('/api/tokens/' + r.id); toast(t('tok.revoked_toast'), 'ok'); load(); } catch (x) { toastError(x); }
  }
  function showSecret(res) {
    const m = modal({ title: t('tok.created_title'), size: 'md', onClose: load,
      body: h('div', { class: 'stack' }, alertBox('warn', t('tok.created_warn')), codeBlock(res.token, { label: res.name }), h('p', { class: 'muted' }, t('tok.created_usage'), ' ', h('code', { class: 'mono' }, 'Authorization: Bearer crt_...'))),
      actions: [copyButton(res.token, { label: t('common.copy'), variant: 'default' }), btn(t('tok.created_done'), { variant: 'primary', onClick: () => m.close() })] });
  }
  function create() {
    const v = { name: '', role: allowedRoles().includes('operator') ? 'operator' : allowedRoles()[0], days: '90', cidrs: '' };
    const roles = allowedRoles();
    const nameIn = input({ maxlength: 80, onInput: (x) => { v.name = x; } });
    const roleSel = select(roles.map((r) => ({ value: r, label: t('role.' + r) })), { value: v.role, ariaLabel: t('tok.col_role'), onChange: (x) => { v.role = x; } });
    const daysIn = input({ type: 'number', min: 1, max: 365, value: v.days, onInput: (x) => { v.days = x; } });
    const cidrIn = textarea({ rows: 3, mono: true, placeholder: '10.0.0.0/8\n192.0.2.7', onInput: (x) => { v.cidrs = x; } });
    const fName = field(t('tok.f_name'), nameIn); const fDays = field(t('tok.f_days'), daysIn, { hint: t('tok.f_days_hint') });
    formModal({ title: t('tok.create_title'), submitLabel: t('tok.create'), size: 'md',
      body: h('div', { class: 'stack' }, h('p', { class: 'muted' }, t('tok.create_text')), fName, field(t('tok.f_role'), roleSel, { hint: t('tok.f_role_hint') }), fDays, field(t('tok.f_cidrs'), cidrIn, { hint: t('tok.f_cidrs_hint'), optional: true })),
      validate: () => { fName.setError(v.name.trim() ? '' : t('tok.err_name')); const d = Number(v.days); fDays.setError(Number.isInteger(d) && d >= 1 && d <= 365 ? '' : t('tok.err_days')); return !!v.name.trim() && Number.isInteger(d) && d >= 1 && d <= 365; },
      submit: () => api.post('/api/tokens', { name: v.name.trim(), role: v.role, expires_in_days: Number(v.days), allowed_cidrs: v.cidrs.split(/[\s,]+/).filter(Boolean) }),
      onDone: (res) => { showSecret(res); load(); } });
  }
  load();
  return panel(t('tok.panel'), h('div', { class: 'stack' }, h('p', { class: 'muted' }, t('tok.panel_text')), box,
    canCreate ? h('div', { class: 'row' }, btn(t('tok.create'), { variant: 'primary', icon: 'key', onClick: create })) : alertBox('info', t('tok.cannot_create'))));
}
