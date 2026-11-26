# SPDX-License-Identifier: AGPL-3.0-or-later
"""Client for the embeddings route of the models gateway.

The gateway is fuzzy's models-switch: ``POST /v1/embeddings`` with a caller key
as the bearer, body ``{"model": "bge-m3-q8_0", "input": [...]}``. The reply has
the OpenAI shape and each vector has 1024 unit-length float32 values. This
client sends only ``model`` and ``input``: the switch refuses a body that sets
a field of the vector space. Its caller row is ``searxng-cache``.

A failure returns ``None``. The cache then answers exact hits only, and the
suggest endpoint drops its neighbour source.
"""

from __future__ import annotations

import json
import logging
import math
import http.client
import ssl
import time
import typing as t
import urllib.error
import urllib.parse

from .config import Config

log = logging.getLogger("xoxd_search.embed")

CALLER_ROW = "searxng-cache"
USER_AGENT = "xoxd-search/1 (caller searxng-cache)"

# A transport takes (url, body bytes, headers, timeout seconds) and returns the
# reply body bytes. Tests pass a fake one.
Transport = t.Callable[[str, bytes, dict[str, str], float], bytes]


class EmbedError(RuntimeError):
    pass


class _NamedTLSConnection(http.client.HTTPSConnection):
    """HTTPS to one address, verified against another name.

    The switch's in-cluster listener is reached at its Service address and
    presents the certificate of its public name, so the TLS name is set apart
    from the host the socket dials."""

    def __init__(self, host: str, port: int | None, server_name: str, **kwargs: t.Any):
        super().__init__(host, port, **kwargs)
        self._server_name = server_name

    def connect(self) -> None:
        http.client.HTTPConnection.connect(self)
        self.sock = self._context.wrap_socket(self.sock, server_hostname=self._server_name or self.host)


def _https_transport(ca_file: str, server_name: str) -> Transport:
    context = ssl.create_default_context(cafile=ca_file or None)

    def send(url: str, body: bytes, headers: dict[str, str], timeout: float) -> bytes:
        parts = urllib.parse.urlsplit(url)
        if parts.scheme == "https":
            conn: http.client.HTTPConnection = _NamedTLSConnection(
                parts.hostname or "", parts.port, server_name, timeout=timeout, context=context
            )
        else:
            conn = http.client.HTTPConnection(parts.hostname or "", parts.port, timeout=timeout)
        try:
            path = parts.path + (f"?{parts.query}" if parts.query else "")
            conn.request("POST", path or "/", body=body, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
            if resp.status != 200:
                raise EmbedError(f"gateway answered {resp.status}")
            return data
        finally:
            conn.close()

    return send


def normalize_query(text: str) -> str:
    """The text the cache embeds: stripped, inner whitespace collapsed."""
    return " ".join(text.split())


def check_vector(vec: t.Sequence[float], dimensions: int) -> list[float]:
    if len(vec) != dimensions:
        raise EmbedError(f"vector has {len(vec)} values, expected {dimensions}")
    out = [float(x) for x in vec]
    norm = math.sqrt(sum(x * x for x in out))
    if not math.isfinite(norm) or abs(norm - 1.0) > 1e-3:
        raise EmbedError(f"vector norm {norm:.6f} is not 1")
    return out


def vector_literal(vec: t.Sequence[float]) -> str:
    """pgvector text form, cast with ``::halfvec`` in SQL."""
    return "[" + ",".join(format(x, ".7g") for x in vec) + "]"


class EmbedClient:
    """One embedding per call. A missing caller key, or ``PAUSE_AFTER`` failures
    in a row, turn the client off for ``RETRY_AFTER`` seconds, so a pod without
    its key or its gateway does not try (and log) on every search."""

    RETRY_AFTER = 60.0
    PAUSE_AFTER = 3

    def __init__(
        self,
        cfg: Config,
        transport: Transport | None = None,
        clock: t.Callable[[], float] = time.monotonic,
    ):
        self.cfg = cfg
        self._transport = transport or _https_transport(cfg.embed_ca_file, cfg.embed_tls_server_name)
        self._clock = clock
        self._token: str | None = None
        self._off_until = 0.0
        self._failures = 0

    def _bearer(self) -> str:
        if self._token is None:
            token = ""
            if self.cfg.embed_token_file:
                with open(self.cfg.embed_token_file, encoding="ascii") as fh:
                    token = fh.read().strip()
            self._token = token
        return self._token

    def _pause(self, reason: str) -> None:
        if self._clock() >= self._off_until:
            # The query text is never logged.
            log.warning("embedding off for %.0f seconds: %s", self.RETRY_AFTER, reason)
        self._off_until = self._clock() + self.RETRY_AFTER

    def embed(self, text: str) -> list[float] | None:
        if not self.cfg.embedding_enabled or self._clock() < self._off_until:
            return None
        text = normalize_query(text)
        if not text:
            return None
        body = json.dumps({"model": self.cfg.embed_model, "input": [text]}).encode()
        headers = {"Content-Type": "application/json", "User-Agent": USER_AGENT}
        try:
            token = self._bearer()
        except OSError as exc:
            self._pause(f"caller key unreadable ({exc.__class__.__name__})")
            return None
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            raw = self._transport(self.cfg.embed_url, body, headers, self.cfg.embed_timeout)
            reply = json.loads(raw)
            data = reply["data"]
            if len(data) != 1:
                raise EmbedError(f"reply carries {len(data)} vectors, expected 1")
            vec = check_vector(data[0]["embedding"], self.cfg.embed_dimensions)
        except (
            urllib.error.URLError,
            http.client.HTTPException,
            TimeoutError,
            OSError,
            ValueError,
            KeyError,
            TypeError,
            EmbedError,
        ) as exc:
            self._failures += 1
            reason = str(exc) if isinstance(exc, EmbedError) else exc.__class__.__name__
            if self._failures >= self.PAUSE_AFTER:
                self._pause(f"{self._failures} failures in a row, last {reason}")
                self._failures = 0
            else:
                log.info("embedding failed: %s", reason)
            return None
        self._failures = 0
        return vec
