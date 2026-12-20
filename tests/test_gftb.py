# SPDX-License-Identifier: AGPL-3.0-or-later
"""The gftb engine: site search over greatfallstoolbus.org (TIN-8889).

Jess chose "Site search via search.xoxd.ai" (Linear TIN-3814, ``2c94aef3``).
Most tests fetch through a fake site. The tests at the end run the real
``https_get`` against a plain HTTP server on 127.0.0.1, so no request leaves
the host.
"""

from __future__ import annotations

import importlib.util
import logging
import threading
import time
from pathlib import Path

import pytest
import yaml

from xoxd_search import gftb

ROOT = Path(__file__).absolute().parents[1]
SEARX = ROOT / "third_party" / "searxng" / "searx"

O = gftb.ORIGIN


def page(title, description, body):
    return (
        "<!doctype html><html><head><title>%s</title>"
        '<meta name="description" content="%s" />'
        "<script>var x = 'tool library in a script';</script></head>"
        '<body><nav>Menu</nav><main id="main-content">%s</main><footer>Footer</footer></body></html>'
        % (title, description, body)
    ).encode()


def sitemap(*locs):
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        + "".join(f"<url><loc>{loc}</loc></url>" for loc in locs)
        + "</urlset>"
    ).encode()


HTML = {"content-type": "text/html; charset=utf-8"}
XML = {"content-type": "text/xml; charset=utf-8"}

PAGES = {
    "/": page(
        "Great Falls Tool Bus",
        "A community-run tool library taking shape in Lewiston-Auburn, Maine.",
        "<h1>Borrow tools</h1><p>The Great Falls Tool Bus is a tool library for the twin cities.</p>",
    ),
    "/join/": page(
        "Join - Great Falls Tool Bus",
        "Become a member.",
        "<p>Members borrow from the tool library and help at work sessions.</p>",
    ),
    "/log/2026-08-11-semaphore/": page(
        "Semaphore - Great Falls Tool Bus",
        "A build log entry.",
        "<p>Flags and signals on the bus.</p>",
    ),
}


class FakeSite:
    """Answers paths on HOST. ``routes`` maps a path to a Response, an
    exception to raise or bytes served as a page."""

    def __init__(self, routes):
        self.routes = dict(routes)
        self.calls: list[tuple[str, float, int]] = []

    def __call__(self, path, timeout, max_bytes):
        self.calls.append((path, timeout, max_bytes))
        got = self.routes.get(path)
        if got is None:
            return gftb.Response(404, {}, b"")
        if isinstance(got, Exception):
            raise got
        if isinstance(got, gftb.Response):
            return got
        if len(got) > max_bytes:
            raise gftb.FetchError("too large")
        return gftb.Response(200, XML if path.endswith(".xml") else HTML, got)

    @property
    def paths(self):
        return [c[0] for c in self.calls]


def site(extra_locs=(), **routes):
    locs = [O + p for p in PAGES] + list(extra_locs)
    r = {"/sitemap.xml": sitemap(*locs), **PAGES}
    r.update(routes)
    return FakeSite(r)


# --- the host rule ------------------------------------------------------------


@pytest.mark.parametrize(
    "url,want",
    [
        (O + "/", O + "/"),
        (O, O + "/"),
        (O + "/log/", O + "/log/"),
        (O + "/join/?a=1#frag", O + "/join/?a=1"),
        ("https://GreatFallsToolBus.ORG/join/", O + "/join/"),
        ("HTTPS://greatfallstoolbus.org/", O + "/"),
        # A path named members on the public host is a public page.
        (O + "/members/", O + "/members/"),
    ],
)
def test_the_public_host_is_accepted(url, want):
    assert gftb.canonical(url) == want


MEMBERS = [
    "https://members.greatfallstoolbus.org/",
    "https://members.greatfallstoolbus.org",
    "https://members.greatfallstoolbus.org/login",
    "https://members.greatfallstoolbus.org/sitemap.xml",
    "https://members.greatfallstoolbus.org/a/b/c?x=1#y",
    "http://members.greatfallstoolbus.org/",
    "https://MEMBERS.GreatFallsToolBus.org/",
    "https://Members.greatfallstoolbus.ORG/private",
    "https://members.greatfallstoolbus.org./",
    "https://members.greatfallstoolbus.org.:443/",
    "https://members.greatfallstoolbus.org:443/",
    "https://members.greatfallstoolbus.org:8443/",
    "https://user@members.greatfallstoolbus.org/",
    "https://user:pass@members.greatfallstoolbus.org/",
    "https://greatfallstoolbus.org@members.greatfallstoolbus.org/",
    "https://greatfallstoolbus.org:443@members.greatfallstoolbus.org/",
]


@pytest.mark.parametrize("url", MEMBERS)
def test_members_is_refused_on_every_path(url):
    with pytest.raises(gftb.Refused) as exc:
        gftb.canonical(url)
    assert exc.value.reason == "private host"
    assert gftb.refusal(url) == "private host"


@pytest.mark.parametrize(
    "url",
    [
        "https://greatfallstoolbus.org.evil.test/",
        "https://greatfallstoolbus.org.members.greatfallstoolbus.org/",
        "https://evilgreatfallstoolbus.org/",
        "https://greatfallstoolbus.org-x.test/",
        "https://greatfa11stoolbus.org/",
        "https://greatfallstoolbus.com/",
        "https://www.greatfallstoolbus.org/",
        "https://x.members.greatfallstoolbus.org/",
        "https://members-greatfallstoolbus.org/",
        "https://membersgreatfallstoolbus.org/",
        "https://greatfallstoolbüs.org/",
        "https://xn--greatfallstoolbs-twb.org/",
        "https://greatfallstoolbus%2eorg/",
        "https://greatfallstoolbus.org%2f@evil.test/",
        "https://172.64.80.1/",
        "https://[::1]/",
    ],
)
def test_lookalike_hosts_are_refused(url):
    assert gftb.refusal(url) is not None


@pytest.mark.parametrize(
    "url,reason",
    [
        ("https://user@greatfallstoolbus.org/", "userinfo"),
        ("https://user:pass@greatfallstoolbus.org/", "userinfo"),
        ("https://members.greatfallstoolbus.org@greatfallstoolbus.org/", "userinfo"),
        ("https://greatfallstoolbus.org:443/", "port"),
        ("https://greatfallstoolbus.org:8443/", "port"),
        ("https://greatfallstoolbus.org:/", "port"),
        ("https://greatfallstoolbus.org./", "off host"),
        ("https://GREATFALLSTOOLBUS.ORG./", "off host"),
        ("http://greatfallstoolbus.org/", "scheme"),
        ("ftp://greatfallstoolbus.org/", "scheme"),
        ("//greatfallstoolbus.org/", "scheme"),
        ("/join/", "scheme"),
        ("javascript:alert(1)", "scheme"),
        ("https://greatfallstoolbus.org\\@members.greatfallstoolbus.org/", "malformed"),
        ("https://greatfallstoolbus.org /", "malformed"),
        ("https://greatfallstoolbus.org/\n", "malformed"),
        ("", "malformed"),
        (O + "/" + "a" * 3000, "malformed"),
    ],
)
def test_userinfo_ports_trailing_dots_and_schemes_are_refused(url, reason):
    assert gftb.refusal(url) == reason


# --- crawling -----------------------------------------------------------------


def test_the_crawl_indexes_the_sitemap_pages_and_nothing_else():
    s = site(extra_locs=[
        "https://members.greatfallstoolbus.org/roster/",
        "https://MEMBERS.greatfallstoolbus.org./",
        "https://evil.test/",
        "https://greatfallstoolbus.org:8443/x/",
    ])
    idx = gftb.crawl(fetch=s)
    assert [p.url for p in idx.pages] == [O + p for p in PAGES]
    assert idx.fresh == 3 and idx.refused == 4 and idx.failed == 0
    # Only paths reach the fetcher, which always dials HOST.
    assert s.paths == ["/sitemap.xml", *PAGES]
    assert s.calls[0][2] == gftb.MAX_SITEMAP_BYTES
    assert all(c[2] == gftb.MAX_PAGE_BYTES for c in s.calls[1:])
    assert all(c[1] <= gftb.REQUEST_TIMEOUT for c in s.calls)


def test_page_text_is_main_without_scripts_and_the_title_and_description_are_kept():
    idx = gftb.crawl(fetch=site())
    home = idx.pages[0]
    assert home.title == "Great Falls Tool Bus"
    assert home.description.startswith("A community-run tool library")
    assert "Borrow tools" in home.text
    assert "Menu" not in home.text and "Footer" not in home.text
    assert "script" not in home.text


def test_a_same_host_redirect_is_followed_and_the_sitemap_url_is_kept():
    s = site(**{"/join/": gftb.Response(308, {"location": "/join/new/"}, b""), "/join/new/": PAGES["/join/"]})
    idx = gftb.crawl(fetch=s)
    assert O + "/join/" in [p.url for p in idx.pages]
    assert "/join/new/" in s.paths


@pytest.mark.parametrize(
    "location",
    [
        "https://members.greatfallstoolbus.org/join/",
        "https://MEMBERS.greatfallstoolbus.org./",
        "//members.greatfallstoolbus.org/",
        "https://evil.test/",
        "https://greatfallstoolbus.org@members.greatfallstoolbus.org/",
        "http://greatfallstoolbus.org/join/",
    ],
)
def test_a_redirect_off_the_host_is_refused_and_never_followed(location):
    s = site(**{"/join/": gftb.Response(302, {"location": location}, b"")})
    idx = gftb.crawl(fetch=s)
    assert O + "/join/" not in [p.url for p in idx.pages]
    assert idx.refused == 1
    assert s.paths.count("/join/") == 1
    assert len(s.paths) == 1 + len(PAGES)


def test_redirects_are_bounded():
    s = site(**{"/join/": gftb.Response(301, {"location": "/join/"}, b"")})
    idx = gftb.crawl(fetch=s)
    assert O + "/join/" not in [p.url for p in idx.pages]
    assert s.paths.count("/join/") == gftb.MAX_REDIRECTS + 1


def big_site(n):
    """A fake site of ``n`` distinct pages, each with its own word."""
    locs = [f"{O}/tools/t{i}/" for i in range(n)]
    routes = {"/sitemap.xml": sitemap(*locs)}
    routes.update(
        {
            f"/tools/t{i}/": page(f"Tool {i} | Great Falls Tool Bus", "A tool.", f"<p>Borrow tool{i}word here.</p>")
            for i in range(n)
        }
    )
    return FakeSite(routes)


def test_a_site_of_more_than_fifty_pages_is_indexed_whole():
    # The old bound stopped every crawl at 50 pages.
    s = big_site(120)
    idx = gftb.crawl(fetch=s)
    assert len(idx.pages) == 120 and idx.fresh == 120
    assert len(s.paths) == 1 + 120
    assert [r["url"] for r in gftb.search(idx, "tool119word")] == [O + "/tools/t119/"]
    assert [r["url"] for r in gftb.search(idx, "tool60word")] == [O + "/tools/t60/"]


def test_the_page_count_is_bounded_by_the_setting(monkeypatch, caplog):
    monkeypatch.setenv("XOXD_GFTB_MAX_PAGES", "75")
    s = big_site(120)
    si = gftb.SiteIndex(fetch=s)
    with caplog.at_level(logging.WARNING, logger="xoxd_search.gftb"):
        assert si.refresh() is True
    assert len(si.index.pages) == 75
    # The sitemap, then the first 75 pages in sitemap order. No other request.
    assert s.paths == ["/sitemap.xml"] + [f"/tools/t{i}/" for i in range(75)]
    assert "more than 75 pages" in caplog.text
    assert si.search("tool80word") == []


def test_the_default_bound_and_its_ceiling(monkeypatch):
    from xoxd_search import config

    monkeypatch.delenv("XOXD_GFTB_MAX_PAGES", raising=False)
    assert config.gftb_max_pages() == config.GFTB_MAX_PAGES == 200
    assert config.Config.from_env({}).gftb_max_pages == 200
    assert config.gftb_max_pages({"XOXD_GFTB_MAX_PAGES": "1000"}) == config.GFTB_MAX_PAGES_CEILING == 1000
    s = big_site(config.GFTB_MAX_PAGES + 5)
    assert len(gftb.crawl(fetch=s).pages) == config.GFTB_MAX_PAGES
    assert len(s.paths) == 1 + config.GFTB_MAX_PAGES


@pytest.mark.parametrize("raw", ["0", "-1", "1001", "100000", "ten", "1.5", "nan"])
def test_a_page_bound_off_its_range_is_refused(monkeypatch, raw):
    from xoxd_search import config

    with pytest.raises(ValueError, match="XOXD_GFTB_MAX_PAGES"):
        config.gftb_max_pages({"XOXD_GFTB_MAX_PAGES": raw})
    with pytest.raises(ValueError, match="XOXD_GFTB_MAX_PAGES"):
        config.Config.from_env({"XOXD_GFTB_MAX_PAGES": raw})
    with pytest.raises(ValueError):
        gftb.crawl(fetch=big_site(3), max_pages=config.GFTB_MAX_PAGES_CEILING + 1)
    # A refresh under a bad setting sends nothing and keeps the last index.
    monkeypatch.setenv("XOXD_GFTB_MAX_PAGES", raw)
    s = big_site(3)
    si = gftb.SiteIndex(fetch=s)
    assert si.refresh() is False
    assert s.paths == [] and si.index is None


def test_a_page_over_the_size_bound_is_not_indexed():
    big = b"<html><body>" + b"x" * (gftb.MAX_PAGE_BYTES + 1) + b"</body></html>"
    idx = gftb.crawl(fetch=site(**{"/join/": big}))
    assert O + "/join/" not in [p.url for p in idx.pages]
    assert idx.failed == 1


def test_the_crawl_stops_at_its_deadline():
    now = [0.0]

    class Slow(FakeSite):
        def __call__(self, path, timeout, max_bytes):
            now[0] += gftb.CRAWL_DEADLINE / 2 + 1
            return super().__call__(path, timeout, max_bytes)

    s = Slow(site().routes)
    idx = gftb.crawl(fetch=s, clock=lambda: now[0])
    # The sitemap and one page fit; every later request is refused unsent.
    assert len(s.paths) == 2
    assert len(idx.pages) == 1 and idx.failed == len(PAGES) - 1


@pytest.mark.parametrize(
    "body",
    [
        b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><urlset><url><loc>&a;</loc></url></urlset>',
        b'<?xml version="1.0"?><sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        b"<sitemap><loc>https://greatfallstoolbus.org/s2.xml</loc></sitemap></sitemapindex>",
        b"not xml",
    ],
)
def test_a_bad_sitemap_fails_the_refresh(body):
    with pytest.raises(gftb.FetchError):
        gftb.crawl(fetch=FakeSite({"/sitemap.xml": body}))


def test_a_sitemap_redirect_off_the_host_fails_the_refresh():
    s = FakeSite({"/sitemap.xml": gftb.Response(301, {"location": "https://members.greatfallstoolbus.org/sitemap.xml"}, b"")})
    with pytest.raises(gftb.Refused):
        gftb.crawl(fetch=s)
    assert s.paths == ["/sitemap.xml"]


# --- the last good copy ---------------------------------------------------------


def test_a_failed_refresh_keeps_the_last_good_index():
    s = site()
    si = gftb.SiteIndex(fetch=s)
    assert si.refresh() is True
    good = si.index
    s.routes["/sitemap.xml"] = gftb.Response(503, {}, b"")
    assert si.refresh() is False
    assert si.index is good
    s.routes["/sitemap.xml"] = gftb.FetchError("timeout")
    assert si.refresh() is False
    assert si.index is good
    # Every page down: the sitemap answered, but nothing new was read.
    s.routes["/sitemap.xml"] = sitemap(*[O + p for p in PAGES])
    for p in PAGES:
        s.routes[p] = gftb.FetchError("reset")
    assert si.refresh() is False
    assert si.index is good
    assert si.search("tool library")


def test_a_failed_page_keeps_its_last_good_copy_and_a_removed_page_goes():
    s = site()
    si = gftb.SiteIndex(fetch=s)
    assert si.refresh()
    s.routes["/join/"] = gftb.FetchError("reset")
    s.routes["/sitemap.xml"] = sitemap(O + "/", O + "/join/")
    assert si.refresh()
    assert [p.url for p in si.index.pages] == [O + "/", O + "/join/"]
    assert si.index.kept == 1 and si.index.fresh == 1


def test_the_first_refresh_that_fails_leaves_no_index():
    si = gftb.SiteIndex(fetch=FakeSite({}))
    assert si.refresh() is False
    assert si.index is None
    assert si.search("tool library") == []


# --- searching ------------------------------------------------------------------


@pytest.fixture(scope="module")
def index():
    return gftb.crawl(fetch=site())


def test_tool_library_returns_club_pages_only(index):
    found = gftb.search(index, "tool library")
    assert [r["url"] for r in found] == [O + "/", O + "/join/"]
    assert all(r["url"].startswith(O + "/") for r in found)
    assert found[0]["title"] == "Great Falls Tool Bus"
    assert "tool library" in found[0]["content"]


@pytest.mark.parametrize("q", ["zxqv wobblefrank", "tool zxqv", "", "   ", "!!!", "مكتبة الأدوات"])
def test_nonsense_empty_and_arabic_queries_find_nothing(index, q):
    assert gftb.search(index, q) == []


def test_case_and_prefixes_match(index):
    assert [r["url"] for r in gftb.search(index, "SEMAPHORE")] == [O + "/log/2026-08-11-semaphore/"]
    # "borrow" matches "borrow" in two pages; "memb" is a prefix of "members".
    assert {r["url"] for r in gftb.search(index, "borrow")} == {O + "/", O + "/join/"}
    assert [r["url"] for r in gftb.search(index, "memb")] == [O + "/join/"]


def test_a_shared_description_and_title_suffix_do_not_match_every_page():
    # The live site gives every page one description, "A community-run tool
    # library ...", and the title suffix "| Great Falls Tool Bus".
    shared = "A community-run tool library taking shape in Lewiston-Auburn, Maine."
    routes = {
        "/": page("Great Falls Tool Bus", shared, "<p>The Great Falls Tool Bus is a community-run tool library.</p>"),
        "/join/": page("Join | Great Falls Tool Bus", shared, "<p>Become a member.</p>"),
        "/legal/": page("Legal | Great Falls Tool Bus", shared, "<p>Terms.</p>"),
    }
    routes["/sitemap.xml"] = sitemap(*[O + p for p in routes])
    idx = gftb.crawl(fetch=FakeSite(routes))
    found = gftb.search(idx, "tool library")
    assert [r["url"] for r in found] == [O + "/"]
    assert "community-run tool library" in found[0]["content"]
    assert [r["url"] for r in gftb.search(idx, "join")] == [O + "/join/"]
    # The full title is still shown.
    assert gftb.search(idx, "join")[0]["title"] == "Join | Great Falls Tool Bus"
    assert gftb.search(idx, "legal")[0]["content"] == "Terms."


def test_a_search_never_waits_on_a_crawl():
    gate = threading.Event()

    class Hung(FakeSite):
        def __call__(self, path, timeout, max_bytes):
            gate.wait(5)
            return super().__call__(path, timeout, max_bytes)

    si = gftb.SiteIndex(fetch=Hung(site().routes), jitter=0)
    si.start()
    try:
        started = time.monotonic()
        assert si.search("tool library") == []
        assert time.monotonic() - started < 0.1
    finally:
        gate.set()
        si.stop()
    end = time.monotonic() + 5
    while si.index is None and time.monotonic() < end:
        time.sleep(0.01)
    assert si.search("tool library")


def test_start_runs_one_thread_per_process():
    gate = threading.Event()

    class Hung(FakeSite):
        def __call__(self, path, timeout, max_bytes):
            gate.wait(5)
            return super().__call__(path, timeout, max_bytes)

    si = gftb.SiteIndex(fetch=Hung(site().routes))
    si.start()
    first = si._thread  # pylint: disable=protected-access
    si.start()
    assert si._thread is first  # pylint: disable=protected-access
    gate.set()
    si.stop()


def test_refresh_logs_no_query_and_no_page_text(caplog):
    si = gftb.SiteIndex(fetch=site())
    with caplog.at_level(logging.INFO, logger="xoxd_search.gftb"):
        si.refresh()
        si.search("tool library")
    text = " ".join(r.getMessage() for r in caplog.records)
    assert "gftb index: 3 pages" in text
    assert "tool library" not in text and "Borrow" not in text


# --- the engine and the settings ------------------------------------------------


def _engine(monkeypatch, si):
    monkeypatch.setattr(gftb, "INDEX", si)
    spec = importlib.util.spec_from_file_location("engine_gftb_under_test", SEARX / "engines" / "gftb.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_engine_is_offline_and_reads_the_index(monkeypatch):
    si = gftb.SiteIndex(fetch=site())
    si.refresh()
    started = []
    monkeypatch.setattr(si, "start", lambda: started.append(True))
    eng = _engine(monkeypatch, si)
    assert eng.engine_type == "offline"
    assert eng.paging is False
    assert eng.init({}) is True and started == [True]
    assert [r["url"] for r in eng.search("tool library", {})] == [O + "/", O + "/join/"]
    assert eng.search("zxqv wobblefrank", {}) == []
    # searx.engines refuses a module attribute that is None.
    assert all(getattr(eng, a) is not None for a in dir(eng) if not a.startswith("_"))


def test_the_default_settings_name_gftb_off_in_the_general_search():
    data = yaml.safe_load((SEARX / "settings.yml").read_text())
    (entry,) = [e for e in data["engines"] if e["name"] == "gftb"]
    assert entry == {"name": "gftb", "engine": "gftb", "shortcut": "gftb", "disabled": True, "timeout": 1.0}
    shortcuts = [e.get("shortcut") for e in data["engines"]]
    assert shortcuts.count("gftb") == 1


def test_the_crawler_dials_only_the_fixed_host(monkeypatch):
    # https_get takes a path; the host is the module constant.
    seen = []

    def resolve(host, port, deadline):
        seen.append((host, port))
        raise OSError("no network in tests")

    monkeypatch.setattr(gftb, "_resolve", resolve)
    assert gftb._TARGET == (gftb.HOST, 443, True)
    with pytest.raises(gftb.FetchError):
        gftb.https_get("/sitemap.xml", 1.0, 10)
    with pytest.raises(gftb.FetchError):
        gftb.https_get("https://members.greatfallstoolbus.org/", 1.0, 10)
    assert seen == [(gftb.HOST, 443)]


# --- the real https_get against a local server -------------------------------
#
# These tests run the real https_get. ``_TARGET`` points it at a plain HTTP
# server on 127.0.0.1, so no request leaves the host.


class LocalServer:
    """Accepts connections on 127.0.0.1 and hands each to ``handler(conn,
    path)``. A handler that drips stops when the client goes away or the test
    ends."""

    def __init__(self, handler):
        import socket

        self.handler = handler
        self.done = threading.Event()
        self.paths: list[str] = []
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.sock.settimeout(0.1)
        self.port = self.sock.getsockname()[1]
        self.thread = threading.Thread(target=self._accept, daemon=True)
        self.thread.start()

    def _accept(self):
        while not self.done.is_set():
            try:
                conn, _ = self.sock.accept()
            except OSError:
                continue
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        try:
            conn.settimeout(5)
            head = b""
            while b"\r\n\r\n" not in head:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                head += chunk
            path = head.split(b" ", 2)[1].decode("ascii")
            self.paths.append(path)
            self.handler(self, conn, path)
        except OSError:
            pass
        finally:
            conn.close()

    def drip(self, conn, data, every=0.05, limit=10.0):
        """Sends ``data`` one byte at a time, then one byte of filler per
        ``every`` seconds until ``limit``, the client leaves or the test ends."""
        end = time.monotonic() + limit
        data = iter(data)
        while time.monotonic() < end and not self.done.wait(every):
            conn.sendall(bytes([next(data, ord("x"))]))

    def close(self):
        self.done.set()
        self.sock.close()


@pytest.fixture
def serve(monkeypatch):
    servers = []

    def start(handler):
        server = LocalServer(handler)
        servers.append(server)
        monkeypatch.setattr(gftb, "_TARGET", ("127.0.0.1", server.port, False))
        return server

    yield start
    for server in servers:
        server.close()


def reply(status, headers, body=b""):
    head = "HTTP/1.1 %s X\r\n" % status + "".join(f"{k}: {v}\r\n" for k, v in headers.items()) + "\r\n"
    return head.encode("latin-1") + body


def test_a_whole_reply_is_read(serve):
    body = page("Ok", "d", "<p>whole</p>")
    serve(lambda s, c, p: c.sendall(reply(200, {"Content-Length": len(body), **HTML}, body)))
    resp = gftb.https_get("/", 2.0, 1 << 20)
    assert resp.status == 200 and resp.body == body


def test_a_whole_close_delimited_and_a_chunked_reply_are_read(serve):
    def handler(s, c, path):
        if path == "/chunked":
            c.sendall(reply(200, {"Transfer-Encoding": "chunked", **HTML}, b"3\r\nabc\r\n2\r\nde\r\n0\r\n\r\n"))
        else:
            c.sendall(reply(200, {"Connection": "close", **HTML}, b"abcde"))

    serve(handler)
    assert gftb.https_get("/close", 2.0, 100).body == b"abcde"
    assert gftb.https_get("/chunked", 2.0, 100).body == b"abcde"


def _timed(fn):
    started = time.monotonic()
    with pytest.raises(gftb.FetchError) as err:
        fn()
    return time.monotonic() - started, str(err.value)


# Finding 1: one deadline per request, whatever the reply does.


@pytest.mark.parametrize(
    "head",
    [
        # No length: getresponse drops conn.sock, and the old watchdog missed it.
        {"Content-Type": "text/html"},
        {"Content-Type": "text/html", "Connection": "close"},
        {"Content-Type": "text/html", "Transfer-Encoding": "chunked"},
    ],
)
def test_a_dripping_body_is_cut_at_the_request_deadline(serve, head):
    serve(lambda s, c, p: (c.sendall(reply(200, head)), s.drip(c, b"5\r\n" if "Transfer-Encoding" in head else b"")))
    took, why = _timed(lambda: gftb.https_get("/", 1.0, 1 << 20))
    # The server drips for 10 seconds.
    assert took < 6.0
    assert why == "deadline"


def test_dripping_headers_are_cut_at_the_request_deadline(serve):
    serve(lambda s, c, p: s.drip(c, b"HTTP/1.1 200 OK\r\nX-Slow: "))
    took, why = _timed(lambda: gftb.https_get("/", 1.0, 1 << 20))
    # The server drips for 10 seconds.
    assert took < 6.0
    assert why == "deadline"


def test_a_slow_dns_lookup_is_cut_at_the_request_deadline(monkeypatch):
    release = threading.Event()
    real = gftb.socket.getaddrinfo

    def slow(*args, **kwargs):
        release.wait(10)
        return real(*args, **kwargs)

    monkeypatch.setattr(gftb.socket, "getaddrinfo", slow)
    monkeypatch.setattr(gftb, "_TARGET", ("localhost", 9, False))
    try:
        took, why = _timed(lambda: gftb.https_get("/", 0.3, 100))
    finally:
        release.set()
    assert took < 6.0
    assert why == "deadline"


def test_a_dripping_site_is_cut_at_the_crawl_deadline(serve, monkeypatch):
    def handler(s, c, path):
        if path == "/sitemap.xml":
            body = sitemap(O + "/a/", O + "/b/", O + "/c/")
            c.sendall(reply(200, {"Content-Length": len(body), **XML}, body))
        else:
            c.sendall(reply(200, HTML))
            s.drip(c, b"")

    serve(handler)
    monkeypatch.setattr(gftb, "REQUEST_TIMEOUT", 30.0)
    monkeypatch.setattr(gftb, "CRAWL_DEADLINE", 2.0)
    started = time.monotonic()
    with pytest.raises(gftb.FetchError):
        gftb.crawl(None)
    assert time.monotonic() - started < 6.0


# Finding 2: a short or cut body is an error, and the last good copy stays.


def test_a_body_shorter_than_its_length_is_an_error(serve):
    serve(lambda s, c, p: c.sendall(reply(200, {"Content-Length": 100, **HTML}, b"short")))
    _, why = _timed(lambda: gftb.https_get("/", 2.0, 1 << 20))
    assert why == "short body"


def test_a_body_cut_by_the_deadline_is_an_error(serve):
    serve(lambda s, c, p: (c.sendall(reply(200, {"Content-Length": 100000, **HTML}, b"<p>tr")), s.drip(c, b"")))
    took, why = _timed(lambda: gftb.https_get("/", 1.0, 1 << 20))
    # The server drips for 10 seconds.
    assert took < 6.0
    assert why == "deadline"


@pytest.mark.parametrize("cut", ["short", "drip-length", "drip-close"])
def test_a_cut_page_keeps_its_last_good_copy(serve, monkeypatch, cut):
    good = page("Lathe - Great Falls Tool Bus", "d", "<p>lathe</p>")
    state = {"cut": False}

    def handler(s, c, path):
        if path == "/sitemap.xml":
            body = sitemap(O + "/a/", O + "/b/")
            c.sendall(reply(200, {"Content-Length": len(body), **XML}, body))
        elif path == "/b/" or not state["cut"]:
            c.sendall(reply(200, {"Content-Length": len(good), **HTML}, good))
        elif cut == "short":
            c.sendall(reply(200, {"Content-Length": len(good), **HTML}, good[:20]))
        elif cut == "drip-length":
            c.sendall(reply(200, {"Content-Length": len(good), **HTML}, good[:20]))
            s.drip(c, b"")
        else:
            c.sendall(reply(200, {"Connection": "close", **HTML}, good[:20]))
            s.drip(c, b"")

    serve(handler)
    first = gftb.crawl(None)
    assert first.fresh == 2
    state["cut"] = True
    monkeypatch.setattr(gftb, "REQUEST_TIMEOUT", 2.0)
    second = gftb.crawl(first)
    (a,) = [p for p in second.pages if p.url == O + "/a/"]
    (old,) = [p for p in first.pages if p.url == O + "/a/"]
    assert (a.title, a.text) == (old.title, old.text) == ("Lathe - Great Falls Tool Bus", "lathe")
    assert (second.fresh, second.kept, second.failed) == (1, 1, 1)


# Finding 3: a path outside ASCII is percent-encoded, and one bad page never
# stops the others.


@pytest.mark.parametrize(
    "url,want",
    [
        (O + "/café/", O + "/caf%C3%A9/"),
        (O + "/caf%C3%A9/", O + "/caf%C3%A9/"),
        (O + "/s?q=outil é", None),
        (O + "/s?q=é&x=1", O + "/s?q=%C3%A9&x=1"),
        (O + "/مكتبة/", O + "/%D9%85%D9%83%D8%AA%D8%A8%D8%A9/"),
    ],
)
def test_a_path_outside_ascii_is_percent_encoded(url, want):
    if want is None:
        assert gftb.refusal(url) == "malformed"
    else:
        assert gftb.canonical(url) == want
        assert gftb.canonical(want) == want


def test_a_lone_surrogate_is_refused():
    assert gftb.refusal(O + "/a\ud800/") == "malformed"


def test_https_get_turns_a_path_outside_ascii_into_an_error(serve):
    serve(lambda s, c, p: c.sendall(reply(200, {"Content-Length": 0, **HTML})))
    _, why = _timed(lambda: gftb.https_get("/café/", 2.0, 100))
    assert why == "UnicodeEncodeError"


def test_a_redirect_outside_ascii_does_not_stop_the_other_pages(serve):
    good = page("Bench - Great Falls Tool Bus", "d", "<p>bench</p>")
    cafe = page("Cafe - Great Falls Tool Bus", "d", "<p>coffee</p>")

    def handler(s, c, path):
        if path == "/sitemap.xml":
            body = sitemap(O + "/a/", O + "/b/", O + "/thé/")
            c.sendall(reply(200, {"Content-Length": len(body), **XML}, body))
        elif path == "/a/":
            # The header carries UTF-8 bytes, as a careless server sends them.
            c.sendall(b"HTTP/1.1 302 Found\r\nLocation: /caf\xc3\xa9/\r\nContent-Length: 0\r\n\r\n")
        elif path.startswith("/caf"):
            c.sendall(reply(200, {"Content-Length": len(cafe), **HTML}, cafe))
        else:
            c.sendall(reply(200, {"Content-Length": len(good), **HTML}, good))

    server = serve(handler)
    index = gftb.crawl(None)
    urls = [p.url for p in index.pages]
    assert urls == [O + "/a/", O + "/b/", O + "/th%C3%A9/"]
    assert all(p.isascii() for p in server.paths)
    assert "/th%C3%A9/" in server.paths
    assert index.failed == 0


def test_an_unexpected_error_on_one_page_does_not_stop_the_others(monkeypatch):
    site = FakeSite({"/sitemap.xml": sitemap(O + "/", O + "/join/"), **PAGES})
    real = gftb.parse_page

    def parse(url, body, charset="utf-8"):
        if url == O + "/":
            raise RuntimeError("parser bug")
        return real(url, body, charset)

    monkeypatch.setattr(gftb, "parse_page", parse)
    index = gftb.crawl(None, site)
    assert [p.url for p in index.pages] == [O + "/join/"]
    assert index.failed == 1
