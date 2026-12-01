import os

from cryptography.fernet import Fernet, InvalidToken

PREFIX = "enc:"


class SecretBox:
    def __init__(self, data_dir, key=None):
        key = key or os.environ.get("CERTROTATE_SECRET_KEY")
        if not key:
            path = os.path.join(data_dir, "secret.key")
            if os.path.exists(path):
                key = open(path).read().strip()
            else:
                key = Fernet.generate_key().decode()
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "w") as f:
                    f.write(key)
        self._key = key.encode() if isinstance(key, str) else key
        self.fernet = Fernet(self._key)

    def mac_key(self, purpose):
        """Purpose-bound key for HMAC signatures (never the encryption key itself)."""
        import hashlib
        import hmac
        return hmac.new(self._key, b"certrotate:" + purpose.encode(), hashlib.sha256).digest()

    def seal(self, value):
        if value in (None, ""):
            return value
        if isinstance(value, str) and value.startswith(PREFIX):
            return value
        return PREFIX + self.fernet.encrypt(str(value).encode()).decode()

    def open(self, value):
        if not isinstance(value, str) or not value.startswith(PREFIX):
            return value
        try:
            return self.fernet.decrypt(value[len(PREFIX):].encode()).decode()
        except InvalidToken:
            raise ValueError("stored secret cannot be decrypted with the configured key")
