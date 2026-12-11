# SPDX-License-Identifier: AGPL-3.0-or-later
"""Distinct askers of a query, and the /suggest rate limit, held in Valkey.

The typeahead offers a cached query to other people only after
``suggest_min_hits`` different clients searched that exact text. A repeat by
the same client (reload, back, paging) never counts twice. Each query has one
HyperLogLog under a hash of its text. Its members are HMAC tags of the client
address under a salt kept in Valkey, so Valkey holds neither the query nor an
address. Every client behind one address counts once: through the onion
service all visitors share the Tor pod's address and count as one client.

Without Valkey, or when Valkey fails, the count is 0, so cached queries are
never offered (fail closed).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import threading
import time
import typing as t

from .embed import normalize_query

log = logging.getLogger("xoxd_search.clients")

SALT_KEY = "xoxd:clients:salt:v1"
CLIENTS_PREFIX = "xoxd:clients:v1:"
RATE_PREFIX = "xoxd:suggest:rate:v1:"


def query_digest(query: str) -> str:
    return hashlib.sha256(normalize_query(query).lower().encode()).hexdigest()[:32]


class ClientCounter:
    def __init__(self, valkey: t.Any, ttl: int = 30 * 86400):
        self.valkey = valkey
        self.ttl = ttl
        self._salt: bytes | None = None

    def _get_salt(self) -> bytes:
        if self._salt is None:
            self.valkey.set(SALT_KEY, secrets.token_hex(32), nx=True)
            raw = self.valkey.get(SALT_KEY)
            if raw is None:
                raise RuntimeError("client salt missing")
            self._salt = raw if isinstance(raw, bytes) else str(raw).encode()
        return self._salt

    def tag(self, client: str) -> str:
        return hmac.new(self._get_salt(), client.encode(), hashlib.sha256).hexdigest()[:16]

    def record(self, query: str, client: str | None) -> None:
        """Count ``client`` once among the askers of ``query``."""
        if self.valkey is None or not client or not normalize_query(query):
            return
        key = CLIENTS_PREFIX + query_digest(query)
        try:
            self.valkey.pfadd(key, self.tag(client))
            self.valkey.expire(key, self.ttl)
        except Exception as exc:  # pylint: disable=broad-except
            log.debug("client record failed: %s", exc.__class__.__name__)

    def counts(self, queries: t.Sequence[str]) -> list[int]:
        """The askers of each query in one Valkey round trip (a pipeline).

        A client without ``pipeline`` is asked one query at a time. On any
        failure every count is 0 (fail closed)."""
        if self.valkey is None or not queries:
            return [0] * len(queries)
        keys = [CLIENTS_PREFIX + query_digest(q) for q in queries]
        try:
            make_pipe = getattr(self.valkey, "pipeline", None)
            if make_pipe is None:
                return [int(self.valkey.pfcount(k)) for k in keys]
            pipe = make_pipe(transaction=False)
            for k in keys:
                pipe.pfcount(k)
            return [int(n) for n in pipe.execute()]
        except Exception as exc:  # pylint: disable=broad-except
            log.debug("client count failed: %s", exc.__class__.__name__)
            return [0] * len(queries)

    def count(self, query: str) -> int:
        if self.valkey is None:
            return 0
        try:
            return int(self.valkey.pfcount(CLIENTS_PREFIX + query_digest(query)))
        except Exception as exc:  # pylint: disable=broad-except
            log.debug("client count failed: %s", exc.__class__.__name__)
            return 0


# The error replies of a Valkey that is up, answers reads and refuses writes:
# a READONLY replica, MISCONF after a failed save and an OOM refusal.
# valkey-py 6.1.1 (searx/requirements.txt) maps READONLY to ReadOnlyError and
# OOM to OutOfMemoryError and strips the code from the message. It raises
# MISCONF as a plain ResponseError with the code kept (valkey/_parsers/base.py).
REFUSAL_CODES = ("READONLY", "MISCONF", "OOM")
_REFUSAL_CLASSES = frozenset({"ReadOnlyError", "OutOfMemoryError"})
# One warning per process in this many seconds while the limit is off.
REFUSAL_WARN_INTERVAL = 60.0


def _is_refusal(exc: BaseException) -> bool:
    """Valkey refused a write with READONLY, MISCONF or OOM. Any other error
    reply, such as NOPERM from an ACL or WRONGTYPE from a key collision, is
    not one, and neither is a timeout or a dropped connection."""
    names = {cls.__name__ for cls in type(exc).__mro__}
    if "ResponseError" not in names:
        return False
    if names & _REFUSAL_CLASSES:
        return True
    words = str(exc).split(maxsplit=1)
    return bool(words) and words[0] in REFUSAL_CODES


class RateLimiter:
    """A fixed one-minute window per client. Without Valkey it refuses.

    When Valkey refuses the count's write it lets the request through
    without the limiter state, as search does without a Valkey client
    (TIN-9053). Only READONLY, MISCONF and OOM count as a refusal
    (``_is_refusal``). The embed client's own caps still bound the gateway
    calls. Any other error, a timeout or a lost connection still refuses.
    While the limit is off the process logs a warning, at most one per
    ``REFUSAL_WARN_INTERVAL``."""

    _last_refusal_warning: float | None = None
    _warn_lock = threading.Lock()

    def __init__(self, valkey: t.Any, per_minute: int, counter: ClientCounter | None = None):
        self.valkey = valkey
        self.per_minute = per_minute
        self.counter = counter or ClientCounter(valkey)

    @classmethod
    def _warn_refusal(cls, exc: BaseException) -> None:
        now = time.monotonic()
        with cls._warn_lock:
            last = RateLimiter._last_refusal_warning
            if last is not None and now - last < REFUSAL_WARN_INTERVAL:
                return
            RateLimiter._last_refusal_warning = now
        log.warning(
            "suggest rate limit off: Valkey refused the count's write (%s), requests are allowed",
            exc.__class__.__name__,
        )

    def allow(self, client: str | None, now: float | None = None) -> bool:
        if self.valkey is None or self.per_minute < 1:
            return False
        window = int((time.time() if now is None else now) // 60)
        try:
            key = f"{RATE_PREFIX}{self.counter.tag(client or '-')}:{window}"
            n = int(self.valkey.incr(key))
            if n == 1:
                self.valkey.expire(key, 120)
        except Exception as exc:  # pylint: disable=broad-except
            if _is_refusal(exc):
                self._warn_refusal(exc)
                return True
            log.debug("rate limit check failed: %s", exc.__class__.__name__)
            return False
        return n <= self.per_minute
