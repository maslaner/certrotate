import json
import re
import smtplib
import ssl
from datetime import datetime, UTC
from email.message import EmailMessage
from zoneinfo import ZoneInfo

from . import templating as T
from ..infra.http import Deadline
from ..domain.owners import valid_email
from . import annotations

EVENTS = T.EVENTS
TEXT = T.BODY
OWNER_EVENTS = ("expiry", "rotation_succeeded", "rotation_failed", "rotation_rolled_back")
URGENT = ("rotation_failed", "rotation_rolled_back")
DEFAULT_THRESHOLDS = (30, 14, 7, 1)
SMTP_DEADLINE = 60  # seconds, whole mail dialogue


class NotifyError(Exception):
    pass


def render(event, lang, ctx, template=None):
    """Legacy helper: safe `{placeholder}` substitution (no attribute access, no format specs)."""
    base = template or TEXT.get(lang, TEXT["en"]).get(event, event)
    try:
        T.check(base, T.BODY_MAX * 2)
    except T.TemplateError:
        base = TEXT.get(lang, TEXT["en"]).get(event, event)
    return T.render(base, {**ctx, "event": event})


class Notifier:
    def __init__(self, repo, counters=None, http=None, smtp_factory=None, base_url=""):
        self.repo, self.counters, self.http, self.smtp_factory, self.base_url = repo, counters, http, smtp_factory, base_url

    def settings(self):
        st = self.repo.kv_get("notify_settings", None) or {}
        return {"lang": "tr", "thresholds": list(DEFAULT_THRESHOLDS), **st, "templates": T.normalize(st.get("templates")), "notify_owners": bool(st.get("notify_owners", False)),
                "owner_lang": st.get("owner_lang") or "", "owner_email_channel": st.get("owner_email_channel") or ""}

    def channels(self):
        return self.repo.entity_list("channel")

    def rules(self):
        return self.repo.entity_list("rule")

    def _session(self):
        # Explicit timeout (10 s) and one retry for connect failures/429/503; the engine calls this synchronously.
        import requests
        from ..infra.http import RetrySession
        return RetrySession(self.http() if self.http else requests.Session(), retries=1, default_timeout=10)

    def deliver(self, channel, subject, text, link=None, subject_in_text=False):
        t = channel["type"]
        if t in ("slack", "teams", "webhook"):
            if t == "slack":
                payload = {"text": (f"*{subject}*\n" if subject_in_text else "") + text + (f"\n{link}" if link else "")}
            elif t == "teams":
                payload = {"@type": "MessageCard", "@context": "https://schema.org/extensions", "summary": subject, "text": text, "potentialAction": [{"@type": "OpenUri", "name": "Open", "targets": [{"os": "default", "uri": link}]}] if link else []}
            else:
                payload = {"subject": subject, "text": text, "link": link, "at": datetime.now(UTC).isoformat()}
            r = self._session().post(channel["url"], data=json.dumps(payload), headers={"Content-Type": "application/json"}, timeout=10)
            if r.status_code >= 300:
                raise NotifyError(f"HTTP {r.status_code}")
        elif t == "email":
            self._mail(channel, [x.strip() for x in channel.get("to", "").split(",") if x.strip()], subject, text + (f"\n\n{link}" if link else ""), html_body=T.html_part(text, link))
        else:
            raise NotifyError(f"unknown channel type {t}")

    def _mail(self, channel, recipients, subject, body, attachments=(), html_body=None):
        if not recipients:
            raise NotifyError("no recipients")
        if any(re.search(r"[\r\n]", x) for x in recipients):
            raise NotifyError("invalid recipient")
        msg = EmailMessage()
        msg["Subject"], msg["From"], msg["To"] = T.one_line(subject), channel.get("from") or "certrotate@localhost", ", ".join(recipients)
        msg.set_content(body)
        if html_body:
            msg.add_alternative(html_body, subtype="html")
        for name, data, mime in attachments:
            main, _, sub = mime.partition("/")
            msg.add_attachment(data, maintype=main, subtype=sub, filename=name)
        factory = self.smtp_factory or (lambda host, port: smtplib.SMTP_SSL(host, port, timeout=15, context=ssl.create_default_context()) if channel.get("security") == "ssl" else smtplib.SMTP(host, port, timeout=15))
        # smtplib's timeout is per socket operation; the dialogue as a whole gets a wall-clock deadline.
        with Deadline(SMTP_DEADLINE) as dl:
            try:
                with factory(channel["host"], int(channel.get("port", 25))) as s:
                    dl.register(getattr(s, "sock", None))
                    if channel.get("security") == "starttls":
                        s.starttls(context=ssl.create_default_context())
                        dl.register(getattr(s, "sock", None))
                    if channel.get("username"):
                        s.login(channel["username"], channel.get("password", ""))
                    s.send_message(msg)
            except Exception as e:
                if dl.fired.is_set():
                    raise NotifyError(f"mail server did not finish within {SMTP_DEADLINE} s (hard deadline)") from e
                raise

    def send_mail_with_attachment(self, channel, recipients, subject, body, attachments):
        self._mail(channel, recipients, subject, body, attachments)

    def _quiet(self, rule):
        q = rule.get("quiet_hours")
        if not q or not q.get("from") or not q.get("to"):
            return False
        now = datetime.now(ZoneInfo(q.get("timezone", "UTC"))).strftime("%H:%M")
        a, b = q["from"], q["to"]
        return (a <= now < b) if a <= b else (now >= a or now < b)

    def _rule_matches(self, rule, event, ctx):
        if not rule.get("enabled", True) or event not in rule.get("events", []):
            return False
        sc = rule.get("scope") or {}
        if sc.get("clusters") and ctx.get("cluster_id") not in sc["clusters"]:
            return False
        if sc.get("kinds") and ctx.get("kind") not in sc["kinds"]:
            return False
        if sc.get("owners") and ctx.get("owner") not in sc["owners"]:
            return False
        return True

    def emit(self, event, ctx, link=None, dedupe=None):
        st = self.settings()
        sent = 0
        by_id = {c["id"]: c for c in self.channels() if c.get("enabled", True)}
        targets, quiet = {}, False
        for rule in self.rules():
            if self._rule_matches(rule, event, ctx):
                if self._quiet(rule):
                    quiet = True
                    if event not in URGENT:
                        continue
                for cid in rule.get("channels", []):
                    if cid in by_id:
                        targets[cid] = rule.get("lang") or st.get("lang", "tr")
        if event == "expiry":
            owners = self.repo.kv_get("owner_routes", {}) or {}
            route = owners.get(ctx.get("owner"))
            if route and route in by_id:
                targets.setdefault(route, st.get("lang", "tr"))
        channels_done = bool(dedupe and self.repo.notif_seen(dedupe))
        if channels_done:
            targets = {}
        for cid, lang in targets.items():
            if self._send(by_id[cid], event, ctx, lang, link, st):
                sent += 1
        if dedupe and sent:
            self.repo.notif_mark(dedupe)
        return sent + self._emit_owners(event, ctx, link, dedupe, st, by_id, quiet)

    def _send(self, ch, event, ctx, lang, link, st, recipients=None, label=None):
        link = link or self.base_url or None
        subject, text = T.render_event(st.get("templates"), ch["type"], lang, event, {**ctx, "link": link or ""})
        name = label or ch["name"]
        try:
            if recipients is not None:
                self._mail(ch, recipients, subject, text + (f"\n\n{link}" if link else ""), html_body=T.html_part(text, link))
            else:
                custom = bool(T.has_custom_subject(st.get("templates"), ch["type"], lang, event))
                self.deliver(ch, subject, text, link, subject_in_text=custom)
            self.repo.notif_log(event, name, ch["type"], text, "sent")
            if self.counters:
                self.counters.notification(ch["type"], "sent")
            return True
        except Exception as e:
            self.repo.notif_log(event, name, ch["type"], text, "failed", str(e))
            if self.counters:
                self.counters.notification(ch["type"], "failed")
            return False

    def _emit_owners(self, event, ctx, link, dedupe, st, by_id, quiet):
        """Route to the certificate's owner (addresses from annotations, team mapping from Settings). Off unless enabled."""
        if not st.get("notify_owners") or event not in OWNER_EVENTS:
            return 0
        if quiet and event not in URGENT:
            return 0
        emails = [e for e in (ctx.get("owner_emails") or []) if valid_email(e)]
        team = ctx.get("owner_team") or ""
        route = ((self.repo.kv_get("team_routes", {}) or {}).get(team) or {}) if team else {}
        for e in route.get("emails") or []:
            if valid_email(e) and e.lower() not in (x.lower() for x in emails):
                emails.append(e)
        lang = st.get("owner_lang") or st.get("lang", "tr")
        base = dedupe or (f"{event}:{ctx.get('cluster_id', '')}:{ctx.get('kind', '')}:{ctx.get('ns', '')}:{ctx.get('name', '')}:{ctx.get('request')}" if ctx.get("request") else None)
        sent = 0
        mail_ch = by_id.get(st.get("owner_email_channel")) if st.get("owner_email_channel") else None
        mail_ch = mail_ch if mail_ch and mail_ch["type"] == "email" else next((c for c in by_id.values() if c["type"] == "email"), None)
        for addr in emails:
            key = f"owner:{base}:{addr.lower()}" if base else None
            if key and self.repo.notif_seen(key):
                continue
            if not mail_ch:
                self.repo.notif_log(event, f"owner:{addr}", "email", "", "failed", "no email channel configured")
                continue
            if self._send(mail_ch, event, ctx, lang, link, st, recipients=[addr], label=f"owner:{addr}"):
                sent += 1
                if key:
                    self.repo.notif_mark(key)
        cid = route.get("channel")
        if cid and cid in by_id:
            key = f"team:{base}:{team}:{cid}" if base else None
            if not (key and self.repo.notif_seen(key)) and self._send(by_id[cid], event, ctx, lang, link, st, label=f"team:{team}"):
                sent += 1
                if key:
                    self.repo.notif_mark(key)
        return sent

    def scan_expiry(self, manager):
        st = self.settings()
        thresholds = sorted({int(x) for x in st.get("thresholds", DEFAULT_THRESHOLDS)})
        n = 0
        for c in manager.active():
            notes = annotations.all_for(self.repo, c.id)
            for r in c.discovery.list():
                if r.get("days_left") is None or r.get("ignored"):
                    continue
                r = annotations.overlay(r, notes.get(r["id"]))
                hit = next((t for t in thresholds if r["days_left"] <= t), None)
                if hit is None:
                    continue
                ctx = {"cluster": c.name, "cluster_id": c.id, "kind": r["kind"], "ns": r["namespace"], "name": r["name"], "days": max(r["days_left"], 0), "owner": r["owner"], "serial": r["serial"],
                       "owner_emails": r.get("owner_emails") or [], "owner_team": r.get("owner_team") or ""}
                n += self.emit("expiry", ctx, dedupe=f"expiry:{c.id}:{r['id']}:{r['serial']}:{hit}")
        return n

    def test_channel(self, channel, lang="tr"):
        text = "CertRotate test bildirimi" if lang == "tr" else "CertRotate test notification"
        self.deliver(channel, "CertRotate test", text, self.base_url or None)
