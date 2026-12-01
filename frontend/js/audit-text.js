import { h } from './ui.js';
import { has, label, t } from './i18n.js';
import { parseCid, certHref } from './format.js';

// Free text of an audit row: translated by its stable `code` (with `params`) when known, else the stored English note.
export function noteText(r, max = 120) {
  const code = r && (r.code || r.error_code);
  if (code && has(`errors.${code}`)) return t(`errors.${code}`, r.params || r.error_params || {}).slice(0, max);
  const s = r && (r.note || r.reason);
  return s ? String(s).slice(0, max) : '';
}

export const errorText = (r) => noteText({ code: r.error_code, params: r.error_params, note: r.error }, 400);

export const actionLabel = (a) => label('audit', a);

const NON_CERT = /^(policy|issuer|settings|notification|login|rollback_)/;

// Short description of what an audit row refers to (certificate link or note).
export function activityLine(r) {
  const out = [];
  if (r.cluster && r.cluster !== '-' && r.certificate && r.certificate !== '-' && !NON_CERT.test(r.action)) {
    const c = parseCid(r.certificate);
    out.push(h('a', { href: certHref(`${r.cluster}/${r.certificate}`) }, c.namespace ? `${c.namespace}/${c.name}` : r.certificate));
  } else if (r.action.startsWith('policy.') && r.name) out.push(r.name);
  else if (r.certificate && r.certificate !== '-') out.push(r.certificate);
  const note = noteText(r);
  if (note) out.push(h('span', { class: 'muted' }, ` ${note}`));
  return out;
}
