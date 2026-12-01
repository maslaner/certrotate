// DOM builder and shared components. Nothing here parses markup: all text goes through text nodes.
import { icon } from './icons.js';
import { t, tn, label } from './i18n.js';
import { navigate } from './router.js';
import { statusTone, phaseTone } from './format.js';

export { icon };

const SVG_NS = 'http://www.w3.org/2000/svg';
const PROPS = new Set(['value', 'checked', 'disabled', 'selected', 'hidden', 'open', 'readOnly', 'indeterminate', 'multiple', 'required']);

function append(el, c) {
  if (c === null || c === undefined || c === false || c === true) return;
  if (Array.isArray(c)) { c.forEach((x) => append(el, x)); return; }
  el.appendChild(c instanceof Node ? c : document.createTextNode(String(c)));
}

export function h(tag, props, ...children) {
  const svg = tag === 'svg' || (props && props.__svg);
  const el = svg ? document.createElementNS(SVG_NS, tag) : document.createElement(tag);
  if (props) {
    for (const [k, v] of Object.entries(props)) {
      if (v === null || v === undefined || k === '__svg') continue;
      if (k === 'class') { if (v) el.setAttribute('class', v); } else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
      else if (k === 'dataset') Object.assign(el.dataset, v);
      else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2).toLowerCase(), v);
      else if (PROPS.has(k) && !svg) el[k] = v;
      else if (v === false) continue;
      else el.setAttribute(k, v === true ? '' : v);
    }
  }
  children.forEach((c) => append(el, c));
  return el;
}

export const svgEl = (tag, props, ...children) => h(tag, { ...(props || {}), __svg: true }, ...children);
export const frag = (...children) => { const f = document.createDocumentFragment(); children.forEach((c) => append(f, c)); return f; };
export const clear = (el) => { el.replaceChildren(); return el; };

let uid = 0;
export const nextId = (p = 'id') => `${p}-${++uid}`;

// ---------- text helpers ----------
export function truncate(text, max = 40) {
  const s = String(text ?? '');
  return h('span', { class: 'trunc', title: s, style: { maxWidth: max + 'ch' } }, s);
}

export function mono(text) { return h('span', { class: 'mono' }, text); }

export function link(href, children, props) { return h('a', { href, ...(props || {}) }, children); }

// ---------- badges ----------
export function badge(text, tone = 'mute', opts = {}) {
  return h('span', { class: `badge badge-${tone}${opts.dot === false ? '' : ' with-dot'}`, title: opts.title }, text);
}

export const statusBadge = (s) => badge(label('status', s), statusTone(s));
export const phaseBadge = (p) => badge(label('phase', p), phaseTone(p));
export const roleBadge = (r) => badge(label('role', r), r === 'admin' ? 'info' : 'mute', { dot: false });

export function modeBadge(m) {
  return badge(label('mode', m), { Auto: 'info', DryRun: 'warn', Manual: 'mute' }[m] || 'mute', { dot: false });
}

export function kindTag(kind) { return h('span', { class: 'tag' }, label('kind', kind)); }

// ---------- buttons ----------
export function btn(text, opts = {}) {
  const { variant = 'default', icon: ic, onClick, small, type = 'button', disabled, title, href: hr, aria, cls } = opts;
  const cl = `btn btn-${variant}${small ? ' btn-sm' : ''}${!text ? ' btn-icon' : ''}${cls ? ' ' + cls : ''}`;
  const kids = [ic ? icon(ic) : null, text ? h('span', null, text) : null];
  if (hr) return h('a', { class: cl, href: hr, title, 'aria-label': !text ? (aria || title) : null }, kids);
  const b = h('button', { class: cl, type, disabled: !!disabled, title, 'aria-label': !text ? (aria || title) : null, onclick: onClick ? (e) => onClick(e, b) : null }, kids);
  return b;
}

// Run an async action while the button shows a busy state.
export async function busy(button, fn) {
  button.disabled = true;
  button.classList.add('is-busy');
  try { return await fn(); } finally { button.disabled = false; button.classList.remove('is-busy'); }
}

export function copyButton(getText, opts = {}) {
  const b = btn(opts.label || '', { icon: 'copy', small: true, variant: opts.variant || 'ghost', title: t('common.copy'), aria: t('common.copy'), onClick: async () => {
    try {
      const txt = typeof getText === 'function' ? getText() : getText;
      if (navigator.clipboard && window.isSecureContext) await navigator.clipboard.writeText(txt);
      else {
        const ta = h('textarea', { style: { position: 'fixed', opacity: '0' } }, txt);
        document.body.appendChild(ta); ta.select(); document.execCommand('copy'); ta.remove();
      }
      toast(t('common.copied'), 'ok');
    } catch (e) { toast(t('common.copy_failed'), 'bad'); }
  } });
  return b;
}

// ---------- form fields ----------
export function field(labelText, control, opts = {}) {
  const target = control.labelTarget || control;
  const id = target.id || nextId('f');
  if (target.tagName && !target.id && ['INPUT', 'SELECT', 'TEXTAREA', 'BUTTON'].includes(target.tagName)) target.id = id;
  const hintId = opts.hint ? id + '-hint' : null;
  const errId = id + '-err';
  if (target.setAttribute && hintId) target.setAttribute('aria-describedby', hintId);
  const err = h('div', { class: 'field-error', id: errId, role: 'alert', hidden: true });
  const wrap = h('div', { class: `field${opts.inline ? ' field-inline' : ''}${opts.cls ? ' ' + opts.cls : ''}` },
    labelText ? h('label', { class: 'field-label', for: id }, labelText, opts.optional ? h('span', { class: 'muted' }, ` (${t('common.optional')})`) : null) : null,
    control,
    opts.hint ? h('div', { class: 'field-hint', id: hintId }, opts.hint) : null,
    err);
  wrap.setError = (msg) => {
    err.hidden = !msg; err.textContent = msg || '';
    wrap.classList.toggle('has-error', !!msg);
    if (target.setAttribute) {
      target.setAttribute('aria-invalid', msg ? 'true' : 'false');
      const ids = (target.getAttribute('aria-describedby') || '').split(/\s+/).filter((x) => x && x !== errId);
      if (msg) ids.push(errId);
      if (ids.length) target.setAttribute('aria-describedby', ids.join(' ')); else target.removeAttribute('aria-describedby');
    }
  };
  return wrap;
}

export function input(opts = {}) {
  const { value = '', type = 'text', placeholder, onInput, onChange, name, autocomplete, cls, disabled, min, max, step, maxlength, list, inputmode } = opts;
  return h('input', { class: `input${cls ? ' ' + cls : ''}`, type, value, placeholder, name, autocomplete: autocomplete || (type === 'password' ? 'new-password' : 'off'), disabled, min, max, step, maxlength, list, inputmode,
    oninput: onInput ? (e) => onInput(e.target.value, e) : null, onchange: onChange ? (e) => onChange(e.target.value, e) : null, spellcheck: 'false' });
}

export function textarea(opts = {}) {
  const { value = '', rows = 4, placeholder, onInput, mono: m, name, cls, disabled } = opts;
  const ta = h('textarea', { class: `input textarea${m ? ' mono' : ''}${cls ? ' ' + cls : ''}`, rows, placeholder, name, disabled, spellcheck: 'false', oninput: onInput ? (e) => onInput(e.target.value, e) : null });
  ta.value = value;
  return ta;
}

// Custom listbox select (native <select> popups are avoided: consistent look, searchable, fully keyboard operable).
export function select(options, opts = {}) {
  const { onChange, cls, disabled, ariaLabel, searchable, placeholder } = opts;
  let list = options;
  let val = opts.value !== undefined && opts.value !== null ? opts.value : (list[0] ? list[0].value : '');
  let active = -1;
  let isOpen = false;
  const listId = nextId('lb');
  const text = h('span', { class: 'select-text' });
  const trigger = h('button', { type: 'button', class: 'input select-btn', role: 'combobox', 'aria-haspopup': 'listbox', 'aria-expanded': 'false', 'aria-controls': listId, 'aria-label': ariaLabel, disabled: !!disabled }, text, icon('chevron-down', { size: 12 }));
  const ul = h('ul', { class: 'select-list', role: 'listbox', id: listId });
  const search = searchable ? h('input', { class: 'select-search', type: 'text', placeholder: t('common.search'), 'aria-label': t('common.search'), autocomplete: 'off', spellcheck: 'false' }) : null;
  const pop = h('div', { class: 'select-pop', hidden: true }, search, ul);
  const wrap = h('div', { class: `select-wrap${cls ? ' ' + cls : ''}` }, trigger, pop);
  let shown = list;

  const labelOf = (v) => { const o = list.find((x) => x.value === v); return o ? o.label : (placeholder || ''); };
  const paint = () => { text.textContent = labelOf(val); text.classList.toggle('is-placeholder', !list.some((x) => x.value === val)); };
  const drawList = () => {
    shown = search && search.value.trim() ? list.filter((o) => String(o.label).toLowerCase().includes(search.value.trim().toLowerCase()) || String(o.value).toLowerCase().includes(search.value.trim().toLowerCase())) : list;
    ul.replaceChildren(...shown.map((o, i) => h('li', { class: `select-opt${o.value === val ? ' is-selected' : ''}${i === active ? ' is-active' : ''}${o.disabled ? ' is-disabled' : ''}`, role: 'option', id: `${listId}-${i}`, 'aria-selected': o.value === val ? 'true' : 'false', 'aria-disabled': o.disabled ? 'true' : null,
      onmousedown: (e) => { e.preventDefault(); if (!o.disabled) choose(o.value); }, onmousemove: () => { if (active !== i) { active = i; markActive(); } } }, o.label)));
    if (!shown.length) ul.appendChild(h('li', { class: 'select-empty' }, t('common.no_match')));
  };
  const markActive = () => {
    [...ul.children].forEach((li, i) => li.classList.toggle('is-active', i === active));
    const el = ul.children[active];
    (search || trigger).setAttribute('aria-activedescendant', el && el.id ? el.id : '');
    if (el && el.scrollIntoView) el.scrollIntoView({ block: 'nearest' });
  };
  const place = () => {
    const r = trigger.getBoundingClientRect();
    const below = window.innerHeight - r.bottom;
    const h2 = Math.min(280, (list.length + (search ? 2 : 0)) * 30 + 10);
    pop.style.minWidth = r.width + 'px';
    pop.style.left = Math.max(8, Math.min(r.left, window.innerWidth - Math.max(r.width, 220) - 8)) + 'px';
    if (below < h2 + 8 && r.top > below) { pop.style.top = 'auto'; pop.style.bottom = (window.innerHeight - r.top + 4) + 'px'; pop.style.maxHeight = Math.min(300, r.top - 12) + 'px'; } else { pop.style.bottom = 'auto'; pop.style.top = (r.bottom + 4) + 'px'; pop.style.maxHeight = Math.min(300, below - 12) + 'px'; }
  };
  const onDocDown = (e) => { if (!wrap.contains(e.target)) close(false); };
  const onScroll = (e) => { if (!pop.contains(e.target)) close(false); };
  function open() {
    if (isOpen || trigger.disabled) return;
    isOpen = true;
    if (search) search.value = '';
    active = Math.max(0, list.findIndex((o) => o.value === val));
    drawList();
    pop.hidden = false;
    place();
    trigger.setAttribute('aria-expanded', 'true');
    document.addEventListener('mousedown', onDocDown, true);
    window.addEventListener('scroll', onScroll, true);
    window.addEventListener('resize', close);
    markActive();
    if (search) search.focus();
  }
  function close(focus) {
    if (!isOpen) return;
    isOpen = false;
    pop.hidden = true;
    trigger.setAttribute('aria-expanded', 'false');
    document.removeEventListener('mousedown', onDocDown, true);
    window.removeEventListener('scroll', onScroll, true);
    window.removeEventListener('resize', close);
    if (focus === true) trigger.focus();
  }
  function choose(v) {
    const changed = v !== val;
    val = v;
    paint();
    close(true);
    if (changed) { if (onChange) onChange(v); wrap.dispatchEvent(new CustomEvent('change', { bubbles: true })); }
  }
  const nav = (e) => {
    const n = shown.length;
    if (e.key === 'ArrowDown') { e.preventDefault(); if (!isOpen) { open(); return; } active = (active + 1) % Math.max(1, n); markActive(); } else if (e.key === 'ArrowUp') { e.preventDefault(); if (!isOpen) { open(); return; } active = (active - 1 + n) % Math.max(1, n); markActive(); } else if (e.key === 'Home' && isOpen && !search) { e.preventDefault(); active = 0; markActive(); } else if (e.key === 'End' && isOpen && !search) { e.preventDefault(); active = n - 1; markActive(); } else if (e.key === 'Enter' || (e.key === ' ' && !search)) {
      e.preventDefault();
      if (!isOpen) open(); else if (shown[active] && !shown[active].disabled) choose(shown[active].value);
    } else if (e.key === 'Escape' && isOpen) { e.preventDefault(); e.stopPropagation(); close(true); } else if (e.key === 'Tab') close(false);
    else if (!search && e.key.length === 1 && /\S/.test(e.key)) {
      const from = isOpen ? active + 1 : list.findIndex((o) => o.value === val) + 1;
      const pool = isOpen ? shown : list;
      const k = e.key.toLowerCase();
      const idx = [...pool.slice(from), ...pool.slice(0, from)].find((o) => String(o.label).toLowerCase().startsWith(k));
      if (idx) { if (isOpen) { active = pool.indexOf(idx); markActive(); } else choose(idx.value); }
    }
  };
  trigger.addEventListener('keydown', nav);
  trigger.addEventListener('click', () => (isOpen ? close(true) : open()));
  if (search) { search.addEventListener('keydown', nav); search.addEventListener('input', () => { active = 0; drawList(); markActive(); }); }
  Object.defineProperty(wrap, 'value', { get: () => val, set: (v) => { val = v; paint(); } });
  Object.defineProperty(wrap, 'disabled', { get: () => trigger.disabled, set: (v) => { trigger.disabled = !!v; } });
  wrap.labelTarget = trigger;
  wrap.setOptions = (o, v) => { list = o; if (v !== undefined) val = v; paint(); };
  paint();
  return wrap;
}

export function checkbox(text, opts = {}) {
  const { checked = false, onChange, disabled, name, hint } = opts;
  const id = nextId('cb');
  const cb = h('input', { type: 'checkbox', id, checked, disabled, name, onchange: onChange ? (e) => onChange(e.target.checked, e) : null });
  const w = h('div', { class: 'check' }, cb, h('label', { for: id }, text, hint ? h('span', { class: 'check-hint' }, hint) : null));
  w.input = cb;
  return w;
}

export function toggle(text, opts = {}) {
  const { checked = false, onChange, disabled, hint } = opts;
  const id = nextId('sw');
  const cb = h('input', { type: 'checkbox', role: 'switch', id, class: 'switch-input', checked, disabled, onchange: onChange ? (e) => onChange(e.target.checked, e) : null });
  const w = h('div', { class: 'switch' }, cb, h('label', { for: id }, h('span', { class: 'switch-track', 'aria-hidden': 'true' }), h('span', { class: 'switch-text' }, text, hint ? h('span', { class: 'check-hint' }, hint) : null)));
  w.input = cb;
  return w;
}

export function radioGroup(name, options, value, onChange) {
  const g = h('div', { class: 'radio-group', role: 'radiogroup' });
  options.forEach((o) => {
    const id = nextId('rb');
    g.appendChild(h('div', { class: 'radio' }, h('input', { type: 'radio', name, id, value: o.value, checked: o.value === value, onchange: () => onChange(o.value) }),
      h('label', { for: id }, o.label, o.hint ? h('span', { class: 'check-hint' }, o.hint) : null)));
  });
  return g;
}

export function segmented(options, value, onChange, ariaLabel) {
  const wrap = h('div', { class: 'segmented', role: 'group', 'aria-label': ariaLabel });
  const render = (v) => {
    wrap.replaceChildren(...options.map((o) => h('button', { type: 'button', class: o.value === v ? 'is-active' : '', 'aria-pressed': o.value === v ? 'true' : 'false', onclick: () => { render(o.value); onChange(o.value); } },
      o.label, o.count !== undefined ? h('span', { class: 'seg-count num' }, o.count) : null)));
  };
  render(value);
  wrap.setValue = render;
  return wrap;
}

// Tag-style input for lists of strings or numbers.
export function chipInput(values, opts = {}) {
  const { onChange, placeholder, validate, type = 'text', suffix } = opts;
  let list = [...values];
  const wrap = h('div', { class: 'chips-input' });
  const inp = h('input', { class: 'chips-field', type, placeholder, 'aria-label': opts.ariaLabel || placeholder, autocomplete: 'off', spellcheck: 'false' });
  const draw = () => {
    wrap.replaceChildren(...list.map((v, i) => h('span', { class: 'chip' }, String(v) + (suffix ? ' ' + suffix : ''),
      h('button', { type: 'button', class: 'chip-x', 'aria-label': `${t('common.remove')} ${v}`, onclick: () => { list.splice(i, 1); draw(); onChange && onChange([...list]); } }, icon('x', { size: 12 }))), ), inp);
  };
  const commit = () => {
    const raw = inp.value.trim().replace(/,$/, '');
    if (!raw) return;
    const v = type === 'number' ? Number(raw) : raw;
    if (validate && !validate(v)) { inp.setAttribute('aria-invalid', 'true'); return; }
    inp.removeAttribute('aria-invalid');
    if (!list.includes(v)) { list.push(v); onChange && onChange([...list]); }
    inp.value = '';
    draw();
    inp.focus();
  };
  inp.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' || e.key === ',') { e.preventDefault(); commit(); } else if (e.key === 'Backspace' && !inp.value && list.length) { list.pop(); draw(); onChange && onChange([...list]); inp.focus(); }
  });
  inp.addEventListener('blur', commit);
  wrap.addEventListener('click', () => inp.focus());
  draw();
  wrap.labelTarget = inp;
  wrap.getValues = () => [...list];
  wrap.setValues = (v) => { list = [...v]; draw(); };
  return wrap;
}

// Fixed-choice chips (toggle buttons), for weekdays and kinds.
export function chipToggle(options, selected, onChange, ariaLabel) {
  const set = new Set(selected);
  const wrap = h('div', { class: 'chip-toggle', role: 'group', 'aria-label': ariaLabel });
  const draw = () => wrap.replaceChildren(...options.map((o) => h('button', { type: 'button', class: set.has(o.value) ? 'is-on' : '', 'aria-pressed': set.has(o.value) ? 'true' : 'false', title: o.title,
    onclick: () => { set.has(o.value) ? set.delete(o.value) : set.add(o.value); draw(); onChange([...set]); } }, o.label)));
  draw();
  return wrap;
}

// ---------- layout ----------
export function pageHeader(title, opts = {}) {
  return h('header', { class: 'page-head' },
    h('div', { class: 'page-head-main' },
      opts.crumbs ? h('nav', { class: 'crumbs', 'aria-label': 'breadcrumb' }, opts.crumbs.map((c, i) => [i ? h('span', { class: 'crumb-sep', 'aria-hidden': 'true' }, '/') : null, c.href ? h('a', { href: c.href }, c.label) : h('span', null, c.label)])) : null,
      h('h1', { id: 'page-title', tabindex: '-1' }, title, opts.badge || null),
      opts.sub ? h('p', { class: 'page-sub' }, opts.sub) : null),
    opts.actions ? h('div', { class: 'page-actions' }, opts.actions) : null);
}

export function panel(title, body, opts = {}) {
  return h('section', { class: `panel${opts.cls ? ' ' + opts.cls : ''}` },
    (title || opts.actions) ? h('div', { class: 'panel-head' }, title ? h('h2', null, title) : h('span'), opts.actions ? h('div', { class: 'panel-actions' }, opts.actions) : null) : null,
    h('div', { class: `panel-body${opts.flush ? ' flush' : ''}` }, body));
}

export function dl(items, opts = {}) {
  const rows = items.filter((i) => i && i.value !== null && i.value !== undefined && i.value !== '' && i.value !== false);
  return h('dl', { class: `dl${opts.wide ? ' dl-wide' : ''}` }, rows.map((i) => h('div', { class: 'dl-row' }, h('dt', null, i.label), h('dd', null, h('span', { class: `dl-val${i.mono ? ' mono' : ''}` }, i.value), i.copy ? copyButton(i.copy) : null))));
}

export function alertBox(tone, content, opts = {}) {
  return h('div', { class: `alert alert-${tone}`, role: tone === 'bad' ? 'alert' : 'status' }, icon(tone === 'ok' ? 'check' : tone === 'info' ? 'info' : 'alert'), h('div', { class: 'alert-body' }, opts.title ? h('strong', null, opts.title) : null, content), opts.action || null);
}

export function emptyState(title, text, action) {
  return h('div', { class: 'empty' }, h('div', { class: 'empty-title' }, title), text ? h('p', { class: 'empty-text' }, text) : null, action ? h('div', { class: 'empty-action' }, action) : null);
}

export function errorState(err, retry) {
  const msg = err && err.status === 0 ? t('error.network') : (err && err.message) || t('error.unknown');
  return h('div', { class: 'empty empty-error', role: 'alert' }, h('div', { class: 'empty-title' }, err && err.status === 403 ? t('error.forbidden') : t('error.load_failed')), h('p', { class: 'empty-text' }, msg),
    retry ? h('div', { class: 'empty-action' }, btn(t('common.retry'), { icon: 'renew', onClick: retry })) : null);
}

export function skeleton(lines = 3, opts = {}) {
  return h('div', { class: 'skel-block', 'aria-hidden': 'true' }, Array.from({ length: lines }, (_, i) => h('div', { class: 'skel', style: { width: opts.widths ? opts.widths[i % opts.widths.length] : (i === lines - 1 ? '60%' : '100%') } })));
}

export function tableSkeleton(rows = 6, cols = 5) {
  return h('div', { class: 'panel', 'aria-busy': 'true' }, h('div', { class: 'skel-table', 'aria-hidden': 'true' },
    Array.from({ length: rows }, () => h('div', { class: 'skel-row' }, Array.from({ length: cols }, (_, i) => h('div', { class: 'skel', style: { width: i === 0 ? '70%' : '55%' } }))))),
  h('span', { class: 'sr-only', role: 'status' }, t('common.loading')));
}

// Load data into a container with skeleton, error and retry. Returns controller with reload().
export function asyncView(root, loader, render, opts = {}) {
  let dead = false;
  let seq = 0;
  const ctl = {
    destroy() { dead = true; },
    async reload(silent) {
      const my = ++seq;
      if (!silent) root.replaceChildren(opts.skeleton ? opts.skeleton() : tableSkeleton());
      try {
        const data = await loader();
        if (dead || my !== seq) return;
        const out = render(data, ctl);
        root.replaceChildren(...(Array.isArray(out) ? out : [out]));
        if (opts.onRender) opts.onRender(data);
      } catch (e) {
        if (dead || my !== seq) return;
        if (e && e.status === 401) return;
        if (silent) return;
        root.replaceChildren(errorState(e, () => ctl.reload()));
      }
    },
  };
  ctl.reload();
  return ctl;
}

// ---------- tables ----------
export function sortRows(rows, key, dir, getters = {}) {
  const get = getters[key] || ((r) => r[key]);
  const m = dir === 'desc' ? -1 : 1;
  return [...rows].sort((a, b) => {
    const x = get(a); const y = get(b);
    if (x === y) return 0;
    if (x === null || x === undefined || x === '') return 1;
    if (y === null || y === undefined || y === '') return -1;
    if (typeof x === 'number' && typeof y === 'number') return (x - y) * m;
    return String(x).localeCompare(String(y), undefined, { numeric: true, sensitivity: 'base' }) * m;
  });
}

// A sort click usually re-renders the whole table; put keyboard focus back on the same header button.
function keepFocus(key) {
  setTimeout(() => {
    if (document.activeElement && document.activeElement !== document.body && document.body.contains(document.activeElement)) return;
    const b = document.querySelector(`.th-sort[data-sortkey="${CSS.escape(key)}"]`);
    if (b) b.focus();
  }, 0);
}

export function table(opts) {
  const { columns, rows, rowKey, sort, onSort, selection, rowHref, rowClass, ariaLabel, stack = true, maxHeight, caption } = opts;
  const thead = h('thead', null, h('tr', null,
    selection ? h('th', { class: 'col-check' }, (() => {
      const all = h('input', { type: 'checkbox', 'aria-label': t('common.select_all'), checked: rows.length > 0 && rows.every((r) => selection.set.has(rowKey(r))), onchange: (e) => { rows.forEach((r) => (e.target.checked ? selection.set.add(rowKey(r)) : selection.set.delete(rowKey(r)))); selection.onChange(); } });
      return all;
    })()) : null,
    columns.map((c) => {
      const active = sort && sort.key === c.key;
      const th = h('th', { class: `${c.align === 'right' ? 'al-r' : ''}${c.cls ? ' ' + c.cls : ''}`, scope: 'col', 'aria-sort': active ? (sort.dir === 'asc' ? 'ascending' : 'descending') : (c.sort ? 'none' : null), style: c.width ? { width: c.width } : null },
        c.sort && onSort ? h('button', { type: 'button', class: 'th-sort', onclick: () => { onSort(c.key); keepFocus(c.key); }, 'data-sortkey': c.key }, h('span', null, c.label), h('span', { class: 'sort-ind' }, active ? icon(sort.dir === 'asc' ? 'chevron-up' : 'chevron-down', { size: 12 }) : icon('sort', { size: 12 }))) : h('span', null, c.label));
      return th;
    })));
  const tbody = h('tbody', null, rows.map((r) => {
    const tr = h('tr', { class: rowClass ? rowClass(r) : null, 'data-key': rowKey ? rowKey(r) : null });
    if (selection) tr.appendChild(h('td', { class: 'col-check' }, h('input', { type: 'checkbox', 'aria-label': t('common.select_row'), checked: selection.set.has(rowKey(r)), onchange: (e) => { e.target.checked ? selection.set.add(rowKey(r)) : selection.set.delete(rowKey(r)); selection.onChange(); } })));
    columns.forEach((c) => {
      const v = c.render ? c.render(r) : r[c.key];
      tr.appendChild(h('td', { class: `${c.align === 'right' ? 'al-r num' : ''}${c.cls ? ' ' + c.cls : ''}`, 'data-label': c.label }, v === null || v === undefined ? '' : v));
    });
    if (rowHref) {
      tr.classList.add('is-link');
      tr.addEventListener('click', (e) => { if (e.target.closest('a,button,input,select,label')) return; if (window.getSelection && String(window.getSelection())) return; navigate(rowHref(r).replace(/^#/, '')); });
    }
    return tr;
  }));
  const tbl = h('table', { class: `table${stack ? ' stackable' : ''}`, 'aria-label': ariaLabel }, caption ? h('caption', { class: 'sr-only' }, caption) : null, thead, tbody);
  return h('div', { class: 'table-wrap', style: maxHeight ? { maxHeight } : null, tabindex: '0', role: 'region', 'aria-label': ariaLabel }, tbl);
}

export function paginate(rows, page, size) {
  const pages = Math.max(1, Math.ceil(rows.length / size));
  const p = Math.min(Math.max(1, page), pages);
  return { items: rows.slice((p - 1) * size, p * size), page: p, pages, total: rows.length, from: rows.length ? (p - 1) * size + 1 : 0, to: Math.min(rows.length, p * size) };
}

export function pager(pg, onPage) {
  if (pg.pages <= 1) return h('div', { class: 'pager' }, h('span', { class: 'muted num' }, tn('common.rows_count', pg.total)));
  return h('div', { class: 'pager' },
    h('span', { class: 'muted num' }, t('common.range', { from: pg.from, to: pg.to, total: pg.total })),
    h('div', { class: 'pager-btns' },
      btn('', { icon: 'chevron-left', small: true, title: t('common.prev'), disabled: pg.page <= 1, onClick: () => onPage(pg.page - 1) }),
      h('span', { class: 'num pager-page' }, `${pg.page} / ${pg.pages}`),
      btn('', { icon: 'chevron-right', small: true, title: t('common.next'), disabled: pg.page >= pg.pages, onClick: () => onPage(pg.page + 1) })));
}

export function tabs(items, active, opts = {}) {
  // items: [{id, label, href?, count?, onClick?}]
  const el = h('div', { class: 'tabs', role: opts.href ? null : 'tablist', 'aria-label': opts.ariaLabel },
    items.map((i) => {
      const cls = `tab${i.id === active ? ' is-active' : ''}`;
      const kids = [i.label, i.count !== undefined && i.count !== null ? h('span', { class: `tab-count num${i.alert ? ' is-alert' : ''}` }, i.count) : null];
      if (i.href) return h('a', { class: cls, href: i.href, 'aria-current': i.id === active ? 'page' : null }, kids);
      return h('button', { type: 'button', class: cls, role: 'tab', 'aria-selected': i.id === active ? 'true' : 'false', onclick: () => i.onClick && i.onClick(i.id) }, kids);
    }));
  return el;
}

export function progress(pct, tone = 'accent') {
  return h('div', { class: `bar bar-${tone}`, role: 'presentation' }, h('span', { style: { width: Math.max(0, Math.min(100, pct)) + '%' } }));
}

// Remaining-time bar for a certificate; 100% = 90 days or more.
export function daysBar(days, tone) {
  const pct = days === null || days === undefined ? 0 : Math.max(0, Math.min(100, (days / 90) * 100));
  return h('span', { class: `daysbar tone-${tone}`, 'aria-hidden': 'true' }, h('span', { style: { width: Math.max(days > 0 ? 4 : 0, pct) + '%' } }));
}

export function codeBlock(text, opts = {}) {
  return h('div', { class: 'codeblock' },
    h('div', { class: 'codeblock-tools' }, opts.label ? h('span', { class: 'muted' }, opts.label) : h('span'), h('span', { class: 'codeblock-btns' }, copyButton(text, { label: t('common.copy'), variant: 'ghost' }), opts.download || null)),
    h('pre', { tabindex: '0' }, h('code', null, text)));
}

// ---------- toasts ----------
let toastHost;
export function toast(message, tone = 'info', ms = 4500) {
  if (!toastHost) {
    toastHost = h('div', { class: 'toasts', 'aria-live': 'polite', 'aria-atomic': 'false' });
    document.body.appendChild(toastHost);
  }
  const el = h('div', { class: `toast toast-${tone}`, role: tone === 'bad' ? 'alert' : 'status' }, icon(tone === 'ok' ? 'check' : tone === 'bad' ? 'alert' : 'info'), h('span', null, message),
    h('button', { type: 'button', class: 'toast-x', 'aria-label': t('common.close'), onclick: () => el.remove() }, icon('x', { size: 12 })));
  toastHost.appendChild(el);
  if (tone === 'ok') window.dispatchEvent(new Event('cr:saved'));
  if (ms) setTimeout(() => el.remove(), ms);
  return el;
}

export function toastError(e) { toast(e && e.status === 0 ? t('error.network') : (e && e.message) || t('error.unknown'), 'bad', 8000); }

// ---------- modal ----------
const modalStack = [];
const FOCUSABLE = 'a[href],button:not([disabled]),input:not([disabled]):not([type=hidden]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])';

function syncInert() {
  const app = document.getElementById('app');
  if (app) app.inert = modalStack.length > 0;
  modalStack.forEach((m, i) => { m.overlay.inert = i !== modalStack.length - 1; });
}

export function modal(opts) {
  const { title, body, actions = [], size = 'md', onClose, closable = true, subtitle } = opts;
  const prev = document.activeElement;
  const titleId = nextId('mt');
  const closeBtn = closable ? h('button', { type: 'button', class: 'modal-x', 'aria-label': t('common.close'), onclick: () => api.close() }, icon('x')) : null;
  const footer = h('div', { class: 'modal-foot' });
  const dialog = h('div', { class: `modal modal-${size}`, role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': titleId, tabindex: '-1' },
    h('div', { class: 'modal-head' }, h('div', null, h('h2', { id: titleId }, title), subtitle ? h('p', { class: 'muted modal-sub' }, subtitle) : null), closeBtn),
    h('div', { class: 'modal-body' }, body), footer);
  const overlay = h('div', { class: 'overlay' }, dialog);
  const api = {
    el: dialog, overlay, footer,
    setActions(list) { footer.replaceChildren(...list); footer.hidden = list.length === 0; },
    close(result) {
      const i = modalStack.findIndex((m) => m.overlay === overlay);
      if (i < 0) return;
      modalStack.splice(i, 1);
      overlay.remove();
      document.removeEventListener('keydown', onKey, true);
      syncInert();
      if (prev && prev.focus && document.contains(prev)) prev.focus();
      if (onClose) onClose(result);
    },
  };
  const onKey = (e) => {
    if (modalStack[modalStack.length - 1] !== api.entry) return;
    if (e.key === 'Escape' && closable) { e.stopPropagation(); e.preventDefault(); api.close(); return; }
    if (e.key !== 'Tab') return;
    const f = [...dialog.querySelectorAll(FOCUSABLE)].filter((x) => x.offsetParent !== null || x === document.activeElement);
    if (!f.length) { e.preventDefault(); return; }
    const first = f[0]; const last = f[f.length - 1];
    if (e.shiftKey && (document.activeElement === first || document.activeElement === dialog)) { e.preventDefault(); last.focus(); } else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  };
  api.entry = { overlay };
  overlay.addEventListener('mousedown', (e) => { if (e.target === overlay && closable) api.close(); });
  document.body.appendChild(overlay);
  modalStack.push(api.entry);
  document.addEventListener('keydown', onKey, true);
  syncInert();
  api.setActions(actions);
  const auto = dialog.querySelector('[autofocus]') || dialog.querySelector('.modal-body input:not([type=checkbox]):not([type=radio]), .modal-body textarea, .modal-body select') || dialog.querySelector('.modal-foot .btn-primary, .modal-foot .btn-danger') || dialog;
  setTimeout(() => auto.focus(), 0);
  return api;
}

export function confirmDialog({ title, message, confirmLabel, cancelLabel, danger, body }) {
  return new Promise((resolve) => {
    let done = false;
    const finish = (v) => { if (done) return; done = true; m.close(); resolve(v); };
    const m = modal({
      title, size: 'sm', body: h('div', null, message ? h('p', { class: 'confirm-text' }, message) : null, body || null), onClose: () => { if (!done) { done = true; resolve(false); } },
      actions: [btn(cancelLabel || t('common.cancel'), { onClick: () => finish(false) }), btn(confirmLabel || t('common.confirm'), { variant: danger ? 'danger' : 'primary', onClick: () => finish(true) })],
    });
  });
}

// Modal with a form body; `submit` is async and may throw; the modal stays open on error and shows it.
export function formModal({ title, subtitle, body, submitLabel, size = 'md', submit, danger, extraActions = [], onDone, validate }) {
  const errBox = h('div', { class: 'form-error', role: 'alert', hidden: true });
  const wrapper = h('form', { class: 'form', novalidate: true, onsubmit: (e) => { e.preventDefault(); go(); } }, errBox, body, h('button', { type: 'submit', hidden: true, tabindex: '-1' }));
  const sbtn = btn(submitLabel || t('common.save'), { variant: danger ? 'danger' : 'primary', onClick: () => go() });
  const m = modal({ title, subtitle, size, body: wrapper, actions: [...extraActions, btn(t('common.cancel'), { onClick: () => m.close() }), sbtn] });
  m.showError = (msg) => { errBox.hidden = !msg; errBox.textContent = msg || ''; if (msg) errBox.scrollIntoView({ block: 'nearest' }); };
  async function go() {
    if (sbtn.disabled) return;
    m.showError('');
    if (validate && !validate()) return;
    sbtn.disabled = true; sbtn.classList.add('is-busy');
    try {
      const res = await submit();
      if (res === false) return;
      m.close();
      if (onDone) onDone(res);
    } catch (e) {
      m.showError(e && e.message ? e.message : t('error.unknown'));
      if (e && e.details && e.details.length) m.fieldErrors && m.fieldErrors(e.details);
    } finally { sbtn.disabled = false; sbtn.classList.remove('is-busy'); }
  }
  return m;
}

// ---------- dropdown menu ----------
let openMenu = null;
export function dropdown(trigger, items, opts = {}) {
  // items: function returning [{label, href?, onClick?, icon?, divider?, heading?, active?}] or array
  const panel = h('div', { class: `menu-panel${opts.align === 'right' ? ' align-right' : ''}`, role: 'menu', hidden: true });
  const wrap = h('div', { class: 'menu' }, trigger, panel);
  trigger.setAttribute('aria-haspopup', 'menu');
  trigger.setAttribute('aria-expanded', 'false');
  const close = (focus) => {
    panel.hidden = true; trigger.setAttribute('aria-expanded', 'false');
    document.removeEventListener('mousedown', outside, true);
    if (openMenu === close) openMenu = null;
    if (focus) trigger.focus();
  };
  const outside = (e) => { if (!wrap.contains(e.target)) close(false); };
  const build = () => {
    const list = typeof items === 'function' ? items() : items;
    panel.replaceChildren(...list.map((i) => {
      if (i.divider) return h('div', { class: 'menu-sep', role: 'separator' });
      if (i.heading) return h('div', { class: 'menu-heading' }, i.heading);
      const kids = [i.icon ? icon(i.icon) : null, h('span', { class: 'menu-label' }, i.label), i.active ? icon('check', { size: 14 }) : null];
      if (i.href) return h('a', { class: `menu-item${i.active ? ' is-active' : ''}`, role: 'menuitem', href: i.href, tabindex: '-1', onclick: () => close(false) }, kids);
      return h('button', { type: 'button', class: `menu-item${i.active ? ' is-active' : ''}`, role: 'menuitem', tabindex: '-1', onclick: () => { close(false); i.onClick && i.onClick(); } }, kids);
    }));
  };
  const open = () => {
    if (openMenu) openMenu(false);
    build();
    panel.hidden = false; trigger.setAttribute('aria-expanded', 'true');
    openMenu = close;
    document.addEventListener('mousedown', outside, true);
    const first = panel.querySelector('.menu-item'); if (first) first.focus();
  };
  trigger.addEventListener('click', () => (panel.hidden ? open() : close(true)));
  trigger.addEventListener('keydown', (e) => { if (e.key === 'ArrowDown') { e.preventDefault(); if (panel.hidden) open(); } });
  panel.addEventListener('keydown', (e) => {
    const els = [...panel.querySelectorAll('.menu-item')];
    const i = els.indexOf(document.activeElement);
    if (e.key === 'ArrowDown') { e.preventDefault(); els[(i + 1) % els.length].focus(); } else if (e.key === 'ArrowUp') { e.preventDefault(); els[(i - 1 + els.length) % els.length].focus(); } else if (e.key === 'Home') { e.preventDefault(); els[0].focus(); } else if (e.key === 'End') { e.preventDefault(); els[els.length - 1].focus(); } else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(true); } else if (e.key === 'Tab') close(false);
  });
  wrap.close = close;
  return wrap;
}

export function debounce(fn, ms = 300) {
  let tm;
  const d = (...a) => { clearTimeout(tm); tm = setTimeout(() => fn(...a), ms); };
  d.cancel = () => clearTimeout(tm);
  return d;
}

export function setTitle(text) { document.title = text ? `${text} - CertRotate` : 'CertRotate'; }

// ---------- system / non-system certificate scope ----------
// Values: 'all' (default), 'user' (non-system) and 'system'. The choice is remembered per browser and lives in the
// URL hash query as `sys=user|system` (absent = all), so filtered views are linkable.
const SCOPE_STORE = 'cr.scope';
const SCOPES = ['all', 'user', 'system'];

export function scopeValue(query) {
  const fromUrl = query && query.sys;
  if (SCOPES.includes(fromUrl)) return fromUrl;
  try { const s = localStorage.getItem(SCOPE_STORE); if (SCOPES.includes(s)) return s; } catch (e) { /* storage unavailable */ }
  return 'all';
}
export function rememberScope(v) { try { localStorage.setItem(SCOPE_STORE, v); } catch (e) { /* storage unavailable */ } }
export const scopeQuery = (v) => (v && v !== 'all' ? v : '');
export const inScope = (rec, v) => v === 'user' ? !rec.system : v === 'system' ? !!rec.system : true;
export const scopeCounts = (items) => { const system = items.filter((r) => r.system).length; return { all: items.length, user: items.length - system, system }; };

// Button-like filter. Default is a single toggle ("Non-system (42)", aria-pressed); `three: true` renders a
// segmented control (All / Non-system / System) for pages where viewing only the system ones is useful as well.
export function scopeFilter({ value = 'all', counts = {}, onChange, three = false } = {}) {
  const wrap = h('div', { class: `scope-filter${three ? ' scope-three' : ''}`, role: 'group', 'aria-label': t('scope.label') });
  let cur = value; let cnt = counts;
  const lbl = (k) => `${t('scope.' + k)}${cnt[k] !== undefined ? ` (${cnt[k]})` : ''}`;
  const set = (v) => {
    cur = v; rememberScope(v); draw();
    const again = wrap.querySelector(three ? `[data-scope="${v}"]` : '.scope-btn'); if (again) again.focus(); // keep keyboard focus after the redraw
    onChange && onChange(v);
  };
  function draw() {
    if (three) {
      wrap.replaceChildren(h('div', { class: 'segmented' }, ...SCOPES.map((k) => h('button', { type: 'button', class: `scope-btn${cur === k ? ' is-active' : ''}`, 'data-scope': k, 'aria-pressed': cur === k ? 'true' : 'false', title: t('scope.hint_' + k), onclick: () => set(k) }, lbl(k)))));
    } else {
      const on = cur === 'user';
      wrap.replaceChildren(h('button', { type: 'button', class: `scope-btn scope-toggle${on ? ' is-on' : ''}`, 'data-scope': 'user', 'aria-pressed': on ? 'true' : 'false', title: t('scope.hint_user'), onclick: () => set(on ? 'all' : 'user') },
        icon(on ? 'check' : 'filter', { size: 14 }), lbl('user')));
    }
  }
  draw();
  wrap.update = (v, c) => { if (v !== undefined) cur = v; if (c) cnt = c; draw(); };
  return wrap;
}

export function systemBadge(rec) {
  if (!rec || !rec.system) return null;
  const why = t('scope.reason_' + (rec.system_reason || 'namespace'));
  return h('span', { class: 'badge badge-mute badge-system', title: why }, t('scope.system_badge'), h('span', { class: 'sr-only' }, ` (${why})`));
}

// ---------- unsaved-changes guard ----------
// A page calls guardForm(container) once; edits mark it dirty, a success toast (saved) clears it.
// Leaving through an in-app link asks first; closing or reloading the tab triggers the browser prompt.
let dirtyScope = null;
export function guardForm(container) {
  const dirty = { on: false };
  const mark = (e) => { if (e.target.closest && e.target.closest('[data-no-guard]')) return; dirty.on = true; };
  const clean = () => { dirty.on = false; };
  const onClick = async (e) => {
    if (!dirty.on || e.defaultPrevented) return;
    const a = e.target.closest && e.target.closest('a[href^="#/"]');
    if (!a || e.ctrlKey || e.metaKey || e.shiftKey) return;
    e.preventDefault(); e.stopImmediatePropagation();
    const target = a.getAttribute('href');
    if (await confirmDialog({ title: t('dirty.title'), message: t('dirty.text'), confirmLabel: t('dirty.leave'), cancelLabel: t('dirty.stay'), danger: true })) { dirty.on = false; location.hash = target; }
  };
  const onUnload = (e) => { if (dirty.on) { e.preventDefault(); e.returnValue = ''; } };
  container.addEventListener('input', mark); container.addEventListener('change', mark);
  window.addEventListener('cr:saved', clean);
  document.addEventListener('click', onClick, true);
  window.addEventListener('beforeunload', onUnload);
  dirtyScope = dirty;
  return () => {
    container.removeEventListener('input', mark); container.removeEventListener('change', mark);
    window.removeEventListener('cr:saved', clean); document.removeEventListener('click', onClick, true);
    window.removeEventListener('beforeunload', onUnload);
    if (dirtyScope === dirty) dirtyScope = null;
  };
}

// Removable chips for the active filters of a list: [{key, label}] -> row; onRemove(key) is called on click.
export function filterChips(items, onRemove) {
  if (!items.length) return null;
  return h('div', { class: 'chips-row', role: 'group', 'aria-label': t('chips.active') }, items.map((i) => h('span', { class: 'chip-x' }, i.label,
    h('button', { type: 'button', 'aria-label': `${t('chips.clear')}: ${i.label}`, onclick: () => onRemove(i.key) }, icon('x', { size: 12 })))));
}
