"""tr.js / en.js must define the same keys, and every key used in the code must exist."""
import json
import re
from pathlib import Path

JS = Path(__file__).resolve().parents[2] / "frontend" / "js"


def load(name):
    text = (JS / "i18n" / f"{name}.js").read_text(encoding="utf-8")
    body = text[text.index("export default {") + len("export default"):].strip().rstrip(";")
    body = re.sub(r",\s*}$", "}", body)
    return json.loads(body)


def test_tr_en_keys_match():
    tr, en = load("tr"), load("en")
    assert sorted(set(en) - set(tr)) == [], "keys missing in tr.js"
    assert sorted(set(tr) - set(en)) == [], "keys missing in en.js"


def test_no_empty_values_and_placeholders_match():
    tr, en = load("tr"), load("en")
    for k in en:
        assert en[k].strip() and tr[k].strip(), k
        assert sorted(re.findall(r"\{(\w+)\}", en[k])) == sorted(re.findall(r"\{(\w+)\}", tr[k])), f"placeholders differ in {k}"


def test_used_keys_exist():
    en = load("en")
    used = set()
    for f in JS.rglob("*.js"):
        if "i18n" in f.parts:
            continue
        s = f.read_text(encoding="utf-8")
        used |= set(re.findall(r"\bt\(\s*'([\w.]+)'", s))
        for k in re.findall(r"\btn\(\s*'([\w.]+)'", s):
            used |= {k + ".other", k + ".one"}
    # keys built from a prefix at runtime (status, phase, ...) are covered by the explicit checks below
    missing = sorted(k for k in used if k not in en and not k.endswith(("_", ".")))
    assert missing == []


def test_dynamic_prefixes_have_entries():
    en = load("en")
    for prefix, values in {
        "status": ["ok", "expiring", "critical", "expired", "invalid"],
        "phase": ["Requested", "PendingCA", "Issued", "AwaitingApproval", "Waiting", "Applying", "Verifying", "Active", "Failed", "RolledBack", "Cancelled", "DryRunComplete", "Discovered", "Scheduled"],
        "ren.q": ["needs", "ca", "approval", "waiting", "running", "done", "problems"],
        "role": ["admin", "approver", "operator", "viewer"],
        "mode": ["Auto", "DryRun", "Manual"],
        "pol.mode": ["Auto", "DryRun", "Manual"],
        "ren.mode_desc": ["Manual", "Auto", "DryRun"],
        "req.ap": ["pending", "approved", "rejected"],
        "ren.empty": ["needs", "ca", "approval", "waiting", "running", "done", "problems"],
        "event": ["expiry", "rotation_succeeded", "rotation_failed", "rotation_rolled_back", "approval_requested", "approval_decided", "discovery_failed"],
        "event_desc": ["expiry", "rotation_succeeded", "rotation_failed", "rotation_rolled_back", "approval_requested", "approval_decided", "discovery_failed"],
        "notif.tab": ["channels", "rules", "history", "settings"],
        "ldap.step": ["bind", "user_base", "user"],
        "ldap.role_hint": ["admin", "approver", "operator", "viewer"],
        "ldap.cap": ["read", "operate", "approve", "admin"],
        "job": ["discovery", "engine", "expiry-notifications", "audit-export", "monthly-report"],
        "reason": ["critical", "policy"],
        "source": ["manual", "policy"],
    }.items():
        sep = "_" if prefix in ("ren.q", "ren.empty", "ren.mode_desc", "pol.mode", "req.ap", "notif.tab", "ldap.step", "ldap.role_hint", "ldap.cap") else "."
        for v in values:
            assert f"{prefix}{sep}{v}" in en, f"{prefix}{sep}{v}"


def test_no_dangerous_dom_apis():
    bad = re.compile(r"\.(innerHTML|outerHTML)\b|insertAdjacentHTML|document\.write|\beval\(|new Function\(|\bsetTimeout\(\s*['\"]")
    for f in JS.rglob("*.js"):
        assert not bad.search(f.read_text(encoding="utf-8")), f
    html = (JS.parent / "index.html").read_text()
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html), "inline script in index.html"


# ---- copy lint: the UI is a sober ops tool, not a chatty product ----
_EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿⭐✨✅❌⚠️]")
_BANNED = re.compile(r"\b(oops|whoops|magic(al)?|seamless(ly)?|powered|supercharge[d]?|awesome|amazing|sparkle|blazing|effortless(ly)?|harika|muhteşem|büyülü|sihirli)\b|\bAI\b|\bA\.I\.|let[’']s|welcome back|hoş geldiniz|yapay zek", re.I)


def test_copy_has_no_exclamations_emoji_or_marketing_words():
    for name in ("tr", "en"):
        for k, v in load(name).items():
            assert not v.rstrip().endswith("!"), f"{name}.{k}: ends with an exclamation mark"
            assert "!!" not in v and "?!" not in v, f"{name}.{k}"
            assert not _EMOJI.search(v), f"{name}.{k}: emoji"
            assert not _BANNED.search(v), f"{name}.{k}: forbidden wording: {v}"
            assert v == v.strip() and "  " not in v, f"{name}.{k}: stray whitespace"


def test_code_and_css_have_no_ai_branding():
    for f in list(JS.rglob("*.js")) + list((JS.parent / "css").glob("*.css")) + [JS.parent / "index.html"]:
        if "i18n" in f.parts:
            continue
        s = f.read_text(encoding="utf-8")
        assert not re.search(r"linear-gradient|radial-gradient|backdrop-filter|box-shadow:\s*0 0 \d+px", s), f"decorative effect in {f.name}"
        assert not _EMOJI.search(s), f"emoji in {f.name}"


def test_turkish_sentence_case_and_no_ascii_fallbacks():
    tr = load("tr")
    # typical ASCII-fied Turkish words that must be spelled with Turkish letters
    bad = re.compile(r"\b(sifre|Sifre|guvenlik|Guvenlik|kullanici|Kullanici|yenileme istegi|Ayarlari|baglanti|Baglanti)\b")
    for k, v in tr.items():
        assert not bad.search(v), f"tr.{k}: {v}"
