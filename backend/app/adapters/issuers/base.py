import os
import re
import time
from dataclasses import dataclass
from typing import Callable, Protocol


class IssuerError(Exception):
    """`transient` marks failures of the CA side (5xx after retries, no answer); the engine retries those on later ticks."""

    def __init__(self, message="", transient=False):
        super().__init__(message)
        self.transient = transient


@dataclass
class PollResult:
    status: str
    chain_pem: str | None = None
    detail: str = ""


class IssuerAdapter(Protocol):
    type: str

    def ping(self) -> dict: ...
    def submit(self, csr_pem: str, hint: dict) -> str: ...
    def poll(self, request_id: str) -> PollResult: ...
    def revoke(self, serial: str) -> None: ...


@dataclass
class Context:
    repo: object
    data_dir: str
    http: Callable = None
    timeout: int = 0  # >0 overrides the per-call timeouts of the adapters (ISSUER_TIMEOUT_SECONDS)
    sleep: Callable = time.sleep
    retries: int = 2

    def session(self):
        from ...infra.http import RetrySession
        if self.http:
            raw = self.http()
        else:
            import requests
            raw = requests.Session()
        return RetrySession(raw, retries=self.retries, override_timeout=self.timeout or None, sleep=self.sleep)

    def check(self, response, what):
        """Raise a transient IssuerError for a 5xx/429 that survived the retries."""
        if response.status_code in (429, 500, 502, 503, 504):
            raise IssuerError(f"{what} is unavailable (HTTP {response.status_code})", transient=True)
        return response

    def write_pem(self, name, pem):
        d = os.path.join(self.data_dir, "ca")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, re.sub(r"[^A-Za-z0-9_.-]", "_", name))
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(pem)
        return path


def verify_arg(cfg, ctx, name):
    if cfg.get("verify_tls", True) is False:
        raise IssuerError("TLS verification cannot be disabled for issuers")
    return ctx.write_pem(f"{name}.pem", cfg["ca_pem"]) if cfg.get("ca_pem") else True


def pem_blocks(text):
    return re.findall(r"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", text, re.S)
