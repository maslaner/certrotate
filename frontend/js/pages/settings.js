import { h, pageHeader, tabs, emptyState, setTitle, guardForm } from '../ui.js';
import { t } from '../i18n.js';
import { href } from '../router.js';

const TABS = { general: () => import('./settings-general.js'), ldap: () => import('./settings-ldap.js'), sso: () => import('./settings-sso.js'), security: () => import('./settings-security.js'), clusters: () => import('./settings-clusters.js'), issuers: () => import('./settings-issuers.js'), 'audit-export': () => import('./settings-export.js'), classification: () => import('./settings-classification.js'), system: () => import('./settings-system.js') };
const KEYS = { general: 'settings.general', ldap: 'settings.ldap', sso: 'settings.sso', security: 'settings.security', clusters: 'settings.clusters', issuers: 'settings.issuers', 'audit-export': 'settings.audit_export', classification: 'settings.classification', system: 'settings.system' };

export default function mount(root, route) {
  const tab = TABS[route.segments[1]] ? route.segments[1] : 'general';
  setTitle(t(KEYS[tab]));
  const body = h('div');
  root.append(pageHeader(t('nav.settings')), h('div', { class: 'stack' }, tabs(Object.keys(TABS).map((k) => ({ id: k, label: t(KEYS[k]), href: href('/settings/' + k) })), tab, { ariaLabel: t('nav.settings') }), body));
  let cleanup = null; let dead = false;
  const unguard = guardForm(body);
  TABS[tab]().then((m) => { if (!dead) cleanup = m.default(body, route); });
  return () => { dead = true; unguard(); if (typeof cleanup === 'function') cleanup(); };
}
