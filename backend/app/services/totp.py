"""RFC 6238 time-based one-time passwords (HMAC-SHA1, 6 digits, 30 s) with replay protection and hashed recovery codes.
Secrets are sealed with the application's Fernet key before they reach the database."""
import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

SOURCES = ("local", "ldap")  # accounts CertRotate authenticates itself; OIDC users get their second factor from the identity provider
STEP = 30
DIGITS = 6
WINDOW = 1          # accept the previous and the next step: +-30 s of clock skew
RECOVERY_COUNT = 10
_PBKDF_ROUNDS = 50_000


def new_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _key(secret):
    s = secret.replace(" ", "").upper()
    return base64.b32decode(s + "=" * (-len(s) % 8))


def code_at(secret, step, digits=DIGITS):
    mac = hmac.new(_key(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    off = mac[-1] & 0x0F
    n = (struct.unpack(">I", mac[off:off + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return str(n).zfill(digits)


def verify(secret, code, now=None, window=WINDOW, last_step=0):
    """The matched time step, or None. A step that is not newer than `last_step` is a replay and is refused."""
    code = "".join(ch for ch in str(code or "") if ch.isdigit())
    if len(code) != DIGITS:
        return None
    cur = int((time.time() if now is None else now) // STEP)
    hit = None
    for step in range(cur - window, cur + window + 1):
        if hmac.compare_digest(code_at(secret, step), code):   # no early exit: constant work for every candidate
            hit = step
    if hit is None or hit <= last_step:
        return None
    return hit


def otpauth_uri(secret, account, issuer="CertRotate"):
    return f"otpauth://totp/{quote(issuer)}:{quote(account)}?secret={secret}&issuer={quote(issuer)}&algorithm=SHA1&digits={DIGITS}&period={STEP}"


def _norm_recovery(code):
    return "".join(ch for ch in str(code or "").lower() if ch.isalnum())


def _hash_recovery(code, salt=None):
    salt = salt or secrets.token_bytes(12)
    h = hashlib.pbkdf2_hmac("sha256", _norm_recovery(code).encode(), salt, _PBKDF_ROUNDS)
    return base64.b64encode(salt).decode() + "$" + base64.b64encode(h).decode()


def _check_recovery(code, stored):
    salt, _, _ = stored.partition("$")
    return hmac.compare_digest(_hash_recovery(code, base64.b64decode(salt)), stored)


def new_recovery_codes(n=RECOVERY_COUNT):
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"  # no look-alike characters
    codes = ["".join(secrets.choice(alphabet) for _ in range(10)) for _ in range(n)]
    return [c[:5] + "-" + c[5:] for c in codes]


class TotpStore:
    def __init__(self, repo):
        self.repo = repo

    @staticmethod
    def key(source, username):
        return f"totp:{source}:{username}"

    def _load(self, source, username):
        d = self.repo.kv_get(self.key(source, username))
        if not d:
            return None
        d = dict(d)
        d["secret"] = self.repo.box.open(d["secret"])
        return d

    def _save(self, source, username, d):
        d = dict(d)
        d["secret"] = self.repo.box.seal(d["secret"])
        self.repo.kv_set(self.key(source, username), d)

    def status(self, source, username):
        d = self._load(source, username)
        return {"enabled": bool(d and d.get("enabled")), "pending": bool(d and not d.get("enabled")), "recovery_remaining": len(d.get("recovery", [])) if d and d.get("enabled") else 0}

    def enabled(self, source, username):
        d = self.repo.kv_get(self.key(source, username))
        return bool(d and d.get("enabled"))

    def begin(self, source, username):
        d = self._load(source, username)
        if d and d.get("enabled"):
            raise ValueError("already enabled")
        secret = new_secret()
        self._save(source, username, {"secret": secret, "enabled": False, "last_step": 0, "recovery": [], "created_at": time.time()})
        return secret

    def confirm(self, source, username, code, now=None):
        d = self._load(source, username)
        if not d or d.get("enabled"):
            return None
        step = verify(d["secret"], code, now)
        if step is None:
            return None
        codes = new_recovery_codes()
        d.update(enabled=True, last_step=step, recovery=[_hash_recovery(c) for c in codes], confirmed_at=time.time())
        self._save(source, username, d)
        return codes

    def check(self, source, username, code, now=None):
        """True for a valid, unused TOTP code or recovery code. Either is consumed (TOTP step / recovery entry)."""
        with self.repo.db.tx("totp"):
            d = self._load(source, username)
            if not d or not d.get("enabled"):
                return False
            step = verify(d["secret"], code, now, last_step=d.get("last_step", 0))
            if step is not None:
                d["last_step"] = step
                self._save(source, username, d)
                return True
            norm = _norm_recovery(code)
            if len(norm) == 10:
                for i, h in enumerate(d.get("recovery", [])):
                    if _check_recovery(code, h):
                        d["recovery"] = d["recovery"][:i] + d["recovery"][i + 1:]
                        self._save(source, username, d)
                        return True
        return False

    def regenerate(self, source, username):
        d = self._load(source, username)
        codes = new_recovery_codes()
        d["recovery"] = [_hash_recovery(c) for c in codes]
        self._save(source, username, d)
        return codes

    def secret_of(self, source, username):
        d = self._load(source, username)
        return d["secret"] if d else None

    def remove(self, source, username):
        self.repo.kv_delete(self.key(source, username))
