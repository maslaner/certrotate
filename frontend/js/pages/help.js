import { h, panel, pageHeader, setTitle, table, phaseBadge, statusBadge } from '../ui.js';
import { t } from '../i18n.js';
import { shortcutsTable } from '../shortcuts.js';

const PHASES = ['Requested', 'PendingCA', 'Issued', 'AwaitingApproval', 'Waiting', 'Applying', 'Verifying', 'Active', 'Failed', 'RolledBack', 'Cancelled', 'DryRunComplete'];
const STATUSES = ['ok', 'expiring', 'critical', 'expired', 'invalid'];
const TERMS = ['certificate', 'request', 'policy', 'cluster', 'target', 'issuer', 'approval', 'window', 'rollback', 'system', 'finding', 'owner', 'token'];

export default function mount(root) {
  setTitle(t('help.title'));
  const life = table({ ariaLabel: t('help.sec_lifecycle'), rowKey: (p) => p, stack: false, rows: PHASES, columns: [
    { key: 'p', label: t('help.col_phase'), width: '220px', render: (p) => phaseBadge(p) },
    { key: 'm', label: t('help.col_meaning'), cls: 'wrap', render: (p) => t('help.ph.' + p) },
  ] });
  const st = table({ ariaLabel: t('help.sec_status'), rowKey: (s) => s, stack: false, rows: STATUSES, columns: [
    { key: 's', label: t('common.status'), width: '220px', render: (s) => statusBadge(s) },
    { key: 'm', label: t('help.col_meaning'), cls: 'wrap', render: (s) => t('help.st.' + s) },
  ] });
  const glossary = h('dl', { class: 'help-dl' }, TERMS.flatMap((k) => [h('dt', null, t(`help.g.${k}.term`)), h('dd', null, t(`help.g.${k}.def`))]));
  root.append(pageHeader(t('help.title'), { sub: t('help.sub') }), h('div', { class: 'help-grid' },
    panel(t('help.sec_lifecycle'), h('div', null, h('p', { class: 'muted' }, t('help.lifecycle_text')), life), { flush: false }),
    panel(t('help.sec_status'), h('div', null, h('p', { class: 'muted' }, t('help.status_text')), st)),
    panel(t('help.sec_glossary'), glossary),
    panel(t('help.sec_shortcuts'), shortcutsTable())));
}
