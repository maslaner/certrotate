import { h, panel, asyncView, skeleton, field, input, select, toggle, btn, busy, badge, alertBox, toast, toastError, table, confirmDialog } from '../ui.js';
import { t } from '../i18n.js';
import { api } from '../api.js';
import { fmtDateTime, relTime } from '../format.js';

export default function mount(body) {
  const view = asyncView(body, () => Promise.all([api.get('/api/settings/security'), api.get('/api/admin/sessions')]), ([cfg, rows]) => {
    const v = { idle: String(cfg.idle_timeout_minutes || 0), enforce: !!cfg.totp_enforce_admin };
    const save = btn(t('common.save'), { variant: 'primary', icon: 'check', onClick: (e, b) => busy(b, async () => {
      try { await api.put('/api/settings/security', { idle_timeout_minutes: Number(v.idle || 0), totp_enforce_admin: v.enforce }); toast(t('common.saved'), 'ok'); view.reload(true); } catch (x) { toastError(x); }
    }) });
    const policy = panel(t('sec.sec_policy'), h('div', { class: 'form' },
      field(t('sec.idle'), input({ type: 'number', min: 0, max: 1440, value: v.idle, onInput: (x) => { v.idle = x; } }), { hint: t('sec.idle_hint') }),
      toggle(t('sec.enforce'), { checked: v.enforce, hint: t('sec.enforce_hint'), onChange: (x) => { v.enforce = x; } }),
      h('div', { class: 'row' }, save)));

    const label = (r) => r.client || r.ip || r.sid.slice(0, 6);
    const sessions = panel(t('sec.sec_sessions'), rows.length ? table({ ariaLabel: t('sec.sessions_label'), rows, rowKey: (r) => r.sid, columns: [
      { key: 'username', label: t('sec.col_user'), render: (r) => h('span', null, h('strong', null, r.username), ' ', badge(t('prof.source.' + r.source), 'mute', { dot: false }), r.current ? [' ', badge(t('prof.current'), 'ok', { dot: false })] : null) },
      { key: 'client', label: t('prof.col_client'), render: (r) => label(r) },
      { key: 'ip', label: t('prof.col_ip'), render: (r) => h('span', { class: 'mono' }, r.ip || '-') },
      { key: 'created_at', label: t('prof.col_started'), render: (r) => fmtDateTime(r.created_at * 1000) },
      { key: 'last_seen', label: t('prof.col_seen'), render: (r) => relTime(r.last_seen * 1000) },
      { key: 'actions', label: '', render: (r) => h('span', { class: 'row' },
        btn(t('prof.revoke'), { small: true, icon: 'ban', aria: t('prof.revoke_aria', { client: `${r.username} ${label(r)}` }), onClick: (e, b) => busy(b, async () => { try { await api.post(`/api/admin/sessions/${encodeURIComponent(r.sid)}/revoke`); toast(t('prof.revoked'), 'ok'); view.reload(true); } catch (x) { toastError(x); } }) }),
        btn(t('sec.revoke_user'), { small: true, aria: t('sec.revoke_user_aria', { user: r.username }), onClick: (e, b) => busy(b, async () => { try { const o = await api.post(`/api/admin/users/${encodeURIComponent(r.username)}/sessions/revoke`, { source: r.source }); toast(t('sec.revoked_user', { n: o.revoked, user: r.username }), 'ok'); view.reload(true); } catch (x) { toastError(x); } }) })) },
    ] }) : h('p', { class: 'muted' }, t('sec.no_sessions')), { flush: !!rows.length });

    const rs = { user: '', source: 'local' };
    const reset = panel(t('sec.sec_reset'), h('div', { class: 'form' }, h('p', { class: 'muted' }, t('sec.reset_text')),
      h('div', { class: 'form-grid' },
        field(t('sec.reset_user'), input({ onInput: (x) => { rs.user = x.trim(); }, autocomplete: 'off' })),
        field(t('sec.reset_source'), select([{ value: 'local', label: t('prof.source.local') }, { value: 'ldap', label: t('prof.source.ldap') }], { value: rs.source, ariaLabel: t('sec.reset_source'), onChange: (x) => { rs.source = x; } }))),
      h('div', { class: 'row' }, btn(t('sec.reset_btn'), { variant: 'danger', icon: 'ban', onClick: async () => {
        if (!rs.user) return;
        if (!(await confirmDialog({ title: t('sec.reset_btn'), message: t('sec.reset_confirm', { user: rs.user }), confirmLabel: t('sec.reset_btn'), danger: true }))) return;
        try { await api.del(`/api/admin/users/${rs.source}/${encodeURIComponent(rs.user)}/totp`); toast(t('sec.reset_done', { user: rs.user }), 'ok'); view.reload(true); } catch (x) { toastError(x); }
      } }))));
    return h('div', { class: 'stack' }, h('div', { class: 'stack narrow' }, policy, reset), sessions);
  }, { skeleton: () => h('div', { class: 'stack narrow' }, panel(null, skeleton(4)), panel(null, skeleton(4))) });
  return () => view.destroy();
}
