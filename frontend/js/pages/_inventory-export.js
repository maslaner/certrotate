import { h, btn, busy, dropdown, formModal, checkbox, select, toast, toastError, alertBox, icon } from '../ui.js';
import { t } from '../i18n.js';
import { api, download } from '../api.js';

let options = null;
async function loadOptions() {
  if (!options) options = await api.get('/api/inventory/export/options');
  return options;
}

const EXT = { csv: 'csv', json: 'json', xlsx: 'xlsx' };

// Active page filters -> API query (the server applies the same filters as the page shows).
export function exportQuery(f, extra) {
  const subset = ['readonly', 'ignored', 'weak', 'attention'].includes(f.scope) ? f.scope : '';
  return {
    cluster: f.cluster, q: f.q, status: f.status, kind: f.kind, owner: f.owner, tag: f.tag, phase: f.phase, finding: f.finding,
    renewable: f.renewable ? 'true' : '', critical: f.critical ? 'true' : '', expiring: f.expiring, subset, scope: f.sys || 'all', ...(extra || {}),
  };
}

function activeFilterText(f) {
  const keys = ['q', 'status', 'kind', 'cluster', 'owner', 'tag', 'phase', 'finding', 'renewable', 'critical', 'expiring', 'scope', 'sys'];
  const on = keys.filter((k) => f[k] && f[k] !== 'all');
  return on.length ? t('export.filters_on', { filters: on.map((k) => `${k}=${f[k]}`).join(', ') }) : t('export.filters_off');
}

async function quick(f, format, bom) {
  try { await download('/api/inventory/export', exportQuery(f, { format, bom: bom ? 'true' : '' }), `certrotate-inventory.${EXT[format]}`); toast(t('export.done'), 'ok'); } catch (e) { toastError(e); }
}

async function chooser(f) {
  let opts;
  try { opts = await loadOptions(); } catch (e) { toastError(e); return; }
  const chosen = new Set(opts.default_columns);
  let format = 'csv';
  let bom = true;
  const colBox = h('div', { class: 'export-cols', role: 'group', 'aria-label': t('export.columns') });
  const bomBox = h('div');
  const drawCols = () => colBox.replaceChildren(...opts.columns.map((c) => checkbox(t('export.col.' + c), { checked: chosen.has(c), onChange: (v) => { if (v) chosen.add(c); else chosen.delete(c); } })));
  const drawBom = () => { bomBox.hidden = format !== 'csv'; };
  drawCols();
  const bomCb = checkbox(t('export.bom'), { checked: bom, onChange: (v) => { bom = v; } });
  bomBox.append(bomCb, h('p', { class: 'field-hint' }, t('export.bom_hint')));
  const fmt = select(opts.formats.map((x) => ({ value: x, label: t('export.fmt.' + x) })), { value: format, ariaLabel: t('export.format'), onChange: (v) => { format = v; drawBom(); } });
  const quickSel = h('div', { class: 'row' },
    btn(t('export.cols_all'), { small: true, variant: 'ghost', onClick: () => { opts.columns.forEach((c) => chosen.add(c)); drawCols(); } }),
    btn(t('export.cols_default'), { small: true, variant: 'ghost', onClick: () => { chosen.clear(); opts.default_columns.forEach((c) => chosen.add(c)); drawCols(); } }),
    btn(t('export.cols_none'), { small: true, variant: 'ghost', onClick: () => { chosen.clear(); drawCols(); } }));
  const body = h('div', { class: 'form' },
    h('p', { class: 'muted' }, activeFilterText(f)),
    h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('export.format')), fmt),
    bomBox,
    h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('export.columns')), quickSel, colBox),
    alertBox('info', t('export.injection_note')));
  formModal({
    title: t('export.title'), size: 'lg', body, submitLabel: t('export.download'),
    validate: () => { if (!chosen.size) { toast(t('export.need_column'), 'warn'); return false; } return true; },
    submit: async () => {
      const ordered = opts.columns.filter((c) => chosen.has(c));
      await download('/api/inventory/export', exportQuery(f, { format, bom: format === 'csv' && bom ? 'true' : '', columns: ordered.join(',') }), `certrotate-inventory.${EXT[format]}`);
      toast(t('export.done'), 'ok');
    },
  });
}

// "Export" menu for the certificates page. `getFilters` returns the live filter object.
export function exportMenu(getFilters) {
  const trigger = btn(t('export.menu'), { icon: 'download' });
  trigger.append(icon('chevron-down', { size: 12 }));
  return dropdown(trigger, () => [
    { label: t('export.quick_csv_excel'), onClick: () => quick(getFilters(), 'csv', true) },
    { label: t('export.quick_csv'), onClick: () => quick(getFilters(), 'csv', false) },
    { label: t('export.quick_json'), onClick: () => quick(getFilters(), 'json', false) },
    { divider: true },
    { label: t('export.choose'), onClick: () => chooser(getFilters()) },
  ]);
}
