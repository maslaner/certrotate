import { h, pageHeader, panel, field, input, btn, busy, badge, alertBox, toast, toastError, table, dl, segmented, select, formModal, confirmDialog, copyButton, setTitle } from '../ui.js';
import { t, lang } from '../i18n.js';
import { api, saveText } from '../api.js';
import { state, set } from '../store.js';
import { savePrefs, logout } from '../session.js';
import { fmtDateTime, relTime } from '../format.js';
import { href } from '../router.js';
import { timezoneOptions } from './_forms.js';
import { tokensPanel } from './_tokens.js';

const rerender = () => window.dispatchEvent(new Event('cr:rerender'));

export default function mount(root) {
  setTitle(t('prof.title'));
  const u = state.user;
  const body = h('div', { class: 'stack narrow' });
  root.append(pageHeader(t('prof.title'), { sub: t('prof.sub') }), body);

  const account = panel(t('prof.sec_account'), dl([
    { label: t('prof.username'), value: u.username, mono: true },
    { label: t('prof.display'), value: u.display },
    { label: t('prof.roles'), value: u.roles.map((r) => t('role.' + r)).join(', ') },
    { label: t('prof.source'), value: t('prof.source.' + u.source) },
  ]));

  const browserTz = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
  const tz = select([{ value: '', label: t('gen.tz_browser', { tz: browserTz }) }, ...timezoneOptions(state.timezone)], { value: state.timezone, searchable: true, ariaLabel: t('gen.timezone'), onChange: async (v) => { await savePrefs({ timezone: v }); toast(t('common.saved'), 'ok', 2500); rerender(); } });
  const prefs = panel(t('prof.sec_prefs'), h('div', { class: 'form' }, h('p', { class: 'muted' }, t('prof.prefs_text')),
    h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('gen.language')), segmented([{ value: 'tr', label: 'Türkçe' }, { value: 'en', label: 'English' }], lang(), async (v) => { await savePrefs({ lang: v }); rerender(); }, t('gen.language'))),
    field(t('gen.timezone'), tz),
    state.user.roles.includes('admin') ? h('p', null, h('a', { href: href('/settings/general') }, t('prof.more_prefs'))) : null));

  // ---- sessions
  const sessBox = h('div');
  const sessActions = h('div', { class: 'row' });
  async function loadSessions() {
    try {
      const rows = await api.get('/api/auth/sessions');
      const label = (r) => r.client || t('prof.unknown_client');
      sessBox.replaceChildren(table({ ariaLabel: t('prof.sessions_label'), rows, rowKey: (r) => r.sid, stack: true, columns: [
        { key: 'client', label: t('prof.col_client'), render: (r) => h('span', null, label(r), ' ', r.current ? badge(t('prof.current'), 'ok', { dot: false }) : null, r.mfa ? [' ', badge(t('prof.mfa_used'), 'info', { dot: false })] : null) },
        { key: 'ip', label: t('prof.col_ip'), render: (r) => h('span', { class: 'mono' }, r.ip || '-') },
        { key: 'created_at', label: t('prof.col_started'), render: (r) => fmtDateTime(r.created_at * 1000) },
        { key: 'last_seen', label: t('prof.col_seen'), render: (r) => relTime(r.last_seen * 1000) },
        { key: 'actions', label: '', render: (r) => (r.current ? '' : btn(t('prof.revoke'), { small: true, icon: 'ban', aria: t('prof.revoke_aria', { client: label(r) }), onClick: (e, b) => busy(b, async () => { try { await api.del('/api/auth/sessions/' + encodeURIComponent(r.sid)); toast(t('prof.revoked'), 'ok'); loadSessions(); } catch (x) { toastError(x); } }) })) },
      ] }));
    } catch (x) { sessBox.replaceChildren(alertBox('bad', x.message)); }
  }
  sessActions.append(
    btn(t('prof.revoke_others'), { icon: 'logout', onClick: (e, b) => busy(b, async () => { try { const r = await api.post('/api/auth/sessions/revoke-all', { except_current: true }); toast(t('prof.revoke_others_done', { n: r.revoked }), 'ok'); loadSessions(); } catch (x) { toastError(x); } }) }),
    btn(t('prof.revoke_everywhere'), { variant: 'danger', icon: 'ban', onClick: async () => {
      if (!(await confirmDialog({ title: t('prof.everywhere_title'), message: t('prof.everywhere_text'), confirmLabel: t('prof.revoke_everywhere'), danger: true }))) return;
      try { await api.post('/api/auth/sessions/revoke-all', { except_current: false }); await logout(); location.hash = '#/login'; location.reload(); } catch (x) { toastError(x); }
    } }));
  const sessions = panel(t('prof.sec_sessions'), h('div', { class: 'stack' }, h('p', { class: 'muted' }, t('prof.sessions_text')), sessBox, sessActions));
  loadSessions();

  // ---- two-factor
  const totpBox = h('div', { class: 'stack' });
  const totpPanel = panel(t('prof.sec_totp'), totpBox);
  let pending = null; // { secret, uri, qr } while an enrolment is open

  function codePrompt({ title, text, submitLabel, danger, run }) {
    let code = '';
    const inp = input({ autocomplete: 'one-time-code', onInput: (v) => { code = v; } });
    formModal({ title, size: 'sm', submitLabel, danger, body: h('div', { class: 'stack' }, h('p', null, text), field(t('prof.totp_code'), inp)),
      validate: () => !!code.trim(), submit: () => run(code.trim()), onDone: () => {} });
  }

  function showRecovery(codes, then) {
    const text = codes.join('\n');
    totpBox.replaceChildren(
      alertBox('ok', t('prof.totp_enabled_toast')),
      h('h3', null, t('prof.recovery_title')),
      h('p', { class: 'muted' }, t('prof.recovery_text')),
      h('ul', { class: 'recovery-codes mono', 'aria-label': t('prof.recovery_title') }, codes.map((c) => h('li', null, c))),
      h('div', { class: 'row' }, copyButton(text, { label: t('common.copy'), variant: 'default' }), btn(t('prof.recovery_download'), { icon: 'download', onClick: () => saveText(text + '\n', t('prof.totp_filename')) }), btn(t('prof.recovery_saved'), { variant: 'primary', icon: 'check', onClick: then })));
  }

  async function drawTotp() {
    let st;
    try { st = await api.get('/api/auth/totp'); } catch (x) { totpBox.replaceChildren(alertBox('bad', x.message)); return; }
    if (!st.available) { totpBox.replaceChildren(alertBox('info', t('prof.totp_oidc'))); return; }
    if (pending) { drawSetup(); return; }
    const mustEnrol = state.user.mfa_enroll_required && !st.enabled;
    if (!st.enabled) {
      totpBox.replaceChildren(
        mustEnrol ? alertBox('bad', t('prof.totp_must_enrol')) : null,
        h('p', { class: 'muted' }, t('prof.totp_text')),
        h('div', { class: 'row' }, badge(t('prof.totp_off'), 'mute'), btn(t('prof.totp_setup'), { variant: 'primary', icon: 'shield', onClick: (e, b) => busy(b, async () => { try { pending = await api.post('/api/auth/totp/setup'); drawSetup(); } catch (x) { toastError(x); } }) })));
      return;
    }
    totpBox.replaceChildren(
      h('p', { class: 'muted' }, t('prof.totp_text')),
      h('div', { class: 'row' }, badge(t('prof.totp_on'), 'ok'), h('span', { class: 'muted' }, t('prof.totp_recovery_left', { n: st.recovery_remaining }))),
      st.enforced ? alertBox('info', t('prof.totp_enforced')) : null,
      h('div', { class: 'row' },
        btn(t('prof.recovery_regen'), { icon: 'renew', onClick: () => codePrompt({ title: t('prof.recovery_regen'), text: t('prof.recovery_regen_text'), submitLabel: t('prof.recovery_regen'), run: async (code) => { const r = await api.post('/api/auth/totp/recovery', { code }); showRecovery(r.recovery_codes, drawTotp); } }) }),
        st.enforced ? null : btn(t('prof.totp_disable'), { variant: 'danger', icon: 'ban', onClick: () => codePrompt({ title: t('prof.totp_disable_title'), text: t('prof.totp_disable_text'), submitLabel: t('prof.totp_disable'), danger: true, run: async (code) => { await api.post('/api/auth/totp/disable', { code }); toast(t('prof.totp_disabled_toast'), 'ok'); drawTotp(); } }) })));
  }

  function drawSetup() {
    const err = h('div', { class: 'field-error', id: 'totp-error', role: 'alert', hidden: true });
    const code = input({ autocomplete: 'one-time-code', inputmode: 'numeric', maxlength: 8 });
    const confirm = async (e, b) => busy(b, async () => {
      err.hidden = true;
      try {
        const r = await api.post('/api/auth/totp/enable', { code: code.value.trim() });
        pending = null;
        set({ user: { ...state.user, mfa_enroll_required: false } });
        showRecovery(r.recovery_codes, () => { drawTotp(); rerender(); });
      } catch (x) { err.textContent = x.code === 'totp.code_invalid' || x.status === 422 ? t('prof.totp_code_invalid') : x.message; err.hidden = false; code.focus(); }
    });
    totpBox.replaceChildren(
      h('p', null, t('prof.totp_step1')),
      h('img', { class: 'totp-qr', src: pending.qr_data_url, alt: t('prof.totp_qr_alt'), width: 200, height: 200 }),
      h('p', { class: 'muted' }, t('prof.totp_manual'), ' ', h('code', { class: 'mono totp-secret', id: 'totp-secret' }, pending.secret), ' ', copyButton(pending.secret)),
      h('details', null, h('summary', null, t('prof.totp_uri')), h('code', { class: 'mono wrap' }, pending.uri)),
      h('p', null, t('prof.totp_step2')),
      field(t('prof.totp_code'), code),
      err,
      h('div', { class: 'row' }, btn(t('prof.totp_confirm'), { variant: 'primary', icon: 'check', onClick: confirm }), btn(t('prof.totp_cancel'), { onClick: () => { pending = null; drawTotp(); } })));
    code.focus();
  }
  drawTotp();

  body.append(...(state.user.mfa_enroll_required ? [totpPanel, account, sessions, prefs] : [account, totpPanel, sessions, ...(state.user.roles.some((r) => r === 'admin' || r === 'operator') ? [tokensPanel()] : []), prefs]));
}
