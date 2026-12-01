import { h, badge } from '../ui.js';
import { t, has } from '../i18n.js';
import { SEV_TONE } from '../format.js';

export const sevBadge = (sev) => badge(t('severity.' + sev), SEV_TONE[sev] || 'mute');

// Finding texts are translated by their stable code; the server's English text is the fallback for codes this build does not know.
export function findingMsg(f) { return has(`finding.${f.code}.msg`) ? t(`finding.${f.code}.msg`, f.params || {}) : (f.message || f.code); }
export function findingFix(f) { return has(`finding.${f.code}.fix`) ? t(`finding.${f.code}.fix`, f.params || {}) : (f.remediation || ''); }

export function findingItem(f) {
  return h('li', { class: `finding finding-${f.severity}` },
    h('div', { class: 'finding-head' }, sevBadge(f.severity), h('span', { class: 'finding-msg' }, findingMsg(f))),
    h('p', { class: 'finding-fix' }, h('strong', null, t('health.fix'), ': '), findingFix(f)),
    h('code', { class: 'finding-code' }, f.code));
}

// Count badge for the inventory table: the worst severity decides the colour.
export function findingsCell(list) {
  if (!list || !list.length) return h('span', { class: 'muted', title: t('health.none_cert') }, '-');
  const order = ['critical', 'high', 'medium', 'low', 'info'];
  const worst = order.find((s) => list.some((f) => f.severity === s));
  return badge(`${list.length}`, SEV_TONE[worst], { title: `${t('severity.' + worst)}: ${list.map((f) => f.code).join(', ')}` });
}

export const CODES = ['key.weak_rsa', 'key.weak_ec', 'sig.weak', 'eku.missing_server_auth', 'name.wildcard', 'trust.self_signed', 'name.no_san', 'name.host_mismatch', 'chain.unordered', 'chain.incomplete',
  'validity.long', 'expiry.expired', 'expiry.critical', 'expiry.soon', 'validity.not_yet_valid', 'ku.no_digital_signature', 'ku.ca_leaf'];
