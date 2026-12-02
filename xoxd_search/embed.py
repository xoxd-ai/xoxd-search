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
import ipaddress
import math
import http.client
import socket
import ssl
import threading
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


class _Watchdog:
    """Shuts down the call's socket when the deadline passes.

    A per-operation socket timeout bounds each wait, but the status line, the
    headers and each chunk-size line are read through many waits. A gateway
    that sends one byte inside every timeout would hold the call open far past
    its deadline. The timer thread shuts the socket down at the deadline, which
    wakes the blocked read at once. ``stop`` cancels it and reports whether it
    fired. A socket it shut down is never kept for reuse.

    The shutdown runs under the lock, and the caller unwatches a socket before
    it closes it. A late shutdown so never lands on a reused descriptor."""

    def __init__(self, seconds: float):
        self._lock = threading.Lock()
        self._sock: socket.socket | None = None
        self._stopped = False
        self.fired = False
        self._timer = threading.Timer(max(seconds, 0.0), self._fire)
        self._timer.daemon = True
        self._timer.start()

    def watch(self, sock: socket.socket | None) -> None:
        with self._lock:
            self._sock = sock
            if self.fired:
                self._shut(sock)

    def _fire(self) -> None:
        with self._lock:
            if self._stopped:
                return
            self.fired = True
            self._shut(self._sock)

    @staticmethod
    def _shut(sock: socket.socket | None) -> None:
        if sock is None:
            return
        try:
            # The base method shuts the descriptor down. SSLSocket.shutdown
            # would also unset the TLS object under the reading thread.
            socket.socket.shutdown(sock, socket.SHUT_RDWR)
        except OSError:
            pass

    def stop(self) -> bool:
        with self._lock:
            self._stopped = True
            fired = self.fired
        self._timer.cancel()
        return fired


def _resolve(host: str, port: int, deadline: "_Deadline") -> list[tuple]:
    """getaddrinfo under the deadline.

    getaddrinfo takes no timeout, so it runs on a daemon thread and the call
    waits only what is left of the deadline. A lookup that outlives the call
    finishes on its own thread, bounded by the resolver's own timeout and
    attempts. An address literal needs no lookup and skips the thread."""
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    box: dict[str, t.Any] = {}

    def run() -> None:
        try:
            box["ok"] = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
        except BaseException as exc:  # handed to the caller below
            box["err"] = exc

    th = threading.Thread(target=run, name="embed-dns", daemon=True)
    th.start()
    th.join(deadline.left())
    if th.is_alive():
        raise TimeoutError("embed deadline passed during DNS")
    if "err" in box:
        raise box["err"]
    return box["ok"]


class _DeadlineConnection(http.client.HTTPConnection):
    """HTTP whose connect resolves and dials under the call's deadline and
    hands each new socket to the call's watchdog."""

    deadline: "_Deadline | None" = None
    watchdog: _Watchdog | None = None

    def __init__(self, *args: t.Any, **kwargs: t.Any):
        super().__init__(*args, **kwargs)
        # HTTPConnection.__init__ sets this on the instance, so it is set
        # again here rather than overridden as a method.
        self._create_connection = self._dial

    def _dial(self, address, timeout=None, source_address=None):
        host, port = address
        deadline = self.deadline
        if deadline is None:
            return socket.create_connection(address, timeout, source_address)
        err: OSError | None = None
        for family, kind, proto, _, addr in _resolve(host, port, deadline):
            sock = socket.socket(family, kind, proto)
            try:
                if self.watchdog is not None:
                    self.watchdog.watch(sock)
                sock.settimeout(deadline.left())
                if source_address:
                    sock.bind(source_address)
                sock.connect(addr)
                return sock
            except OSError as exc:
                err = exc
                if self.watchdog is not None:
                    self.watchdog.watch(None)
                sock.close()
        raise err or OSError(f"no address for {host}")


class _NamedTLSConnection(_DeadlineConnection, http.client.HTTPSConnection):
    """HTTPS to one address, verified against another name.

    The switch's in-cluster listener is reached at its Service address and
    presents the certificate of its public name, so the TLS name is set apart
    from the host the socket dials."""

    def __init__(self, host: str, port: int | None, server_name: str, **kwargs: t.Any):
        super().__init__(host, port, **kwargs)
        self._server_name = server_name

    def connect(self) -> None:
        http.client.HTTPConnection.connect(self)
        # The handshake runs after the TLS socket is watched, so a trickled
        # handshake is cut at the deadline too.
        tls = self._context.wrap_socket(
            self.sock, server_hostname=self._server_name or self.host, do_handshake_on_connect=False
        )
        self.sock = tls
        if self.watchdog is not None:
            self.watchdog.watch(tls)
        if self.deadline is not None:
            tls.settimeout(self.deadline.left())
        tls.do_handshake()


class _Deadline:
    """One monotonic deadline for a whole call. Every socket wait is capped at
    what is left of it, and it is checked again between waits. A read that
    spans many waits is cut by the call's _Watchdog."""

    def __init__(self, seconds: float, clock: t.Callable[[], float] = time.monotonic):
        self._clock = clock
        self._at = clock() + seconds

    def left(self) -> float:
        left = self._at - self._clock()
        if left <= 0:
            raise TimeoutError("embed deadline passed")
        return left

    def arm(self, conn: http.client.HTTPConnection) -> None:
        left = self.left()
        conn.timeout = left
        if conn.sock is not None:
            conn.sock.settimeout(left)


# A reused keep-alive connection the server closed while idle fails before any
# reply byte; the call then retries once on a new connection.
_STALE = (http.client.RemoteDisconnected, BrokenPipeError, ConnectionResetError, ConnectionAbortedError)


def _https_transport(ca_file: str, server_name: str) -> Transport:
    """POST over one keep-alive connection per thread.

    Each thread keeps its own connection, so no two requests share a socket.
    The request carries ``Host: <server_name>``, the name the switch routes
    on, while the socket dials the Service address in the URL."""
    context = ssl.create_default_context(cafile=ca_file or None)
    local = threading.local()

    def _connection(parts: urllib.parse.SplitResult) -> tuple[_DeadlineConnection, bool]:
        key = (parts.scheme, parts.hostname, parts.port)
        conn = getattr(local, "conns", {}).get(key)
        if conn is not None:
            return conn, True
        if parts.scheme == "https":
            conn = _NamedTLSConnection(parts.hostname or "", parts.port, server_name, context=context)
        else:
            conn = _DeadlineConnection(parts.hostname or "", parts.port)
        if not hasattr(local, "conns"):
            local.conns = {}
        local.conns[key] = conn
        return conn, False

    def _drop(parts: urllib.parse.SplitResult) -> None:
        conn = getattr(local, "conns", {}).pop((parts.scheme, parts.hostname, parts.port), None)
        if conn is not None:
            conn.close()

    def _exchange(
        conn: _DeadlineConnection,
        path: str,
        body: bytes,
        headers: dict[str, str],
        deadline: _Deadline,
        watchdog: _Watchdog,
    ) -> tuple[http.client.HTTPResponse, bytes]:
        conn.deadline = deadline
        conn.watchdog = watchdog
        watchdog.watch(conn.sock)
        deadline.arm(conn)
        if conn.sock is None:
            conn.connect()
        deadline.arm(conn)
        conn.request("POST", path, body=body, headers=headers)
        deadline.arm(conn)
        resp = conn.getresponse()
        chunks: list[bytes] = []
        while True:
            deadline.arm(conn)
            chunk = resp.read1(65536)
            if not chunk:
                break
            chunks.append(chunk)
        return resp, b"".join(chunks)

    def send(url: str, body: bytes, headers: dict[str, str], timeout: float) -> bytes:
        deadline = _Deadline(timeout)
        parts = urllib.parse.urlsplit(url)
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        headers = dict(headers)
        if server_name:
            headers["Host"] = server_name
        conn, reused = _connection(parts)
        watchdog = _Watchdog(deadline.left())
        try:
            try:
                resp, data = _exchange(conn, path, body, headers, deadline, watchdog)
            except _STALE:
                if not reused or watchdog.fired:
                    raise
                watchdog.watch(None)
                _drop(parts)
                conn, _ = _connection(parts)
                resp, data = _exchange(conn, path, body, headers, deadline, watchdog)
        except BaseException as exc:
            fired = watchdog.stop()
            _drop(parts)
            if fired and isinstance(exc, Exception) and not isinstance(exc, TimeoutError):
                raise TimeoutError("embed deadline passed") from exc
            raise
        finally:
            conn.deadline = None
            conn.watchdog = None
        if watchdog.stop():
            # A shutdown mid-reply can read as a short body or empty headers,
            # so a call it cut is a timeout, and its socket is not reused.
            _drop(parts)
            raise TimeoutError("embed deadline passed")
        if resp.status != 200 or resp.will_close:
            _drop(parts)
        if resp.status != 200:
            raise EmbedError(f"gateway answered {resp.status}")
        return data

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
        prefix: str = "",
    ):
        self.cfg = cfg
        # Put before the text on the wire (an E5 task prefix). Empty for bge-m3.
        self.prefix = prefix
        self._transport = transport or _https_transport(cfg.embed_ca_file, cfg.embed_tls_server_name)
        self._clock = clock
        self._token: str | None = None
        self._off_until = 0.0
        self._failures = 0
        # Searches and suggests embed from many threads at once.
        self._state = threading.Lock()

    def _bearer(self) -> str:
        token = self._token
        if token is None:
            token = ""
            if self.cfg.embed_token_file:
                with open(self.cfg.embed_token_file, encoding="ascii") as fh:
                    token = fh.read().strip()
            self._token = token
        return token

    def _pause_locked(self, reason: str) -> None:
        if self._clock() >= self._off_until:
            # The query text is never logged.
            log.warning("embedding off for %.0f seconds: %s", self.RETRY_AFTER, reason)
        self._off_until = self._clock() + self.RETRY_AFTER

    def _pause(self, reason: str) -> None:
        with self._state:
            self._pause_locked(reason)

    def _failed(self, reason: str) -> None:
        with self._state:
            self._failures += 1
            if self._failures >= self.PAUSE_AFTER:
                self._pause_locked(f"{self._failures} failures in a row, last {reason}")
                self._failures = 0
                return
        log.info("embedding failed: %s", reason)

    @property
    def paused(self) -> bool:
        with self._state:
            return self._clock() < self._off_until

    def embed(self, text: str) -> list[float] | None:
        if not self.cfg.embedding_enabled or self.paused:
            return None
        started = self._clock()
        text = normalize_query(text)
        if not text:
            return None
        body = json.dumps({"model": self.cfg.embed_model, "input": [self.prefix + text]}).encode()
        headers = {"Content-Type": "application/json", "User-Agent": USER_AGENT}
        try:
            token = self._bearer()
        except OSError as exc:
            self._pause(f"caller key unreadable ({exc.__class__.__name__})")
            return None
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            # One budget for the call; reading the key does not extend it.
            left = self.cfg.embed_timeout - (self._clock() - started)
            if left <= 0:
                raise TimeoutError("embed deadline passed")
            raw = self._transport(self.cfg.embed_url, body, headers, left)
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
            self._failed(str(exc) if isinstance(exc, EmbedError) else exc.__class__.__name__)
            return None
        with self._state:
            self._failures = 0
        return vec
