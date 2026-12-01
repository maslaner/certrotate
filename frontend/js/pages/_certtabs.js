import { tabs } from '../ui.js';
import { t } from '../i18n.js';
import { href } from '../router.js';

// List / calendar switch shown on top of both certificate views.
export function certTabs(active) {
  return tabs([{ id: 'list', label: t('cert.tab_list'), href: href('/certificates') }, { id: 'calendar', label: t('cal.tab'), href: href('/calendar') }], active, { ariaLabel: t('nav.certificates') });
}
