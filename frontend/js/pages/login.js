import { h, field, input, btn, icon, alertBox, setTitle } from '../ui.js';
import { t, lang, LANGS, has } from '../i18n.js';
import { state, set } from '../store.js';
import { login, mfaLogin, applyLang } from '../session.js';

// SSO callbacks come back as /?sso_error=<code>; show it once and clean the address bar.
function takeSsoError() {
  const q = new URLSearchParams(location.search);
  const code = q.get('sso_error');
  if (!code) return '';
  q.delete('sso_error');
  history.replaceState(null, '', location.pathname + (q.toString() ? '?' + q : '') + location.hash);
  return has('login.sso_error.' + code) ? t('login.sso_error.' + code) : t('login.sso_error.generic');
}

export default function mount(root, { onSuccess }) {
  let error = takeSsoError();
  let loading = false;
  let lastUser = '';
  let challenge = null; // { token } while the second factor is requested

  function draw() {
    const mode = (state.authConfig && state.authConfig.mode) || 'local';
    const sso = (state.authConfig && state.authConfig.sso) || { enabled: false };
    const err = h('div', { class: 'login-error', role: 'alert', hidden: !error }, error);
    const form = challenge ? mfaForm(err) : passwordForm(err, mode);
    const modeNote = mode === 'ldap' ? t('login.mode_ldap') : t('login.mode_local');
    const langs = h('div', { class: 'lang-switch', role: 'group', 'aria-label': t('nav.language') }, LANGS.map((l) => h('button', { type: 'button', lang: l, 'aria-pressed': lang() === l ? 'true' : 'false', onclick: () => { set({ lang: l }); applyLang(); setTitle(t('login.title')); draw(); } }, l.toUpperCase())));
    const ssoButton = sso.enabled && !challenge ? h('a', { class: 'btn btn-primary btn-block', id: 'login-sso', href: '/api/auth/oidc/login' + (location.hash && location.hash.startsWith('#/') && !location.hash.startsWith('#/login') ? '?next=' + encodeURIComponent(location.hash) : '') }, icon('key'), h('span', null, t('login.sso', { name: sso.label || t('login.sso_default') }))) : null;
    root.replaceChildren(h('main', { class: 'login-wrap' },
      h('div', { class: 'login-panel' },
        h('div', { class: 'login-brand' }, brand(), h('div', null, h('h1', null, 'CertRotate'), h('p', { class: 'muted' }, t('login.subtitle')))),
        challenge ? h('h2', { class: 'login-step' }, t('login.mfa_title')) : null,
        challenge ? null : (ssoButton ? err : null),
        ssoButton,
        ssoButton ? h('p', { class: 'login-or muted' }, t('login.or_local')) : null,
        challenge ? null : h('p', { class: 'login-mode' }, icon(mode === 'ldap' ? 'server' : 'user'), h('span', null, modeNote)),
        form,
        !challenge && mode === 'ldap' && state.authConfig && state.authConfig.local_fallback ? h('p', { class: 'field-hint' }, t('login.local_fallback')) : null,
        h('div', { class: 'login-foot' }, langs))));
    const first = document.getElementById(challenge ? 'login-code' : 'login-user');
    if (first && (!document.activeElement || document.activeElement === document.body)) first.focus();
  }

  function passwordForm(err, mode) {
    const user = input({ name: 'username', autocomplete: 'username', value: lastUser, onInput: (v) => { lastUser = v; } });
    user.id = 'login-user';
    const pass = input({ type: 'password', name: 'password', autocomplete: 'current-password' });
    const submit = btn(t('login.submit'), { variant: ((state.authConfig && state.authConfig.sso && state.authConfig.sso.enabled) ? 'default' : 'primary'), type: 'submit', cls: 'btn-block' });
    const showErr = !(state.authConfig && state.authConfig.sso && state.authConfig.sso.enabled);
    return h('form', { class: 'form', novalidate: true, onsubmit: async (e) => {
      e.preventDefault();
      if (loading) return;
      if (!user.value.trim() || !pass.value) { error = t('login.required'); draw(); return; }
      loading = true; submit.disabled = true; submit.classList.add('is-busy');
      try {
        const res = await login(user.value.trim(), pass.value);
        loading = false;
        if (res.mfa_required) { challenge = { token: res.mfa_token }; error = ''; draw(); return; }
        onSuccess();
      } catch (ex) {
        loading = false;
        error = ex.status === 401 ? t('login.invalid') : ex.status === 429 ? t('login.throttled') : ex.status === 0 ? t('error.network') : ex.message;
        draw();
        const u = document.getElementById('login-user'); if (u) u.focus();
      }
    } }, showErr ? err : null, field(t('login.username'), user), field(t('login.password'), pass), submit);
  }

  function mfaForm(err) {
    const code = input({ name: 'code', autocomplete: 'one-time-code', inputmode: 'text', maxlength: 24 });
    code.id = 'login-code';
    const submit = btn(t('login.mfa_submit'), { variant: 'primary', type: 'submit', cls: 'btn-block' });
    return h('form', { class: 'form', novalidate: true, onsubmit: async (e) => {
      e.preventDefault();
      if (loading) return;
      if (!code.value.trim()) { error = t('login.mfa_required_field'); draw(); return; }
      loading = true; submit.disabled = true; submit.classList.add('is-busy');
      try {
        await mfaLogin(challenge.token, code.value.trim());
        loading = false;
        onSuccess();
      } catch (ex) {
        loading = false;
        if (ex.code === 'auth.mfa_expired') { challenge = null; error = t('login.mfa_expired'); } else error = ex.status === 401 ? t('login.mfa_invalid') : ex.status === 429 ? t('login.throttled') : ex.status === 0 ? t('error.network') : ex.message;
        draw();
      }
    } }, err, h('p', { class: 'muted' }, t('login.mfa_text')), field(t('login.mfa_code'), code), submit,
      btn(t('login.mfa_back'), { variant: 'ghost', cls: 'btn-block', onClick: () => { challenge = null; error = ''; draw(); } }));
  }

  function brand() {
    const s = h('svg', { class: 'brand-mark brand-lg', viewBox: '0 0 24 24', 'aria-hidden': 'true', __svg: true });
    s.appendChild(h('circle', { cx: 12, cy: 12, r: 8, class: 'bm-ring', __svg: true }));
    s.appendChild(h('circle', { cx: 12, cy: 12, r: 2.6, class: 'bm-dot', __svg: true }));
    return s;
  }
  draw();
}
