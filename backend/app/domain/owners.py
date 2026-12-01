"""Owner parsing for certificate objects: annotation/label values to a safe list of e-mail addresses and a team."""
import re

OWNER_KEY = "certrotate.io/owner"
TEAM_KEY = "certrotate.io/owner-team"
MAX_OWNERS = 10
# Deliberately stricter than RFC 5322: no quotes, no comments, no display names, no whitespace or control characters.
_EMAIL = re.compile(r"^[A-Za-z0-9._%+\-]{1,64}@(?:[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,24}$")
_TEAM = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\- ]{0,62}$")


def valid_email(value):
    return isinstance(value, str) and len(value) <= 254 and bool(_EMAIL.match(value))


def parse_emails(value):
    """'a@x.com, b@y.org; junk' -> ['a@x.com', 'b@y.org'] (invalid entries and duplicates dropped, order kept)."""
    out = []
    if re.search(r"[\x00-\x1f\x7f]", str(value or "")):  # CR/LF or other control characters: refuse the whole value
        return out
    for part in re.split(r"[,;\s]+", str(value or "")):
        part = part.strip()
        if part and valid_email(part) and part.lower() not in (x.lower() for x in out):
            out.append(part)
    return out[:MAX_OWNERS]


def clean_team(value):
    v = str(value or "").strip()
    return v if _TEAM.match(v) else ""


def from_meta(*sources):
    """Each source is (annotations, labels); the first source that yields a value wins per field."""
    emails, team = [], ""
    for ann, labels in sources:
        ann, labels = ann or {}, labels or {}
        if not emails:
            emails = parse_emails(ann.get(OWNER_KEY)) or parse_emails(labels.get(OWNER_KEY))
        if not team:
            team = clean_team(ann.get(TEAM_KEY) or labels.get(TEAM_KEY))
    return emails, team
