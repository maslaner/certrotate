"""Notification message templates.

Only `{placeholder}` substitution from a fixed whitelist. There is no format-spec, no indexing and no attribute access,
so `{0.__class__}` or `{cert.__dict__}` are rejected when a template is saved and are never evaluated.
`{{` and `}}` produce literal braces."""
import html
import re

EVENTS = ("expiry", "rotation_succeeded", "rotation_failed", "rotation_rolled_back", "approval_requested", "approval_decided", "discovery_failed")
CHANNEL_TYPES = ("default", "slack", "teams", "webhook", "email")
LANGS = ("tr", "en")
PLACEHOLDERS = ("kind", "ns", "name", "cluster", "days", "owner", "owner_team", "serial", "detail", "request", "decision", "actor", "event", "link")
SUBJECT_MAX = 200
BODY_MAX = 2000
VALUE_MAX = 500

BODY = {
    "tr": {
        "expiry": "{kind} {ns}/{name} sertifikasının süresi {days} gün içinde doluyor ({cluster}, sahip: {owner}).",
        "rotation_succeeded": "{kind} {ns}/{name} sertifikası yenilendi ({cluster}). Yeni seri: {serial}.",
        "rotation_failed": "{kind} {ns}/{name} sertifikası yenilenemedi ({cluster}): {detail}",
        "rotation_rolled_back": "{kind} {ns}/{name} sertifikası doğrulanamadı, önceki sertifika geri yüklendi ({cluster}): {detail}",
        "approval_requested": "{kind} {ns}/{name} için yenileme onayı bekleniyor ({cluster}). Talep: {request}",
        "approval_decided": "{kind} {ns}/{name} yenileme talebi {decision} ({actor}).",
        "discovery_failed": "{cluster} kümesi taranamadı: {detail}",
    },
    "en": {
        "expiry": "{kind} {ns}/{name} expires in {days} days ({cluster}, owner: {owner}).",
        "rotation_succeeded": "{kind} {ns}/{name} was renewed ({cluster}). New serial: {serial}.",
        "rotation_failed": "{kind} {ns}/{name} could not be renewed ({cluster}): {detail}",
        "rotation_rolled_back": "{kind} {ns}/{name} failed verification and was rolled back ({cluster}): {detail}",
        "approval_requested": "Approval is needed to renew {kind} {ns}/{name} ({cluster}). Request: {request}",
        "approval_decided": "Renewal request for {kind} {ns}/{name} was {decision} by {actor}.",
        "discovery_failed": "Cluster {cluster} could not be scanned: {detail}",
    },
}
SUBJECT = {
    "tr": {
        "expiry": "CertRotate: {kind} {ns}/{name} süresi doluyor ({days} gün)",
        "rotation_succeeded": "CertRotate: {kind} {ns}/{name} yenilendi",
        "rotation_failed": "CertRotate: {kind} {ns}/{name} yenilenemedi",
        "rotation_rolled_back": "CertRotate: {kind} {ns}/{name} geri alındı",
        "approval_requested": "CertRotate: {kind} {ns}/{name} için onay bekleniyor",
        "approval_decided": "CertRotate: {kind} {ns}/{name} talebi {decision}",
        "discovery_failed": "CertRotate: {cluster} taranamadı",
    },
    "en": {
        "expiry": "CertRotate: {kind} {ns}/{name} expires in {days} days",
        "rotation_succeeded": "CertRotate: {kind} {ns}/{name} renewed",
        "rotation_failed": "CertRotate: {kind} {ns}/{name} renewal failed",
        "rotation_rolled_back": "CertRotate: {kind} {ns}/{name} rolled back",
        "approval_requested": "CertRotate: approval needed for {kind} {ns}/{name}",
        "approval_decided": "CertRotate: {kind} {ns}/{name} request {decision}",
        "discovery_failed": "CertRotate: {cluster} could not be scanned",
    },
}
SAMPLE = {"kind": "Route", "ns": "payments", "name": "payments-api", "cluster": "prod-1", "days": "7", "owner": "team-payments", "owner_team": "payments",
          "serial": "4F:2A:91:0C", "detail": "verification timed out", "request": "rq-1a2b3c", "decision": "approved", "actor": "ayse", "event": "expiry",
          "link": "https://certrotate.example.com/#/renewals/rq-1a2b3c"}

_TOKEN = re.compile(r"\{\{|\}\}|\{([^{}]*)\}|[{}]")


class TemplateError(ValueError):
    def __init__(self, code, **params):
        super().__init__(code + (": " + ", ".join(f"{k}={v}" for k, v in params.items()) if params else ""))
        self.code, self.params = code, params


def check(text, max_len):
    """Validate one template string; raises TemplateError. Returns the text unchanged."""
    if not isinstance(text, str):
        raise TemplateError("template.type")
    if len(text) > max_len:
        raise TemplateError("template.too_long", max=max_len)
    for m in _TOKEN.finditer(text):
        tok = m.group(0)
        if tok in ("{{", "}}"):
            continue
        if m.group(1) is None:
            raise TemplateError("template.brace", token=tok)
        if m.group(1) not in PLACEHOLDERS:
            raise TemplateError("template.unknown_placeholder", name=m.group(1)[:40])
    return text


def render(text, values):
    """Substitute whitelisted placeholders. Never raises on bad input: invalid text is returned unchanged."""
    vals = {k: ("" if values.get(k) is None else str(values.get(k)))[:VALUE_MAX] for k in PLACEHOLDERS}

    def sub(m):
        tok = m.group(0)
        if tok == "{{":
            return "{"
        if tok == "}}":
            return "}"
        name = m.group(1)
        return vals[name] if name in vals else tok
    return _TOKEN.sub(sub, text)


def one_line(text):
    return re.sub(r"[\r\n\t\x00-\x1f\x7f]+", " ", text).strip()[:SUBJECT_MAX]


def normalize(raw):
    """Stored settings -> {channel_type: {lang: {event: {"subject": str, "body": str}}}}.
    Also accepts the legacy shape {lang: {event: "body"}}."""
    out = {}
    for top, val in (raw or {}).items():
        if not isinstance(val, dict):
            continue
        if top in LANGS:  # legacy: applies to every channel type
            for ev, text in val.items():
                if isinstance(text, str) and ev in EVENTS:
                    out.setdefault("default", {}).setdefault(top, {}).setdefault(ev, {})["body"] = text
            continue
        if top not in CHANNEL_TYPES:
            continue
        for lang, evs in val.items():
            if lang not in LANGS or not isinstance(evs, dict):
                continue
            for ev, ent in evs.items():
                if ev not in EVENTS:
                    continue
                if isinstance(ent, str):
                    ent = {"body": ent}
                if isinstance(ent, dict):
                    clean = {k: ent[k] for k in ("subject", "body") if isinstance(ent.get(k), str) and ent[k].strip()}
                    if clean:
                        out.setdefault(top, {}).setdefault(lang, {})[ev] = clean
    return out


def validate(raw):
    """Strict validation for saving. Returns the normalized structure or raises TemplateError."""
    if raw is None or raw == {}:
        return {}
    if not isinstance(raw, dict):
        raise TemplateError("template.type")
    for top, val in raw.items():
        if top not in CHANNEL_TYPES and top not in LANGS:
            raise TemplateError("template.bad_channel", name=str(top)[:30])
        if not isinstance(val, dict):
            raise TemplateError("template.type")
    norm = normalize(raw)
    for ch, langs in norm.items():
        for lang, evs in langs.items():
            for ev, ent in evs.items():
                try:
                    if "subject" in ent:
                        check(ent["subject"], SUBJECT_MAX)
                    if "body" in ent:
                        check(ent["body"], BODY_MAX)
                except TemplateError as e:
                    raise TemplateError(e.code, channel=ch, lang=lang, event=ev, **e.params)
    return norm


def resolve(templates, channel_type, lang, event):
    lang = lang if lang in LANGS else "en"
    norm = normalize(templates)
    subject, body = SUBJECT[lang].get(event, event), BODY[lang].get(event, event)
    for ch in ("default", channel_type):  # channel-specific wins over default
        ent = ((norm.get(ch) or {}).get(lang) or {}).get(event) or {}
        for field, limit in (("subject", SUBJECT_MAX), ("body", BODY_MAX)):
            if field in ent:
                try:
                    check(ent[field], limit)  # a stored template that no longer validates falls back to the built-in text
                except TemplateError:
                    continue
                if field == "subject":
                    subject = ent[field]
                else:
                    body = ent[field]
    return subject, body


def render_event(templates, channel_type, lang, event, values):
    subject, body = resolve(templates, channel_type, lang, event)
    vals = {**values, "event": event}
    return one_line(render(subject, vals)), render(body, vals)


def html_part(body, link=None):
    """HTML alternative for e-mail. Everything is escaped; the link is only emitted for http(s) URLs."""
    esc = html.escape(body).replace("\n", "<br>\n")
    a = ""
    if link and re.match(r"^https?://", link):
        a = f'<p><a href="{html.escape(link, quote=True)}">{html.escape(link)}</a></p>'
    return f'<!doctype html><html><body><p style="font-family:sans-serif">{esc}</p>{a}</body></html>'


def has_custom_subject(templates, channel_type, lang, event):
    norm = normalize(templates)
    return any("subject" in (((norm.get(ch) or {}).get(lang) or {}).get(event) or {}) for ch in ("default", channel_type))
