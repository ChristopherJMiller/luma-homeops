"""One-time codes, in valkey.

A code is tied to the browser that asked for it: /code returns a random id, and
only that id together with the code signs in, so a code alone is useless. Six
digits are enough because the guessing is bounded: 5 tries per code, 10 codes a
day per address, so at most 50 guesses in a million a day. All counters are
atomic in valkey; several gunicorn workers share them.
"""

import hashlib
import hmac
import json
import re
import secrets

LIFETIME = 600  # seconds a code works for
TRIES = 5
PER_HOUR = 5  # codes per address
PER_DAY = 10
ALL_PER_DAY = 80  # Resend's free plan stops at 100

_ID = re.compile(r"[A-Za-z0-9_-]{32}")


class Codes:
    """Issue and redeem codes. `store` is a redis client, `key` a secret."""

    def __init__(self, store, key: str):
        self.store = store
        self.key = key.encode()

    def _mac(self, *parts: str) -> str:
        return hmac.new(self.key, "\0".join(parts).encode(), hashlib.sha256).hexdigest()

    def _count(self, name: str, ttl: int) -> int:
        """Add one to a counter that resets `ttl` seconds after its first use."""
        pipe = self.store.pipeline(transaction=True)
        pipe.set(name, 0, ex=ttl, nx=True)
        pipe.incr(name)
        return pipe.execute()[1]

    def _may_send(self, email: str) -> bool:
        who = self._mac("address", email)[:32]
        return (
            self._count(f"signin:hour:{who}", 3600) <= PER_HOUR
            and self._count(f"signin:day:{who}", 86400) <= PER_DAY
            and self._count("signin:day:all", 86400) <= ALL_PER_DAY
        )

    @staticmethod
    def new_id() -> str:
        """Return a request id. Also what an unlisted address gets."""
        return secrets.token_urlsafe(24)

    def issue(self, email: str) -> tuple[str, str | None]:
        """Return (id, code), with no code if this address has had too many."""
        request_id = self.new_id()
        if not self._may_send(email):
            return request_id, None
        code = f"{secrets.randbelow(1_000_000):06d}"
        value = json.dumps({"email": email, "mac": self._mac("code", request_id, code)})
        self.store.set(f"signin:code:{request_id}", value, ex=LIFETIME)
        return request_id, code

    def redeem(self, request_id, code) -> str | None:
        """Return the address a code was sent to, once, or None."""
        if not isinstance(request_id, str) or not _ID.fullmatch(request_id):
            return None
        if not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code):
            return None
        name = f"signin:code:{request_id}"
        value = self.store.get(name)
        if value is None:
            return None
        if self._count(f"signin:tries:{request_id}", LIFETIME) > TRIES:
            self.store.delete(name)
            return None
        pending = json.loads(value)
        if not hmac.compare_digest(pending["mac"], self._mac("code", request_id, code)):
            return None
        # The delete decides who won if two requests race with the right code.
        return pending["email"] if self.store.delete(name) == 1 else None
