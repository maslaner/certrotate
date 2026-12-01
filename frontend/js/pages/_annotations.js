// Tags, notes and owner override of one certificate. Stored in CertRotate only (never written to the cluster).
// Everything user supplied is rendered through text nodes (h()); notes keep their line breaks with CSS, not markup.
import { h, icon, panel, btn, field, input, textarea, toggle, chipInput, formModal, confirmDialog, toast, toastError, badge } from '../ui.js';
import { t } from '../i18n.js';
import { api } from '../api.js';
import { can, state } from '../store.js';
import { timeEl, ownerText } from '../format.js';

const TAG_RE = /^[a-z0-9][a-z0-9._:-]{0,31}$/;
const EMAIL_RE = /^[A-Za-z0-9._%+-]{1,64}@(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,24}$/;
const enc = (uid) => uid.split('/').map(encodeURIComponent).join('/');

export function ownerSourceLabel(r) {
  return r.owner_source && r.owner_source !== 'none' ? t('ann.source_' + r.owner_source) : null;
}

export function annotationsPanel(r, reload) {
  const operate = can('operate');
  const base = '/api/certificates/' + enc(r.uid);
  let tags = [...(r.tags || [])];
  let notes = [...(r.notes || [])];
  const tagBox = h('div', { class: 'tag-list' });
  const tagMsg = h('div', { class: 'field-error', role: 'alert', hidden: true });
  const noteBox = h('ul', { class: 'note-list', 'aria-label': t('ann.notes') });
  const status = h('div', { class: 'sr-only', role: 'status', 'aria-live': 'polite' });

  async function saveTags(next) {
    try {
      const res = await api.put(base + '/tags', { tags: next });
      tags = res.tags; tagMsg.hidden = true; drawTags(); status.textContent = t('ann.tags_saved');
    } catch (e) { tagMsg.hidden = false; tagMsg.textContent = e.message; }
  }

  function drawTags() {
    tagBox.replaceChildren(...(tags.length ? tags.map((x) => h('span', { class: `tag-chip${operate ? '' : ' ro'}` }, x,
      operate ? h('button', { type: 'button', class: 'chip-x', 'aria-label': `${t('common.remove')} ${x}`, onclick: () => saveTags(tags.filter((y) => y !== x)) }, icon('x', { size: 12 })) : null)) : [h('span', { class: 'muted' }, t('ann.no_tags'))]));
  }

  function drawNotes() {
    noteBox.replaceChildren(...(notes.length ? [...notes].reverse().map((n) => h('li', { class: 'note-item' },
      h('div', { class: 'note-meta' }, h('span', null, n.by, ' · ', timeEl(n.at)),
        operate && (n.by === state.user.username || can('admin')) ? btn('', { icon: 'trash', small: true, variant: 'ghost', title: t('ann.delete_note'), aria: t('ann.delete_note'), onClick: async () => {
          if (!(await confirmDialog({ title: t('ann.delete_note'), message: t('ann.delete_note_text'), confirmLabel: t('common.delete'), danger: true }))) return;
          try { await api.del(`${base}/notes/${encodeURIComponent(n.id)}`); notes = notes.filter((x) => x.id !== n.id); drawNotes(); } catch (e) { toastError(e); }
        } }) : null),
      h('p', { class: 'note-text' }, n.text))) : [h('li', { class: 'muted' }, t('ann.no_notes'))]));
  }

  // ---- tag editor (operators)
  let tagEditor = null;
  if (operate) {
    const list = h('datalist', { id: 'ann-tag-options' });
    api.get('/api/tags').then((all) => list.replaceChildren(...all.map((x) => h('option', { value: x.tag })))).catch(() => {});
    const inp = input({ placeholder: t('ann.tag_ph'), maxlength: 32, list: 'ann-tag-options' });
    inp.setAttribute('aria-label', t('ann.add_tag'));
    const add = () => {
      const v = inp.value.trim().toLowerCase();
      if (!v) return;
      if (!TAG_RE.test(v)) { tagMsg.hidden = false; tagMsg.textContent = t('ann.tag_invalid'); return; }
      if (tags.includes(v)) { inp.value = ''; return; }
      if (tags.length >= 10) { tagMsg.hidden = false; tagMsg.textContent = t('ann.tags_max'); return; }
      inp.value = '';
      saveTags([...tags, v]);
    };
    inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); add(); } });
    tagEditor = h('div', { class: 'tag-add' }, inp, list, btn(t('ann.add_tag'), { icon: 'plus', onClick: add }));
  }

  // ---- note form (operators)
  let noteForm = null;
  if (operate) {
    const ta = textarea({ rows: 3, placeholder: t('ann.note_ph') });
    ta.setAttribute('maxlength', '1000');
    ta.setAttribute('aria-label', t('ann.add_note'));
    const count = h('span', { class: 'note-count', 'aria-hidden': 'true' }, '0 / 1000');
    ta.addEventListener('input', () => { count.textContent = `${ta.value.length} / 1000`; });
    const add = btn(t('ann.add_note'), { icon: 'plus', onClick: async (e, b) => {
      const text = ta.value.trim();
      if (!text) return;
      b.disabled = true;
      try { const n = await api.post(base + '/notes', { text }); notes.push(n); ta.value = ''; count.textContent = '0 / 1000'; drawNotes(); status.textContent = t('ann.note_added'); } catch (x) { toastError(x); } finally { b.disabled = false; }
    } });
    noteForm = h('div', { class: 'note-form' }, ta, count, h('div', null, add));
  }

  // ---- owner override
  const ov = r.owner_override;
  const ownerRows = [
    h('p', null, ownerText(r.owner), ' ', ownerSourceLabel(r) ? badge(ownerSourceLabel(r), r.owner_source === 'override' ? 'info' : 'mute', { dot: false }) : null),
  ];
  if (ov) {
    ownerRows.push(h('p', { class: 'muted' }, [ov.emails.length ? ov.emails.join(', ') : null, ov.team ? `${t('cert.owner_team')}: ${ov.team}` : null].filter(Boolean).join(' · '), ' · ', ov.force ? t('ann.force_on') : t('ann.force_off'), ov.applied ? '' : ` · ${t('ann.not_applied')}`, ov.by ? ` · ${ov.by}` : ''));
  }
  const ownerBtns = [];
  if (operate) {
    ownerBtns.push(btn(ov ? t('ann.owner_edit') : t('ann.owner_set'), { icon: 'edit', onClick: () => openOwnerForm() }));
    if (ov) ownerBtns.push(btn(t('ann.owner_clear'), { icon: 'trash', variant: 'ghost', onClick: async () => {
      if (!(await confirmDialog({ title: t('ann.owner_clear'), message: t('ann.owner_clear_text'), confirmLabel: t('ann.owner_clear'), danger: true }))) return;
      try { await api.del(base + '/owner-override'); toast(t('ann.owner_cleared'), 'ok'); reload(); } catch (e) { toastError(e); }
    } }));
  }

  function openOwnerForm() {
    let emails = ov ? [...ov.emails] : [];
    let team = ov ? ov.team : '';
    let force = ov ? !!ov.force : false;
    const chips = chipInput(emails, { placeholder: t('ann.owner_emails_ph'), ariaLabel: t('cert.owner_emails'), validate: (v) => EMAIL_RE.test(v), onChange: (v) => { emails = v; } });
    const teamIn = input({ value: team, maxlength: 63, onInput: (v) => { team = v; } });
    const body = h('div', { class: 'stack' },
      h('p', { class: 'muted' }, t('ann.owner_help')),
      field(t('cert.owner_emails'), chips, { hint: t('ann.owner_emails_hint') }),
      field(t('cert.owner_team'), teamIn, { optional: true }),
      toggle(t('ann.force'), { checked: force, hint: t('ann.force_hint'), onChange: (v) => { force = v; } }));
    formModal({ title: t('ann.owner_title'), size: 'md', body, submitLabel: t('common.save'), submit: async () => {
      emails = chips.getValues();
      await api.put(base + '/owner-override', { emails, team: team.trim(), force });
    }, onDone: () => { toast(t('ann.owner_saved'), 'ok'); reload(); } });
  }

  drawTags();
  drawNotes();
  return panel(t('ann.title'), [
    h('div', { class: 'ann-section' }, h('h3', null, t('ann.tags')), tagBox, tagMsg, tagEditor),
    h('div', { class: 'ann-section' }, h('h3', null, t('ann.owner')), ownerRows, ownerBtns.length ? h('div', { class: 'row' }, ownerBtns) : null, operate ? null : h('p', { class: 'muted' }, t('ann.readonly'))),
    h('div', { class: 'ann-section' }, h('h3', null, t('ann.notes')), noteForm, noteBox),
    status,
  ], { cls: 'ann-panel' });
}
