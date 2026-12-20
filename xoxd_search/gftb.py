# SPDX-License-Identifier: AGPL-3.0-or-later
"""Site search over the public pages of the Great Falls Tool Bus (TIN-8889).

Jess chose "Site search via search.xoxd.ai" for greatfallstoolbus.org (Linear
TIN-3814, comment ``2c94aef3``). The engine ``gftb`` answers only from the
pages that https://greatfallstoolbus.org/sitemap.xml lists.

- Every request goes to ``HOST`` on port 443 over TLS. The connection target
  is that constant. A URL from the sitemap or a ``Location`` header only
  gives the path, after :func:`canonical` accepted it.
- ``members.greatfallstoolbus.org`` holds private pages. It is refused by
  exact host on every path, as is every other host, a URL with userinfo or
  an explicit port, and a host with a trailing dot or a character outside
  ASCII letters, digits, dots and hyphens.
- A refresh fetches the sitemap and each page it lists, at most
  ``XOXD_GFTB_MAX_PAGES`` pages (default ``config.GFTB_MAX_PAGES``, never
  over ``config.GFTB_MAX_PAGES_CEILING``), ``MAX_PAGE_BYTES`` a page, ``MAX_REDIRECTS``
  redirects a page, ``REQUEST_TIMEOUT`` seconds a request and
  ``CRAWL_DEADLINE`` seconds in all. A redirect off the host is refused.
- One deadline covers each request: the DNS lookup, the connect, the TLS
  handshake and the whole reply. A watchdog shuts the socket when it passes,
  whatever the server sends. A request never outlives the crawl's deadline.
- A path or query outside ASCII is sent percent encoded as UTF-8.
- The index lives in the memory of each process. Every Granian worker of
  every pod crawls on its own: two pods of two workers make four crawls a
  day. A refresh runs on a daemon thread, about once a day. A search reads
  the last good index and never waits on a crawl. Before the first crawl of
  a process ends, the engine answers with no results.
- A refresh that cannot read the sitemap, or reads no page, keeps the last
  good index. A page that fails keeps its last good copy. A body shorter
  than its ``Content-Length`` or cut by the deadline is a failure. Any error
  on one page fails that page alone.
- The crawler uses ``http.client``, not SearXNG's network. It ignores the
  ``outgoing.proxies`` of settings.yml and the ``HTTP_PROXY`` variables, so
  it goes direct even when a deploy sends every engine through Tor.

It imports nothing from ``searx``. The page limit is read through
``xoxd_search.config``.
"""

from __future__ import annotations

import dataclasses
import html.parser
import http.client
import logging
import random
import re
import socket
import ssl
import threading
import time
import typing as t
import xml.etree.ElementTree as ET
from urllib.parse import quote, urljoin, urlsplit

from . import config as _config

log = logging.getLogger("xoxd_search.gftb")
log.setLevel(logging.INFO)

HOST = "greatfallstoolbus.org"
ORIGIN = "https://" + HOST
SITEMAP_URL = ORIGIN + "/sitemap.xml"
# Private member pages. Never fetched and never a result, on any path.
REFUSED_HOSTS = frozenset({"members." + HOST})

USER_AGENT = "xoxd-search-gftb/1 (+https://search.xoxd.ai)"

MAX_SITEMAP_BYTES = 512 * 1024
MAX_PAGE_BYTES = 1024 * 1024
MAX_REDIRECTS = 3
REQUEST_TIMEOUT = 10.0
CRAWL_DEADLINE = 120.0
# Characters of page text kept for matching and snippets.
MAX_TEXT_CHARS = 100_000

REFRESH_SECONDS = 24 * 3600.0
# Added at random to each wait, so four processes do not crawl together.
REFRESH_JITTER = 600.0
# The wait after a refresh that failed.
RETRY_SECONDS = 900.0

MAX_RESULTS = 10
SNIPPET_CHARS = 240

REDIRECTS = frozenset({301, 302, 303, 307, 308})
_HOST_CHARS = re.compile(r"[a-z0-9.-]+")
_CONTROL = re.compile(r"[\x00-\x20\x7f\\]")
# Characters :func:`canonical` keeps as they are. Every other one is percent
# encoded, so a request path is always ASCII.
_PATH_SAFE = "/%:@!$&'()*+,;=-._~"
_QUERY_SAFE = _PATH_SAFE + "?"
_WORD = re.compile(r"\w+")
_SPACE = re.compile(r"\s+")


class Refused(ValueError):
    """A URL this engine never fetches or shows. ``reason`` names the rule."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class FetchError(Exception):
    """A request that gave no usable page."""


# --- the host rule ------------------------------------------------------------


def canonical(url: str) -> str:
    """``ORIGIN`` plus the path and query of ``url``, or :class:`Refused`.

    The host is compared case-insensitively and must equal ``HOST``. Nothing
    else passes: no other scheme, no userinfo, no port, no trailing dot."""
    if not isinstance(url, str) or not url or len(url) > 2048:
        raise Refused("malformed")
    if _CONTROL.search(url):
        raise Refused("malformed")
    try:
        parts = urlsplit(url)
    except ValueError as exc:
        raise Refused("malformed") from exc
    netloc = parts.netloc.lower()
    host = netloc.rpartition("@")[2].partition(":")[0]
    if host.rstrip(".") in REFUSED_HOSTS:
        raise Refused("private host")
    if parts.scheme.lower() != "https":
        raise Refused("scheme")
    if "@" in netloc:
        raise Refused("userinfo")
    if ":" in netloc:
        raise Refused("port")
    if not _HOST_CHARS.fullmatch(netloc):
        raise Refused("malformed")
    if netloc != HOST:
        raise Refused("off host")
    path = parts.path or "/"
    if not path.startswith("/"):
        raise Refused("malformed")
    try:
        # A character outside ASCII is sent as its UTF-8 bytes, percent
        # encoded. An escape already in the URL is kept as it is.
        path = quote(path, safe=_PATH_SAFE)
        query = quote(parts.query, safe=_QUERY_SAFE)
    except UnicodeError as exc:
        raise Refused("malformed") from exc
    return ORIGIN + path + ("?" + query if query else "")


def refusal(url: str) -> str | None:
    """The reason :func:`canonical` refuses ``url``, or None."""
    try:
        canonical(url)
    except Refused as exc:
        return exc.reason
    return None


# --- fetching -----------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class Response:
    status: int
    headers: dict[str, str]
    body: bytes


Fetch = t.Callable[[str, float, int], Response]
"""Takes a path on ``HOST``, a timeout in seconds and a byte limit."""


# The address every request dials and whether it speaks TLS. Nothing in the
# service changes it. Tests point it at a local plain HTTP server.
_TARGET: tuple[str, int, bool] = (HOST, 443, True)


class _Watchdog:
    """Shuts the request's socket down when its deadline passes.

    It holds the socket itself, not ``conn.sock``: ``getresponse`` sets that
    to None for a reply with no length or with ``Connection: close``, while
    the reply still reads from the socket. The shutdown wakes any blocked
    read at once, so a reply that sends one byte at a time cannot hold the
    request open. ``stop`` runs before the socket closes, under the lock, so
    a late shutdown never lands on a reused descriptor."""

    def __init__(self, seconds: float):
        self._lock = threading.Lock()
        self._socks: list[socket.socket] = []
        self._stopped = False
        self.fired = False
        self._timer = threading.Timer(max(seconds, 0.0), self._fire)
        self._timer.daemon = True
        self._timer.start()

    def watch(self, sock: socket.socket) -> None:
        with self._lock:
            self._socks.append(sock)
            if self.fired:
                self._shut(sock)

    def unwatch(self, sock: socket.socket) -> None:
        """Call before closing a socket the request no longer uses."""
        with self._lock:
            if sock in self._socks:
                self._socks.remove(sock)

    def _fire(self) -> None:
        with self._lock:
            if self._stopped:
                return
            self.fired = True
            for sock in self._socks:
                self._shut(sock)

    @staticmethod
    def _shut(sock: socket.socket) -> None:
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


def _resolve(host: str, port: int, deadline: float) -> list[tuple]:
    """getaddrinfo under the deadline. getaddrinfo takes no timeout, so it
    runs on a daemon thread and the request waits only what is left. A
    lookup that outlives the request ends on its own thread, bounded by the
    resolver's own timeout."""
    box: dict[str, t.Any] = {}

    def run() -> None:
        try:
            box["ok"] = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
        except BaseException as exc:  # handed to the caller below
            box["err"] = exc

    th = threading.Thread(target=run, name="xoxd-gftb-dns", daemon=True)
    th.start()
    th.join(max(deadline - time.monotonic(), 0.0))
    if th.is_alive():
        raise TimeoutError("deadline passed during DNS")
    if "err" in box:
        raise box["err"]
    return box["ok"]


def _left(deadline: float) -> float:
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError("deadline")
    return left


def _open(deadline: float, watchdog: _Watchdog) -> socket.socket:
    """A connected socket to ``_TARGET``, after the TLS handshake when it
    speaks TLS. The lookup, the connect and the handshake all run under the
    deadline, and every socket is watched before it first waits."""
    host, port, tls = _TARGET
    err: OSError | None = None
    sock: socket.socket | None = None
    for family, kind, proto, _, addr in _resolve(host, port, deadline):
        candidate = socket.socket(family, kind, proto)
        watchdog.watch(candidate)
        try:
            candidate.settimeout(_left(deadline))
            candidate.connect(addr)
        except OSError as exc:
            err = exc
            watchdog.unwatch(candidate)
            candidate.close()
            continue
        sock = candidate
        break
    if sock is None:
        raise err or OSError("no address")
    if not tls:
        return sock
    wrapped = ssl.create_default_context().wrap_socket(sock, server_hostname=HOST, do_handshake_on_connect=False)
    watchdog.watch(wrapped)
    wrapped.settimeout(_left(deadline))
    wrapped.do_handshake()
    return wrapped


def https_get(path: str, timeout: float, max_bytes: int) -> Response:
    """GET ``path`` from ``HOST`` on port 443.

    One deadline, ``timeout`` seconds from the call, covers the DNS lookup,
    the connect, the TLS handshake, the request and the whole reply. A
    watchdog shuts the socket when it passes, whatever the server sends.

    A 200 body must arrive whole: a body over ``max_bytes``, a body shorter
    than its ``Content-Length`` and a body the watchdog cut each raise
    :class:`FetchError`, so a cut page never replaces its last good copy."""
    if not path.startswith("/"):
        raise FetchError("path")
    deadline = time.monotonic() + timeout
    watchdog = _Watchdog(timeout)
    conn: http.client.HTTPConnection | None = None
    sock: socket.socket | None = None
    try:
        sock = _open(deadline, watchdog)
        sock.settimeout(_left(deadline))
        conn = http.client.HTTPConnection(HOST, 443)
        # http.client does not dial a connection that already has a socket.
        conn.sock = sock
        conn.request(
            "GET",
            path,
            headers={
                "Host": HOST,
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xml;q=0.9,*/*;q=0.1",
                "Accept-Encoding": "identity",
            },
        )
        resp = conn.getresponse()
        headers = {k.lower(): v for k, v in resp.getheaders()}
        body = b""
        if resp.status == 200:
            length = headers.get("content-length", "").strip()
            if length and not length.isdigit():
                raise FetchError("bad length")
            if length and int(length) > max_bytes:
                raise FetchError("too large")
            parts: list[bytes] = []
            got = 0
            while True:
                part = resp.read(min(64 * 1024, max_bytes + 1 - got))
                if not part:
                    break
                parts.append(part)
                got += len(part)
                if got > max_bytes:
                    raise FetchError("too large")
            body = b"".join(parts)
            if watchdog.fired:
                # A shutdown reads as the end of a close-delimited body.
                raise FetchError("deadline")
            if length and got != int(length):
                raise FetchError("short body")
        if watchdog.fired:
            raise FetchError("deadline")
        return Response(resp.status, headers, body)
    except FetchError:
        raise
    except (OSError, http.client.HTTPException, UnicodeError, ValueError) as exc:
        late = watchdog.fired or isinstance(exc, TimeoutError)
        raise FetchError("deadline" if late else exc.__class__.__name__) from exc
    finally:
        watchdog.stop()
        if conn is not None:
            conn.close()
        if sock is not None:
            sock.close()


def get(url: str, fetch: Fetch, deadline: float, max_bytes: int, clock=time.monotonic) -> Response:
    """GET ``url`` and follow at most ``MAX_REDIRECTS`` redirects on ``HOST``.
    A redirect to any other host raises :class:`Refused`."""
    current = canonical(url)
    for _ in range(MAX_REDIRECTS + 1):
        left = deadline - clock()
        if left <= 0:
            raise FetchError("deadline")
        resp = fetch(current[len(ORIGIN):], min(REQUEST_TIMEOUT, left), max_bytes)
        if resp.status in REDIRECTS:
            location = resp.headers.get("location", "")
            if not location:
                raise FetchError("redirect without location")
            current = canonical(urljoin(current, location))
            continue
        if resp.status != 200:
            raise FetchError(f"status {resp.status}")
        return resp
    raise FetchError("too many redirects")


# --- parsing ------------------------------------------------------------------


def sitemap_urls(body: bytes) -> list[str]:
    """The ``<loc>`` values of a ``urlset``, in order. A document type or an
    entity declaration is refused, and a sitemap index is not followed."""
    head = body[:4096].lower()
    if b"<!doctype" in head or b"<!entity" in body.lower():
        raise FetchError("sitemap declares a document type")
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        raise FetchError("sitemap does not parse") from exc
    if not root.tag.endswith("urlset"):
        raise FetchError("not a urlset")
    out = []
    for el in root.iter():
        if el.tag.endswith("}loc") or el.tag == "loc":
            out.append((el.text or "").strip())
    return out


class _PageParser(html.parser.HTMLParser):
    SKIP = frozenset({"script", "style", "noscript", "template", "svg", "head"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title: list[str] = []
        self.description = ""
        self.body: list[str] = []
        self.main: list[str] = []
        self._skip = 0
        self._in_title = False
        self._main = 0

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self._in_title = True
        elif tag == "meta":
            a = dict(attrs)
            if (a.get("name") or "").lower() == "description" and not self.description:
                self.description = a.get("content") or ""
        if tag in self.SKIP:
            self._skip += 1
        if tag == "main":
            self._main += 1
        if tag in ("p", "br", "li", "h1", "h2", "h3", "h4", "div", "section", "td"):
            self._text(" ")

    def handle_startendtag(self, tag, attrs):
        if tag == "meta":
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        if tag == "main" and self._main:
            self._main -= 1

    def handle_data(self, data):
        if self._in_title:
            self.title.append(data)
            return
        if not self._skip:
            self._text(data)

    def _text(self, data: str) -> None:
        self.body.append(data)
        if self._main:
            self.main.append(data)


def _squash(text: str) -> str:
    return _SPACE.sub(" ", text).strip()


@dataclasses.dataclass(frozen=True)
class Page:
    url: str
    title: str
    description: str
    text: str
    # Built by :func:`with_words` once per refresh. ``summary`` is the
    # description, or empty when most pages share it.
    title_words: frozenset[str] = frozenset()
    description_words: frozenset[str] = frozenset()
    text_words: frozenset[str] = frozenset()
    summary: str = ""
    # Every word of the scored fields, joined by one space, for the phrase.
    flat: str = ""


def words(text: str) -> list[str]:
    return _WORD.findall(text.casefold())


def parse_page(url: str, body: bytes, charset: str = "utf-8") -> Page:
    """Title, description and visible text of one page. The text of
    ``<main>`` when the page has one, else of the whole body."""
    try:
        doc = body.decode(charset or "utf-8", errors="replace")
    except LookupError:
        doc = body.decode("utf-8", errors="replace")
    p = _PageParser()
    p.feed(doc)
    p.close()
    title = _squash("".join(p.title)) or url
    description = _squash(p.description)
    text = _squash("".join(p.main if p.main else p.body))[:MAX_TEXT_CHARS]
    return Page(url, title, description, text)


def _shared(values: list[str]) -> set[str]:
    """Values that half the pages or more carry, when there are two pages or more."""
    if len(values) < 2:
        return set()
    counts: dict[str, int] = {}
    for v in values:
        if v:
            counts[v] = counts.get(v, 0) + 1
    return {v for v, n in counts.items() if n >= 2 and 2 * n >= len(values)}


def with_words(pages: list[Page]) -> tuple[Page, ...]:
    """The pages with their word sets. A site name after the last `` | `` of
    most titles and a description most pages share are left out of scoring,
    so they do not make every page match. The full title is still shown."""
    suffixes = _shared([p.title.rpartition(" | ")[2] if " | " in p.title else "" for p in pages])
    common = _shared([p.description for p in pages])
    out = []
    for p in pages:
        head, sep, tail = p.title.rpartition(" | ")
        scored_title = head if sep and tail in suffixes else p.title
        summary = "" if p.description in common else p.description
        out.append(
            dataclasses.replace(
                p,
                title_words=frozenset(words(scored_title)),
                description_words=frozenset(words(summary)),
                text_words=frozenset(words(p.text)),
                summary=summary,
                flat=" ".join(words(scored_title + " " + summary + " " + p.text)),
            )
        )
    return tuple(out)


def _charset(content_type: str) -> str:
    m = re.search(r"charset=([\w-]+)", content_type, re.I)
    return m.group(1) if m else "utf-8"


# --- crawling -----------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class Index:
    pages: tuple[Page, ...]
    built_at: float
    fresh: int = 0
    kept: int = 0
    refused: int = 0
    failed: int = 0


def crawl(
    previous: Index | None = None,
    fetch: Fetch = https_get,
    clock: t.Callable[[], float] = time.monotonic,
    wall: t.Callable[[], float] = time.time,
    max_pages: int = _config.GFTB_MAX_PAGES,
) -> Index:
    """A new index from the sitemap, at most ``max_pages`` distinct pages in
    sitemap order. Raises :class:`FetchError` when the sitemap cannot be
    read or no listed page has a copy, old or new."""
    if not 1 <= max_pages <= _config.GFTB_MAX_PAGES_CEILING:
        raise ValueError(f"max_pages must be 1 to {_config.GFTB_MAX_PAGES_CEILING}, got {max_pages}")
    deadline = clock() + CRAWL_DEADLINE
    resp = get(SITEMAP_URL, fetch, deadline, MAX_SITEMAP_BYTES, clock)
    listed = sitemap_urls(resp.body)
    old = {p.url: p for p in previous.pages} if previous else {}
    seen: set[str] = set()
    pages: list[Page] = []
    fresh = kept = refused = failed = 0
    for loc in listed:
        try:
            url = canonical(loc)
        except Refused as exc:
            refused += 1
            log.warning("gftb sitemap entry refused: %s", exc.reason)
            continue
        if url in seen:
            continue
        if len(seen) >= max_pages:
            log.warning("gftb sitemap lists more than %d pages; the rest are not indexed", max_pages)
            break
        seen.add(url)
        try:
            page_resp = get(url, fetch, deadline, MAX_PAGE_BYTES, clock)
            ctype = page_resp.headers.get("content-type", "")
            if "html" not in ctype.lower():
                raise FetchError("not html")
            pages.append(parse_page(url, page_resp.body, _charset(ctype)))
            fresh += 1
        except Refused as exc:
            # A redirect off the host. The old copy goes too: the page moved.
            refused += 1
            log.warning("gftb page refused: %s", exc.reason)
        except Exception as exc:  # pylint: disable=broad-except
            # One page that fails, in any way, keeps its last good copy and
            # never stops the others.
            failed += 1
            if url in old:
                pages.append(old[url])
                kept += 1
            log.warning(
                "gftb page not fetched: %s",
                exc if isinstance(exc, FetchError) else exc.__class__.__name__,
            )
    if not pages:
        raise FetchError("no page")
    if previous is not None and fresh == 0:
        raise FetchError("no page fetched")
    return Index(with_words(pages), wall(), fresh, kept, refused, failed)


# --- searching ----------------------------------------------------------------


def _match(term: str, vocab: frozenset[str]) -> bool:
    if term in vocab:
        return True
    return len(term) >= 4 and any(w.startswith(term) for w in vocab)


def _snippet(page: Page, terms: list[str]) -> str:
    if page.summary and any(_match(term, page.description_words) for term in terms):
        return page.summary
    low = page.text.casefold()
    at = -1
    for term in terms:
        at = low.find(term)
        if at >= 0:
            break
    if at < 0:
        return page.summary or page.text[:SNIPPET_CHARS] or page.description
    start = max(0, at - SNIPPET_CHARS // 3)
    cut = page.text[start : start + SNIPPET_CHARS]
    return ("..." if start else "") + cut + ("..." if start + SNIPPET_CHARS < len(page.text) else "")


def search(index: Index | None, query: str, limit: int = MAX_RESULTS) -> list[dict[str, str]]:
    """The pages that hold every word of ``query``, best first. A word of four
    or more letters also matches a longer word it starts. Title words weigh
    3, description words 2 and text words 1. The whole query as a phrase adds
    2. Ties keep the sitemap's order."""
    if index is None:
        return []
    terms = list(dict.fromkeys(words(query)))[:16]
    if not terms:
        return []
    phrase = " ".join(terms)
    scored = []
    for order, page in enumerate(index.pages):
        score = 0
        for term in terms:
            s = (
                3 * _match(term, page.title_words)
                + 2 * _match(term, page.description_words)
                + _match(term, page.text_words)
            )
            if not s:
                break
            score += s
        else:
            if len(terms) > 1 and phrase in page.flat:
                score += 2
            scored.append((-score, order, page))
    scored.sort(key=lambda x: (x[0], x[1]))
    return [
        {"url": page.url, "title": page.title, "content": _snippet(page, terms)}
        for _, _, page in scored[:limit]
    ]


# --- the refresher ------------------------------------------------------------


class SiteIndex:
    """One process's index and the thread that refreshes it."""

    def __init__(
        self,
        fetch: Fetch = https_get,
        refresh_seconds: float = REFRESH_SECONDS,
        retry_seconds: float = RETRY_SECONDS,
        jitter: float = REFRESH_JITTER,
        max_pages: int | None = None,
    ) -> None:
        """``max_pages`` None: each refresh reads ``XOXD_GFTB_MAX_PAGES``."""
        self._fetch = fetch
        self.max_pages = max_pages
        self.refresh_seconds = refresh_seconds
        self.retry_seconds = retry_seconds
        self.jitter = jitter
        self._index: Index | None = None
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    @property
    def index(self) -> Index | None:
        return self._index

    def refresh(self) -> bool:
        """Crawl once. The new index replaces the old one only on success."""
        started = time.monotonic()
        previous = self._index
        try:
            limit = self.max_pages if self.max_pages is not None else _config.gftb_max_pages()
        except ValueError as exc:
            # A bad XOXD_GFTB_MAX_PAGES. The message names the setting only.
            log.warning("gftb refresh skipped: %s", exc)
            return False
        try:
            new = crawl(previous, self._fetch, max_pages=limit)
        except (FetchError, Refused) as exc:
            log.warning(
                "gftb refresh failed: %s; keeping %d pages",
                exc,
                len(previous.pages) if previous else 0,
            )
            return False
        except Exception as exc:  # pylint: disable=broad-except
            log.warning(
                "gftb refresh failed: %s; keeping %d pages",
                exc.__class__.__name__,
                len(previous.pages) if previous else 0,
            )
            return False
        self._index = new
        log.info(
            "gftb index: %d pages, fresh=%d kept=%d refused=%d failed=%d in %.1fs",
            len(new.pages),
            new.fresh,
            new.kept,
            new.refused,
            new.failed,
            time.monotonic() - started,
        )
        return True

    def search(self, query: str, limit: int = MAX_RESULTS) -> list[dict[str, str]]:
        """Reads the current index. Never waits on a crawl."""
        return search(self._index, query, limit)

    def _run(self) -> None:
        while not self._stop.is_set():
            ok = self.refresh()
            wait = (self.refresh_seconds if ok else self.retry_seconds) + random.uniform(0, self.jitter)
            self._stop.wait(wait)

    def start(self) -> None:
        """Start the refresh thread once per process. It crawls at once."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="xoxd-gftb", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()


INDEX = SiteIndex()
