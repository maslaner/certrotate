import { h, panel, btn } from '../ui.js';
import { t } from '../i18n.js';
import { can } from '../store.js';
import { href } from '../router.js';

// First-run checklist built from real state: clusters registered, issuers defined, policies created.
// Returns null when everything is in place or the state could not be read.
export function setupPanel({ clusters, issuers, policies }) {
  if (issuers === null || policies === null) return null;
  const steps = [
    { id: 'cluster', done: clusters.length > 0, to: '/settings/clusters' },
    { id: 'issuer', done: issuers.length > 0, to: '/settings/issuers' },
    { id: 'policy', done: policies.length > 0, to: '/policies/new' },
  ];
  if (steps.every((s) => s.done)) return null;
  const admin = can('admin');
  const next = steps.find((s) => !s.done);
  const list = h('ol', { class: 'setup-list' }, steps.map((s, i) => h('li', { class: s.done ? 'is-done' : '', 'data-step': s.id },
    h('span', { class: 'setup-n' }, `${i + 1}.`),
    h('div', null, h('strong', null, t('setup.' + s.id)), h('div', { class: 'muted' }, t(`setup.${s.id}_text`))),
    s.done ? h('span', { class: 'badge badge-ok with-dot' }, t('setup.done')) : (admin ? btn(t('setup.go'), { small: true, variant: s === next ? 'primary' : 'default', href: href(s.to) }) : h('span', { class: 'badge badge-mute with-dot' }, t('setup.todo'))))));
  return panel(t('setup.title'), h('div', null, h('p', { class: 'muted' }, t('setup.sub')), list, h('p', { class: 'field-hint' }, admin ? '' : t('setup.ask_admin'), admin ? h('a', { href: href('/help') }, t('setup.help_link')) : null)));
}
