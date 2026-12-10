# SPDX-License-Identifier: AGPL-3.0-or-later
"""Embed client under the caller row's caps, the Valkey query-vector cache,
the pool default and the cache counters (TIN-9053).

Jess, December 10 2026, on the searxng-cache caller row (1 in flight, 120 a
minute): "Keep caps, fix the client"."""

from __future__ import annotations

import email.utils
import http.server
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).absolute().parent))

from fakes import FakeDB, FakeGateway, FakeValkey, axis  # noqa: E402

from xoxd_search import cache, counters, embed, vectors  # noqa: E402
from xoxd_search.config import Config  # noqa: E402
from xoxd_search.embed import EmbedClient, parse_retry_after  # noqa: E402

URL = "https://models-switch.models.svc:8443/v1/embeddings"


def params(q="rust async", page=1, cats="general"):
    return cache.SearchParams(q, cats, "en", page, 0)


class GatedGateway(FakeGateway):
    """Holds every call until ``gate`` is set."""

    def __init__(self, table):
        super().__init__(table)
        self.gate = threading.Event()
        self.entered = threading.Event()

    def __call__(self, url, body, headers, timeout):
        self.entered.set()
        self.gate.wait(5)
        return super().__call__(url, body, headers, timeout)


class BrokenValkey:
    """Every call fails, as a Valkey that went away does."""

    def __init__(self):
        self.calls = 0

    def get(self, key):
        self.calls += 1
        raise ConnectionError("valkey down")

    def setex(self, key, ttl, value):
        self.calls += 1
        raise ConnectionError("valkey down")


def until(cond, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


# --- Retry-After and the failure pause -----------------------------------------


def test_retry_after_reads_seconds_and_http_dates():
    assert parse_retry_after("7") == 7.0
    assert parse_retry_after(" 0 ") == 0.0
    assert parse_retry_after(None) is None
    assert parse_retry_after("") is None
    assert parse_retry_after("soon") is None
    assert parse_retry_after("-3") is None
    date = email.utils.formatdate(1_000_030, usegmt=True)
    assert parse_retry_after(date, now=lambda: 1_000_000) == pytest.approx(30.0)
    assert parse_retry_after(date, now=lambda: 2_000_000) == 0.0


def test_a_429_honours_retry_after_and_never_pauses_the_client():
    now = [100.0]
    gw = FakeGateway({"q": axis(1)})
    emb = EmbedClient(Config(embed_url=URL), transport=gw, clock=lambda: now[0])
    for _ in range(EmbedClient.PAUSE_AFTER * 3):
        gw.refuse.append((429, 5.0))
        assert emb.embed_result("q") == (None, embed.SKIP_REFUSED)
        sent = len(gw.requests)
        now[0] += 4.9
        # Inside the window nothing is sent.
        assert emb.embed_result("q") == (None, embed.SKIP_REFUSED)
        assert len(gw.requests) == sent
        now[0] += 0.2
    assert emb._failures == 0 and not emb.paused
    assert emb.embed("q") is not None


def test_retry_after_is_capped_and_a_bare_429_waits_one_second():
    now = [0.0]
    gw = FakeGateway({"q": axis(1)})
    emb = EmbedClient(Config(embed_url=URL, embed_retry_after_max=30.0), transport=gw, clock=lambda: now[0])
    gw.refuse.append((429, 3600.0))
    assert emb.embed("q") is None
    now[0] += 29.0
    assert emb.refused and emb.embed("q") is None and len(gw.requests) == 1
    now[0] += 1.5
    gw.refuse.append((429, None))
    assert emb.embed("q") is None and len(gw.requests) == 2
    now[0] += 0.5
    assert emb.embed("q") is None and len(gw.requests) == 2
    now[0] += EmbedClient.REFUSAL_PAUSE
    assert emb.embed("q") is not None and len(gw.requests) == 3


def test_a_503_honours_retry_after_and_still_counts_as_a_failure():
    now = [0.0]
    gw = FakeGateway({"q": axis(1)})
    emb = EmbedClient(Config(embed_url=URL), transport=gw, clock=lambda: now[0])
    for _ in range(EmbedClient.PAUSE_AFTER - 1):
        gw.refuse.append((503, 2.0))
        assert emb.embed_result("q") == (None, embed.SKIP_FAILED)
        now[0] += 1.0
        assert emb.embed_result("q") == (None, embed.SKIP_REFUSED)
        now[0] += 1.1
    assert not emb.paused
    gw.refuse.append((503, 2.0))
    assert emb.embed_result("q") == (None, embed.SKIP_FAILED)
    assert emb.paused and len(gw.requests) == EmbedClient.PAUSE_AFTER
    assert emb.embed_result("q") == (None, embed.SKIP_PAUSED)


def _refusing_server(status, retry_after):
    hits = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            hits.append(self.path)
            out = b'{"error": "rate limited"}'
            self.send_response(status)
            if retry_after is not None:
                self.send_header("Retry-After", retry_after)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *args):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, hits


def test_the_http_transport_reads_retry_after_from_a_429():
    srv, hits = _refusing_server(429, "2")
    try:
        cfg = Config(embed_url=f"http://127.0.0.1:{srv.server_address[1]}/v1/embeddings", embed_timeout=2.0)
        emb = EmbedClient(cfg)
        assert emb.embed_result("hello") == (None, embed.SKIP_REFUSED)
        assert emb.refused and emb._failures == 0
        assert emb.embed("hello") is None and len(hits) == 1
    finally:
        srv.shutdown()


# --- in-flight limit and shared calls -----------------------------------------------


def test_a_call_past_the_in_flight_limit_is_skipped_at_once():
    gw = GatedGateway({"a": axis(1), "b": axis(2)})
    emb = EmbedClient(Config(embed_url=URL, embed_timeout=5.0), transport=gw)
    got = []
    first = threading.Thread(target=lambda: got.append(emb.embed("a")))
    first.start()
    assert gw.entered.wait(5)
    t0 = time.monotonic()
    assert emb.embed_result("b") == (None, embed.SKIP_INFLIGHT)
    assert time.monotonic() - t0 < 0.05
    gw.gate.set()
    first.join(5)
    assert got[0] is not None and len(gw.requests) == 1
    # The slot is free again.
    assert emb.embed("b") is not None


def test_the_in_flight_limit_is_configurable():
    gw = GatedGateway({"a": axis(1), "b": axis(2), "c": axis(3)})
    emb = EmbedClient(Config(embed_url=URL, embed_timeout=5.0, embed_max_inflight=2), transport=gw)
    threads = [threading.Thread(target=emb.embed, args=(q,)) for q in ("a", "b")]
    for th in threads:
        th.start()
    assert until(lambda: len(emb._inflight) == 2)
    assert emb.embed_result("c") == (None, embed.SKIP_INFLIGHT)
    gw.gate.set()
    for th in threads:
        th.join(5)
    assert len(gw.requests) == 2


def test_identical_queries_in_flight_share_one_call():
    gw = GatedGateway({"rust async": axis(4)})
    emb = EmbedClient(Config(embed_url=URL, embed_timeout=5.0), transport=gw)
    got = []
    threads = [threading.Thread(target=lambda: got.append(emb.embed(" rust   async "))) for _ in range(5)]
    threads[0].start()
    assert gw.entered.wait(5)
    for th in threads[1:]:
        th.start()
    assert until(lambda: len(emb._inflight) == 1)
    gw.gate.set()
    for th in threads:
        th.join(5)
    assert len(gw.requests) == 1
    assert len(got) == 5 and all(v == pytest.approx(axis(4)) for v in got)


def test_a_busy_slot_costs_the_search_no_wait_under_the_budget():
    gw = GatedGateway({"a": axis(1), "b": axis(2)})
    cfg = Config(embed_url=URL, embed_timeout=5.0, embed_request_budget=0.25)
    rc = cache.ResultCache(FakeDB(), EmbedClient(cfg, transport=gw), cfg)
    first = rc.lookup(params("a"))
    assert first.pending is not None
    t0 = time.monotonic()
    second = rc.lookup(params("b"))
    assert time.monotonic() - t0 < 0.2
    assert second.kind == "miss" and second.pending is None
    snap = rc.counters.snapshot()
    assert snap[counters.SKIP_LATE] == 1 and snap[counters.SKIP_INFLIGHT] == 1
    gw.gate.set()
    assert until(lambda: first.pending.done())


def test_a_refused_embed_is_counted_and_the_search_does_not_wait():
    gw = FakeGateway({"a": axis(1)})
    cfg = Config(embed_url=URL, embed_request_budget=0.25)
    rc = cache.ResultCache(FakeDB(), EmbedClient(cfg, transport=gw), cfg)
    gw.refuse.append((429, 10.0))
    assert rc.lookup(params("a")).kind == "miss"
    t0 = time.monotonic()
    assert rc.lookup(params("a")).kind == "miss"
    assert time.monotonic() - t0 < 0.1
    assert len(gw.requests) == 1
    assert rc.counters.snapshot()[counters.SKIP_REFUSED] == 2


# --- query vectors in Valkey ---------------------------------------------------------


def _pod(valkey, gw, **kw):
    cfg = Config(embed_url=URL, **kw)
    rc = cache.ResultCache(FakeDB(), EmbedClient(cfg, transport=gw), cfg)
    rc.use_valkey(valkey)
    return rc


def test_a_repeat_on_the_other_pod_needs_no_embed_call():
    valkey = FakeValkey()
    gw1, gw2 = FakeGateway({"rust async": axis(5)}), FakeGateway({"rust async": axis(5)})
    pod1, pod2 = _pod(valkey, gw1), _pod(valkey, gw2)
    assert pod1.lookup(params()).embedding == pytest.approx(axis(5))
    # Page 2 has its own exact key, so only the vector can be shared.
    found = pod2.lookup(params("  rust  async", page=2))
    assert found.embedding == pytest.approx(axis(5), abs=1e-3)
    assert len(gw1.requests) == 1 and gw2.requests == []
    assert pod2.counters.snapshot()[counters.VECTOR_HIT] == 1


def test_the_vector_key_holds_no_query_text_and_the_value_is_float16():
    valkey = FakeValkey()
    _pod(valkey, FakeGateway({"Somali query text": axis(6)})).lookup(params("Somali query text"))
    ((key, (ttl, value)),) = valkey.data.items()
    assert key == vectors.vector_key("bge-m3-q8_0", "Somali query text")
    assert key.startswith("xoxd:qvec:v1:") and "somali" not in key.lower()
    assert ttl == 900 and isinstance(value, bytes) and len(value) == 2 * 1024
    assert vectors.vector_key("other-model", "Somali query text") != key


def test_a_late_vector_still_reaches_valkey():
    valkey = FakeValkey()
    gw = GatedGateway({"slow": axis(7)})
    rc = _pod(valkey, gw, embed_timeout=5.0, embed_request_budget=0.05)
    found = rc.lookup(params("slow"))
    assert found.pending is not None and valkey.data == {}
    gw.gate.set()
    assert until(lambda: len(valkey.data) == 1)


def test_valkey_down_embeds_as_before():
    gw = FakeGateway({"q": axis(8)})
    broken = BrokenValkey()
    rc = _pod(broken, gw)
    found = rc.lookup(params("q"))
    assert found.embedding == pytest.approx(axis(8)) and len(gw.requests) == 1
    assert broken.calls == 2  # one get, one setex, both failed open


def test_a_bad_stored_value_is_ignored():
    valkey = FakeValkey()
    gw = FakeGateway({"q": axis(9)})
    rc = _pod(valkey, gw)
    valkey.setex(vectors.vector_key("bge-m3-q8_0", "q"), 900, b"\x00" * 10)
    assert rc.lookup(params("q")).embedding == pytest.approx(axis(9))
    assert len(gw.requests) == 1
    assert vectors.unpack(vectors.pack([0.0] * 1024), 1024) is None


def test_the_vector_cache_is_off_at_ttl_zero_or_without_valkey():
    gw = FakeGateway({"q": axis(1)})
    assert _pod(FakeValkey(), gw, embed_vector_ttl=0).vectors is None
    assert _pod(None, gw).vectors is None
    rc = cache.ResultCache(FakeDB(), None, Config())
    rc.use_valkey(FakeValkey())
    assert rc.vectors is None


def test_the_plugin_hands_valkey_to_the_cache():
    root = Path(__file__).absolute().parents[1]
    plugin = (root / "third_party/searxng/searx/plugins/pg_cache.py").read_text()
    assert "cache.use_valkey(valkey)" in plugin
    assert plugin.index("cache.use_valkey(") < plugin.index("cache.lookup(params)")


# --- counters ---------------------------------------------------------------------


def test_counters_log_one_line_per_interval():
    now = [0.0]
    lines = []
    c = counters.Counters(60.0, clock=lambda: now[0], sink=lines.append)
    c.add(counters.EXACT_HIT)
    c.add(counters.MISS)
    c.add(counters.SKIP_INFLIGHT)
    assert lines == []
    now[0] = 61.0
    c.add(counters.SEMANTIC_HIT)
    assert len(lines) == 1
    assert "exact_hit=1 semantic_hit=1 miss=1 skip_late=0 skip_inflight=1" in lines[0]
    assert lines[0].endswith("hit_rate=0.667")
    assert c.snapshot()[counters.EXACT_HIT] == 0
    off = counters.Counters(0.0, clock=lambda: now[0], sink=lines.append)
    now[0] = 10_000.0
    off.add(counters.MISS)
    assert len(lines) == 1


def test_lookups_count_exact_semantic_and_miss():
    gw = FakeGateway({"rust async": axis(1), "async rust": axis(1, tilt=0.2, j=2), "cats": axis(3)})
    cfg = Config(embed_url=URL)
    rc = cache.ResultCache(FakeDB(), EmbedClient(cfg, transport=gw), cfg)
    rc.store(params("rust async"), [{"url": "https://tokio.test"}], None)
    assert rc.lookup(params("rust async")).kind == "exact"
    assert rc.lookup(params("async rust")).kind == "semantic"
    assert rc.lookup(params("cats")).kind == "miss"
    snap = rc.counters.snapshot()
    assert (snap[counters.EXACT_HIT], snap[counters.SEMANTIC_HIT], snap[counters.MISS]) == (1, 1, 1)


def test_a_dropped_store_is_counted():
    gate = threading.Event()
    cfg = Config(cache_store_async=True, background_backlog=1)
    rc = cache.ResultCache(FakeDB(), None, cfg)
    rc._stores.submit(gate.wait, 5)  # hold the only slot
    assert not rc.store(params(), [{"url": "https://a.test"}], None)
    assert rc.counters.snapshot()[counters.STORE_DROPPED] == 1
    gate.set()


# --- config and the pool default ------------------------------------------------------


def test_new_settings_read_the_env_with_their_defaults():
    cfg = Config.from_env({})
    assert (cfg.embed_max_inflight, cfg.embed_retry_after_max, cfg.embed_vector_ttl, cfg.counter_interval) == (
        1,
        30.0,
        900,
        300.0,
    )
    cfg = Config.from_env(
        {
            "XOXD_EMBED_MAX_INFLIGHT": "2",
            "XOXD_EMBED_RETRY_AFTER_MAX": "10",
            "XOXD_EMBED_VECTOR_TTL": "0",
            "XOXD_COUNTER_INTERVAL": "60",
        }
    )
    assert (cfg.embed_max_inflight, cfg.embed_retry_after_max, cfg.embed_vector_ttl, cfg.counter_interval) == (
        2,
        10.0,
        0,
        60.0,
    )
    for bad in (
        {"XOXD_EMBED_MAX_INFLIGHT": "0"},
        {"XOXD_EMBED_RETRY_AFTER_MAX": "0"},
        {"XOXD_EMBED_VECTOR_TTL": "-1"},
    ):
        with pytest.raises(ValueError):
            Config.from_env(bad)


def test_the_pool_defaults_to_one_connection_per_request_thread():
    assert Config.from_env({"GRANIAN_BLOCKING_THREADS": "16"}).pg_pool_max == 16
    assert Config.from_env({"GRANIAN_BLOCKING_THREADS": "16", "XOXD_PG_POOL_MAX": "8"}).pg_pool_max == 8
    assert Config.from_env({"GRANIAN_BLOCKING_THREADS": "many"}).pg_pool_max == 5
    assert Config.from_env({"GRANIAN_BLOCKING_THREADS": "0"}).pg_pool_max == 5
    from xoxd_search import runtime

    cfg = Config.from_env({"GRANIAN_BLOCKING_THREADS": "16"})
    assert runtime.pool_sizing_note(cfg, 16) is None
