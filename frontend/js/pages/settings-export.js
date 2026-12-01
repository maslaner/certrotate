import { h, panel, btn, busy, asyncView, skeleton, field, input, select, toggle, segmented, alertBox, badge, toast, toastError, dl } from '../ui.js';
import { t } from '../i18n.js';
import { api } from '../api.js';
import { timeEl } from '../format.js';
import { secretField, resultBox } from './_forms.js';

export default function mount(body) {
  const view = asyncView(body, async () => { const [cfg, rep, ch] = await Promise.all([api.get('/api/settings/audit-export'), api.get('/api/settings/report-schedule'), api.get('/api/notifications/channels')]); return { cfg, rep, ch }; }, ({ cfg, rep, ch }) => {
    const v = { syslog_enabled: !!cfg.syslog_enabled, syslog_host: cfg.syslog_host || '', syslog_port: cfg.syslog_port || 514, syslog_protocol: cfg.syslog_protocol || 'udp',
      s3_enabled: !!cfg.s3_enabled, s3_endpoint: cfg.s3_endpoint || '', s3_region: cfg.s3_region || '', s3_bucket: cfg.s3_bucket || '', access_key: '', secret_key: '',
      webhook_enabled: !!cfg.webhook_enabled, webhook_url: '' };
    const r = { ...rep };
    const res = h('div');
    const payload = () => { const p = { ...v }; ['access_key', 'secret_key', 'webhook_url'].forEach((k) => { if (!p[k]) delete p[k]; }); return p; };
    const st = cfg.status || {};
    const status = panel(t('exp.status'), dl([
      { label: t('exp.last_result'), value: st.ok === null || st.ok === undefined ? badge(t('sch.idle'), 'mute') : badge(st.ok ? t('sch.ok') : t('sch.failed'), st.ok ? 'ok' : 'bad') },
      { label: t('exp.last_seq'), value: String(st.last_seq || 0) },
      { label: t('exp.last_run'), value: st.last_run ? timeEl(st.last_run) : null },
      { label: t('exp.last_error'), value: st.error ? h('span', { class: 'tone-bad' }, st.error) : null },
    ]));
    const syslog = panel(t('exp.syslog'), h('div', { class: 'form' }, toggle(t('exp.enable'), { checked: v.syslog_enabled, onChange: (x) => { v.syslog_enabled = x; } }),
      h('div', { class: 'form-grid cols-3' }, field(t('exp.host'), input({ value: v.syslog_host, placeholder: 'siem.corp.local', onInput: (x) => { v.syslog_host = x; } })), field(t('exp.port'), input({ type: 'number', value: v.syslog_port, onInput: (x) => { v.syslog_port = Number(x) || 514; } })),
        field(t('exp.protocol'), select([{ value: 'udp', label: 'UDP' }, { value: 'tcp', label: 'TCP' }], { value: v.syslog_protocol, onChange: (x) => { v.syslog_protocol = x; }, ariaLabel: t('exp.protocol') })))));
    const s3 = panel(t('exp.s3'), h('div', { class: 'form' }, toggle(t('exp.enable'), { checked: v.s3_enabled, onChange: (x) => { v.s3_enabled = x; } }),
      h('div', { class: 'form-grid' }, field(t('exp.s3_endpoint'), input({ value: v.s3_endpoint, placeholder: 'https://minio.corp.local:9000', onInput: (x) => { v.s3_endpoint = x; } }), { optional: true, hint: t('exp.s3_endpoint_hint') }), field(t('exp.s3_region'), input({ value: v.s3_region, placeholder: 'us-east-1', onInput: (x) => { v.s3_region = x; } }), { optional: true }),
        field(t('exp.s3_bucket'), input({ value: v.s3_bucket, onInput: (x) => { v.s3_bucket = x; } })), h('span'), secretField(t('exp.access_key'), cfg.has_access_key, (x) => { v.access_key = x; }), secretField(t('exp.secret_key'), cfg.has_secret_key, (x) => { v.secret_key = x; }))));
    const wh = panel(t('exp.webhook'), h('div', { class: 'form' }, toggle(t('exp.enable'), { checked: v.webhook_enabled, onChange: (x) => { v.webhook_enabled = x; } }), secretField(t('exp.webhook_url'), cfg.has_webhook_url, (x) => { v.webhook_url = x; }, { placeholder: 'https://' })));
    const save = btn(t('common.save'), { variant: 'primary', icon: 'check', onClick: (e, b) => busy(b, async () => { try { await api.put('/api/settings/audit-export', payload()); toast(t('common.saved'), 'ok'); view.reload(true); } catch (x) { toastError(x); } }) });
    const test = btn(t('common.test'), { icon: 'send', onClick: (e, b) => busy(b, async () => { try { const x = await api.post('/api/settings/audit-export/test', payload()); res.replaceChildren(resultBox(x.ok === undefined ? { ok: !x.error, error: x.error } : x, t('exp.test_ok'))); } catch (x) { res.replaceChildren(resultBox({ ok: false, error: x.message })); } }) });
    const run = btn(t('exp.run_now'), { icon: 'play', onClick: (e, b) => busy(b, async () => { try { const x = await api.post('/api/settings/audit-export/run'); toast(t('exp.run_done', { n: x.exported !== undefined ? x.exported : (x.count !== undefined ? x.count : 0) }), 'ok'); view.reload(true); } catch (x) { toastError(x); } }) });
    const emailChannels = ch.filter((c) => c.type === 'email');
    const repSave = btn(t('common.save'), { icon: 'check', onClick: (e, b) => busy(b, async () => { try { await api.put('/api/settings/report-schedule', r); toast(t('common.saved'), 'ok'); } catch (x) { toastError(x); } }) });
    const report = panel(t('exp.report'), h('div', { class: 'form' }, h('p', { class: 'muted' }, t('exp.report_text')), toggle(t('exp.report_enable'), { checked: r.enabled, onChange: (x) => { r.enabled = x; } }),
      h('div', { class: 'form-grid' },
        field(t('exp.report_channel'), select([{ value: '', label: emailChannels.length ? t('notif.pick_channel') : t('exp.no_email') }, ...emailChannels.map((c) => ({ value: c.id, label: c.name }))], { value: r.channel_id || '', onChange: (x) => { r.channel_id = x; }, ariaLabel: t('exp.report_channel') })),
        field(t('exp.report_to'), input({ value: r.recipients || '', placeholder: 'pki@corp.test, ciso@corp.test', onInput: (x) => { r.recipients = x; } })),
        field(t('exp.report_day'), input({ type: 'number', min: 1, max: 28, value: r.day_of_month, onInput: (x) => { r.day_of_month = Number(x) || 1; } })),
        field(t('exp.report_hour'), input({ type: 'number', min: 0, max: 23, value: r.hour, onInput: (x) => { r.hour = Number(x) || 0; } })),
        field(t('exp.report_lang'), select([{ value: 'tr', label: 'Türkçe' }, { value: 'en', label: 'English' }], { value: r.lang || 'tr', onChange: (x) => { r.lang = x; }, ariaLabel: t('exp.report_lang') }))),
      h('div', { class: 'row' }, repSave)));
    return h('div', { class: 'stack narrow' }, status, syslog, s3, wh, h('div', { class: 'row' }, save, test, run), res, report);
  }, { skeleton: () => h('div', { class: 'stack narrow' }, panel(null, skeleton(4)), panel(null, skeleton(4))) });
  return () => view.destroy();
}
