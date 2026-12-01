import { h, panel, asyncView, dl, skeleton, badge, table, btn, busy, toast, toastError } from '../ui.js';
import { t, label } from '../i18n.js';
import { api } from '../api.js';
import { duration, timeEl } from '../format.js';

export default function mount(body) {
  const view = asyncView(body, async () => { const [sys, sch, ret] = await Promise.all([api.get('/api/system'), api.get('/api/scheduler'), api.get('/api/audit/retention').catch(() => null)]); return { sys, sch, ret }; }, ({ sys, sch, ret }) => h('div', { class: 'stack narrow' },
    panel(t('sys.about'), dl([
      { label: t('sys.version'), value: sys.version, mono: true },
      { label: t('sys.uptime'), value: duration(sys.uptime_seconds * 1000) },
      { label: t('sys.database'), value: sys.database },
      { label: t('sys.auth_mode'), value: sys.auth_mode === 'ldap' ? 'LDAP' : t('sys.auth_local') },
      { label: t('sys.secrets'), value: sys.secret_storage === 'encrypted' ? badge(t('sys.encrypted'), 'ok') : sys.secret_storage },
      { label: t('sys.clusters'), value: sys.clusters },
    ])),
    ret ? panel(t('sys.audit_retention'), dl([
      { label: t('sys.audit_retention'), value: ret.enabled ? t('sys.ret_days', { n: ret.retention_days }) : t('sys.ret_keep_forever') },
      { label: t('sys.ret_dir'), value: ret.archive_dir, mono: true },
      { label: t('sys.ret_records'), value: String(ret.records) },
      { label: t('sys.ret_archived'), value: String(ret.archived_records) },
      { label: t('sys.ret_last'), value: ret.last_archive ? ret.last_archive : t('sys.ret_none'), mono: true },
    ])) : null,
    panel(t('sch.scheduler'), table({ ariaLabel: t('sch.scheduler'), rows: sch.jobs, rowKey: (j) => j.name, columns: [
      { key: 'name', label: t('common.name'), cls: 'col-main', render: (j) => label('job', j.name) },
      { key: 'interval', label: t('sys.interval'), render: (j) => duration(j.interval_seconds * 1000) },
      { key: 'last', label: t('sch.last_run'), render: (j) => (j.last_run ? timeEl(j.last_run) : t('common.never')) },
      { key: 'ok', label: t('common.status'), render: (j) => (j.last_error ? badge(t('sch.failed'), 'bad') : j.last_run ? badge(t('sch.ok'), 'ok') : badge(t('sch.idle'), 'mute')) },
      { key: 'next', label: t('sch.next_run'), render: (j) => (j.next_run ? timeEl(j.next_run) : '-') },
      { key: 'x', label: '', align: 'right', render: (j) => btn(t('sch.run_now'), { small: true, icon: 'play', onClick: (e, b) => busy(b, async () => { try { await api.post('/api/scheduler/' + encodeURIComponent(j.name) + '/run'); toast(t('sch.started'), 'ok'); setTimeout(() => view.reload(true), 1000); } catch (x) { toastError(x); } }) }) },
    ] }), { flush: true })));
  return () => view.destroy();
}
