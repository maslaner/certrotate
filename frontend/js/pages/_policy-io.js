import { h, btn, busy, dropdown, icon, modal, select, alertBox, badge, table, toast, toastError, textarea, field } from '../ui.js';
import { t, tn } from '../i18n.js';
import { api, download } from '../api.js';

const ACTION_TONE = { create: 'ok', update: 'info', unchanged: 'mute', skip: 'mute', invalid: 'bad' };

export function exportMenu(getSelected) {
  const trigger = btn(t('pio.export'), { icon: 'download' });
  trigger.append(icon('chevron-down', { size: 12 }));
  const go = async (format, ids) => {
    try { await download('/api/policies/export', { format, ids: ids ? ids.join(',') : '' }, `certrotate-policies.${format}`); toast(t('pio.exported'), 'ok'); } catch (e) { toastError(e); }
  };
  return dropdown(trigger, () => {
    const sel = [...getSelected()];
    return [
      { label: t('pio.export_all_yaml'), onClick: () => go('yaml') },
      { label: t('pio.export_all_json'), onClick: () => go('json') },
      { divider: true },
      sel.length ? { label: t('pio.export_sel_yaml', { n: sel.length }), onClick: () => go('yaml', sel) } : { heading: t('pio.select_hint') },
      ...(sel.length ? [{ label: t('pio.export_sel_json', { n: sel.length }), onClick: () => go('json', sel) }] : []),
    ];
  });
}

function fieldText(v) {
  if (v === null || v === undefined || v === '') return '-';
  return typeof v === 'object' ? JSON.stringify(v) : String(v);
}

function warnText(w) {
  const k = `pio.warn.${w.code.replace('policy.import_', '')}`;
  return t(k, w);
}

function preview(res) {
  const s = res.summary;
  const chips = h('ul', { class: 'pio-summary', 'aria-label': t('pio.summary') }, ['create', 'update', 'unchanged', 'skip', 'invalid'].map((a) => h('li', null, badge(`${t('pio.action.' + a)}: ${s[a]}`, ACTION_TONE[a], { dot: false }))));
  const rows = res.results;
  const tbl = table({
    ariaLabel: t('pio.results'), rowKey: (r) => String(r.index), rows, columns: [
      { key: 'name', label: t('common.name'), cls: 'col-main', render: (r) => h('div', null, h('strong', null, r.name), r.renamed_from ? h('span', { class: 'cell-sub' }, t('pio.renamed_from', { name: r.renamed_from })) : null) },
      { key: 'action', label: t('pio.col_action'), render: (r) => badge(t('pio.action.' + r.action), ACTION_TONE[r.action], { dot: false }) },
      { key: 'detail', label: t('pio.col_detail'), render: (r) => h('div', { class: 'pio-detail' },
        ...r.errors.map((e) => h('div', { class: 'tone-bad' }, e)),
        ...r.warnings.map((w) => h('div', { class: 'tone-warn' }, warnText(w))),
        r.diff.length ? h('ul', { class: 'pio-diff' }, r.diff.map((d) => h('li', null, h('code', null, d.field), ': ', h('span', { class: 'pio-from' }, fieldText(d.from)), ' → ', h('span', { class: 'pio-to' }, fieldText(d.to))))) : null) },
    ] });
  return h('div', { class: 'stack' }, chips, tbl);
}

// Import dialog: pick/paste a file, preview (dry run), then apply.
export function openImport(onDone) {
  let text = '';
  let onConflict = 'skip';
  let last = null;
  const fileIn = h('input', { type: 'file', class: 'sr-only', id: 'pio-file', accept: '.yaml,.yml,.json,application/json,text/yaml' });
  const fileName = h('span', { class: 'muted' }, t('pio.no_file'));
  const area = textarea({ rows: 8, value: '', placeholder: t('pio.paste_ph'), onInput: (v) => { text = v; reset(); } });
  area.classList.add('mono');
  const conflict = select([{ value: 'skip', label: t('pio.conflict_skip') }, { value: 'update', label: t('pio.conflict_update') }, { value: 'rename', label: t('pio.conflict_rename') }],
    { value: onConflict, ariaLabel: t('pio.on_conflict'), onChange: (v) => { onConflict = v; if (text) previewIt(); } });
  const out = h('div', { 'aria-live': 'polite' });
  fileIn.addEventListener('change', async () => {
    const file = fileIn.files && fileIn.files[0];
    if (!file) return;
    fileName.textContent = file.name;
    if (file.size > 1_000_000) { out.replaceChildren(alertBox('bad', t('pio.too_big'))); return; }
    text = await file.text();
    area.value = text;
    previewIt();
  });
  const body = h('div', { class: 'form' },
    h('p', { class: 'muted' }, t('pio.import_text')),
    h('div', { class: 'field file-pick' }, h('label', { class: 'field-label', for: 'pio-file' }, t('pio.file')), h('div', { class: 'row' }, fileIn, h('label', { class: 'btn', for: 'pio-file' }, icon('upload'), h('span', null, t('pio.choose'))), fileName)),
    field(t('pio.paste'), area, { optional: true }),
    field(t('pio.on_conflict'), conflict, { hint: t('pio.conflict_hint') }),
    out);
  const previewBtn = btn(t('pio.preview'), { onClick: () => previewIt() });
  const applyBtn = btn(t('pio.apply'), { variant: 'primary', icon: 'check', disabled: true, onClick: (e, b) => busy(b, apply) });
  const m = modal({ title: t('pio.import_title'), size: 'xl', body, actions: [btn(t('common.cancel'), { onClick: () => m.close() }), previewBtn, applyBtn] });
  function reset() { last = null; applyBtn.disabled = true; }
  async function previewIt() {
    if (!text.trim()) { out.replaceChildren(alertBox('warn', t('pio.empty'))); return; }
    reset();
    try {
      last = await api.post('/api/policies/import', { content: text, dry_run: true, on_conflict: onConflict });
      out.replaceChildren(preview(last));
      applyBtn.disabled = last.summary.invalid > 0 || last.summary.create + last.summary.update === 0;
      if (last.summary.invalid) out.append(alertBox('bad', t('pio.has_invalid')));
      else if (last.summary.create + last.summary.update === 0) out.append(alertBox('info', t('pio.nothing')));
    } catch (e) { out.replaceChildren(alertBox('bad', e.message)); }
  }
  async function apply() {
    try {
      const r = await api.post('/api/policies/import', { content: text, dry_run: false, on_conflict: onConflict });
      toast(t('pio.imported', { n: r.summary.create + r.summary.update }), 'ok');
      m.close();
      if (onDone) onDone(r);
    } catch (e) { out.replaceChildren(alertBox('bad', e.message)); }
  }
  return m;
}
