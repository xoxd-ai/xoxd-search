# SPDX-License-Identifier: AGPL-3.0-or-later
"""Typeahead: cached queries, bge-m3 neighbours, SearXNG autocomplete, Valkey (TIN-8889)."""

from __future__ import annotations

import json
import logging
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).absolute().parent))

from fakes import FakeDB, FakeGateway, FakeValkey, ReadOnlyValkey, axis  # noqa: E402

from xoxd_search import cache, clients, suggest  # noqa: E402
from xoxd_search.config import Config  # noqa: E402
from xoxd_search.embed import EmbedClient  # noqa: E402

URL = "https://models-switch.models.svc:8443/v1/embeddings"


def askers(db):
    """The Valkey that holds the distinct askers of the queries seeded in db."""
    if not hasattr(db, "vk"):
        db.vk = FakeValkey()
    return db.vk


def seed(db, query, hits, vec=None, lang="en", safe=0):
    """Cache ``query`` as searched by ``hits`` different clients."""
    p = cache.SearchParams(query, "general", lang, 1, safe)
    cache.ResultCache(db, None, Config()).store(p, [{"url": "u"}], vec)
    if vec is not None:
        db.rows[p.key]["model"] = "bge-m3-q8_0"
    db.rows[p.key]["hits"] = hits
    counter = clients.ClientCounter(askers(db))
    for i in range(hits):
        counter.record(query, f"198.51.100.{i}")


def make(db=None, valkey=None, table=None, **kw):
    """valkey=None uses the seeded askers; valkey=False means no Valkey."""
    if valkey is None and db is not None:
        valkey = askers(db)
    cfg = Config(embed_url=URL if table is not None else "", **kw)
    emb = EmbedClient(cfg, transport=FakeGateway(table)) if table is not None else None
    return suggest.Suggester(cfg, pool=db, valkey=valkey or None, embedder=emb)


def test_like_prefix_escapes_wildcards():
    assert suggest.like_prefix("50%_off\\") == "50\\%\\_off\\\\%"
    assert suggest.like_prefix("Rust") == "rust%"


def test_merge_dedupes_case_insensitively_and_drops_the_typed_text():
    assert suggest.merge("rust", ["Rust", "rust lang", "RUST LANG"], ["rust  book"], limit=8) == [
        "rust lang",
        "rust book",
    ]
    assert suggest.merge("a", ["b", "c", "d"], limit=2) == ["b", "c"]


def test_prefix_source_needs_min_hits_and_orders_by_hits():
    db = FakeDB()
    seed(db, "rust async", 5)
    seed(db, "rust book", 9)
    seed(db, "rust secret thing", 1)  # one client only: never offered
    seed(db, "python", 50)
    assert make(db).suggest("rust", "en") == ["rust book", "rust async"]


def test_safe_search_and_language_filter_cached_queries():
    db = FakeDB()
    seed(db, "night photos", 4, safe=0)
    seed(db, "night sky", 4, safe=2)
    seed(db, "night train", 4, lang="de")
    s = make(db)
    assert s.suggest("night", "en", safesearch=2) == ["night sky"]
    assert set(s.suggest("night", "en", safesearch=0)) == {"night photos", "night sky"}


def test_short_text_and_disabled_return_nothing():
    db = FakeDB()
    seed(db, "a thing", 9)
    assert make(db).suggest("a") == []
    assert make(db, suggest_enabled=False).suggest("a thing x") == []


def test_neighbours_come_last_and_only_from_four_characters():
    db = FakeDB()
    seed(db, "tokio runtime", 3, vec=axis(1))
    seed(db, "unrelated", 3, vec=axis(9))
    table = {"async rust": axis(1, tilt=0.3, j=2), "asy": axis(1)}
    s = make(db, table=table)
    assert s.suggest("async rust", "en") == ["tokio runtime"]
    assert s.suggest("asy", "en") == []  # under four characters: no embedding call
    gw = s.embedder._transport
    assert [r[1]["input"] for r in gw.requests] == [["async rust"]]


SMALL_URL = "https://models-switch.models.svc:8443/v1/embeddings?space=suggest"


def seed_small(db, query, hits, svec, vec=None):
    """Cache ``query`` with a vector in the typeahead's small space."""
    seed(db, query, hits, vec=vec)
    row = db.rows[cache.SearchParams(query, "general", "en", 1, 0).key]
    row["svec"], row["smodel"] = svec, "multilingual-e5-small"


def make_small(db, small_table, big_table=None, **kw):
    cfg = Config(embed_url=URL if big_table is not None else "", suggest_embed_url=SMALL_URL, **kw)
    big = EmbedClient(cfg, transport=FakeGateway(big_table)) if big_table is not None else None
    small = EmbedClient(
        cfg.suggest_embed_config(), transport=FakeGateway(small_table), prefix=cfg.suggest_embed_prefix
    )
    return suggest.Suggester(cfg, pool=db, valkey=askers(db), embedder=big, suggest_embedder=small)


def test_small_space_answers_the_neighbours_when_it_is_set():
    db = FakeDB()
    # Near in the small space, far in bge-m3: only the small space may offer it.
    seed_small(db, "tokio runtime", 3, svec=axis(1, dims=384), vec=axis(9))
    # Near in bge-m3 with no small vector: the small space never offers it.
    seed(db, "async book", 3, vec=axis(1))
    small = {"query: async rust": axis(1, dims=384, tilt=0.3, j=2)}
    big = {"async rust": axis(1, tilt=0.3, j=2)}
    s = make_small(db, small, big)
    assert s.suggest("async rust", "en") == ["tokio runtime"]
    sent = s.suggest_embedder._transport.requests
    assert [(r[0], r[1]) for r in sent] == [
        (SMALL_URL, {"model": "multilingual-e5-small", "input": ["query: async rust"]})
    ]
    assert s.embedder._transport.requests == []  # bge-m3 is not asked per keystroke
    assert suggest.SUGGEST_NEIGHBOUR_SQL in db.statements and suggest.NEIGHBOUR_SQL not in db.statements


def test_small_space_has_its_own_threshold_and_model_filter():
    db = FakeDB()
    seed_small(db, "tokio runtime", 3, svec=axis(1, dims=384))
    seed_small(db, "old space row", 3, svec=axis(1, dims=384))
    db.rows[cache.SearchParams("old space row", "general", "en", 1, 0).key]["smodel"] = "some-other-model"
    table = {"query: async rust": axis(1, dims=384, tilt=0.6, j=2)}  # cosine distance 0.14
    assert make_small(db, table).suggest("async rust", "en") == []  # default 0.1
    db.vk.data.clear()
    assert make_small(db, table, suggest_embed_threshold=0.2).suggest("async rust", "en") == ["tokio runtime"]


def test_small_space_refuses_a_vector_of_the_wrong_size():
    db = FakeDB()
    seed_small(db, "tokio runtime", 3, svec=axis(1, dims=384))
    assert make_small(db, {"query: async rust": axis(1)}).suggest("async rust", "en") == []


def test_without_the_small_url_the_neighbours_use_bge_m3_as_before():
    cfg = Config.from_env({"XOXD_EMBED_URL": URL})
    assert not cfg.suggest_embedding_enabled
    db = FakeDB()
    seed(db, "tokio runtime", 3, vec=axis(1))
    s = make(db, table={"async rust": axis(1, tilt=0.3, j=2)})
    assert s.suggest_embedder is None
    assert s.suggest("async rust", "en") == ["tokio runtime"]
    assert suggest.NEIGHBOUR_SQL in db.statements and suggest.SUGGEST_NEIGHBOUR_SQL not in db.statements


def test_upstream_is_merged_between_prefix_and_neighbours():
    db = FakeDB()
    seed(db, "rust async", 3, vec=axis(1))
    seed(db, "tokio", 3, vec=axis(1, tilt=0.1, j=4))
    table = {"rust": axis(1, tilt=0.05, j=3)}
    s = make(db, table=table)
    got = s.suggest("rust", "en", upstream=lambda q, lang: ["rust lang", "Rust Async"])
    assert got == ["rust async", "rust lang", "tokio"]


def test_upstream_failure_or_slowness_does_not_fail_the_list():
    db = FakeDB()
    seed(db, "rust async", 3)

    def boom(q, lang):
        raise RuntimeError("backend down")

    def slow(q, lang):
        time.sleep(2)
        return ["late"]

    s = make(db, suggest_upstream_timeout=0.1, embed_timeout=0.1)
    assert s.suggest("rust", "en", upstream=boom) == ["rust async"]
    assert s.suggest("rust", "en", upstream=slow) == ["rust async"]


def test_valkey_holds_the_list_under_a_hash_not_the_query():
    db = FakeDB()
    seed(db, "rust async", 3)
    vk = askers(db)
    s = make(db, valkey=vk, suggest_cache_ttl=120)
    assert s.suggest("rust", "en") == ["rust async"]
    (key,) = vk.data
    assert "rust" not in key and key.startswith("xoxd:suggest:v1:l:en:0:")
    ttl, value = vk.data[key]
    assert ttl == 120 and json.loads(value) == ["rust async"]

    n = len(db.statements)
    assert s.suggest("rust", "en") == ["rust async"]
    assert len(db.statements) == n  # answered from Valkey

    # A list built with the autocomplete backend is cached apart from the local one.
    s.suggest("rust", "en", upstream=lambda q, lang: ["rust lang"])
    assert any(k.startswith("xoxd:suggest:v1:u:") for k in vk.data)


def test_broken_valkey_hides_cached_queries():
    class Broken:
        def get(self, key):
            raise ConnectionError

        def setex(self, *a):
            raise ConnectionError

    db = FakeDB()
    seed(db, "rust async", 3)
    # No distinct-asker count can be read, so cached queries stay hidden
    # (fail closed); the autocomplete backend still answers.
    assert make(db, valkey=Broken()).suggest("rust", "en") == []
    assert make(db, valkey=Broken()).suggest("rust", "en", upstream=lambda q, lang: ["rust lang"]) == ["rust lang"]


def test_opensearch_reply_is_the_shape_the_client_reads():
    body = json.loads(suggest.opensearch_reply("ru", ["rust", "ruby"]))
    assert body == ["ru", ["rust", "ruby"]]
    assert body[1] == ["rust", "ruby"]  # the SearXNG client reads o[1]


def test_no_database_means_upstream_only():
    s = make(None)
    assert s.suggest("rust", upstream=lambda q, lang: ["rust lang"]) == ["rust lang"]


def test_one_client_repeating_a_search_is_never_offered():
    """The verify-lane blocker: hit_count counted repeats, not people."""
    db = FakeDB()
    p = cache.SearchParams("my private thing", "general", "en", 1, 0)
    rc = cache.ResultCache(db, None, Config())
    rc.store(p, [{"url": "u"}], None)
    counter = clients.ClientCounter(askers(db))
    for _ in range(5):  # reload, back, paging: the same client
        rc.lookup(p)
        counter.record("my private thing", "203.0.113.7")
    assert db.rows[p.key]["hits"] == 5
    assert make(db).suggest("my priv", "en") == []

    counter.record("My  Private thing ", "203.0.113.8")  # a second person, same text
    db.vk.data.clear()  # the 300-second suggestion cache still holds the empty answer
    assert make(db).suggest("my priv", "en") == ["my private thing"]


def test_without_valkey_no_cached_query_and_no_embedding_call():
    db = FakeDB()
    seed(db, "tokio runtime", 3, vec=axis(1))
    s = make(db, valkey=False, table={"tokio run": axis(1)})
    assert s.suggest("tokio run", "en") == []
    assert s.embedder._transport.requests == []


def test_asker_keys_hold_neither_the_query_nor_the_address():
    vk = FakeValkey()
    counter = clients.ClientCounter(vk)
    counter.record("rust async", "203.0.113.7")
    counter.record("rust async", "203.0.113.7")
    ((key, members),) = vk.sets.items()
    assert "rust" not in key and key.startswith(clients.CLIENTS_PREFIX)
    assert members and all("203.0.113" not in m for m in members)
    assert counter.count("Rust  Async") == 1
    assert vk.expiries[key] == 30 * 86400


def test_rate_limiter_caps_each_client_per_minute():
    vk = FakeValkey()
    rl = clients.RateLimiter(vk, per_minute=3)
    assert [rl.allow("203.0.113.7", now=600) for _ in range(4)] == [True, True, True, False]
    assert rl.allow("203.0.113.8", now=600)  # another client has its own window
    assert rl.allow("203.0.113.7", now=660)  # the next minute starts again
    assert not any("203.0.113" in k for k in vk.counters)
    assert not clients.RateLimiter(None, per_minute=3).allow("203.0.113.7")

    class Broken:
        def set(self, *a, **k):
            raise ConnectionError

    assert not clients.RateLimiter(Broken(), per_minute=3).allow("203.0.113.7")


@pytest.mark.parametrize("salt", [True, False])
def test_rate_limiter_lets_requests_through_when_valkey_refuses_writes(salt):
    # TIN-9053: /suggest answered 429 to everyone while Valkey refused writes.
    # It now answers without the limiter state, as search does without Valkey.
    rl = clients.RateLimiter(ReadOnlyValkey(salt=salt), per_minute=1)
    assert [rl.allow("203.0.113.7", now=600) for _ in range(3)] == [True, True, True]
    # A timeout or a dropped connection still refuses.

    class Down(FakeValkey):
        def incr(self, key):
            raise TimeoutError

    assert not clients.RateLimiter(Down(), per_minute=1).allow("203.0.113.7")


class ResponseError(Exception):
    """valkey.exceptions.ResponseError, matched by class name as in clients."""


class OutOfMemoryError(ResponseError):
    pass


class NoPermissionError(ResponseError):
    pass


def _refusing(exc):
    class Refusing(FakeValkey):
        def incr(self, key):
            raise exc

    return Refusing()


# What valkey-py 6.1.1 raises for each reply (valkey/_parsers/base.py): OOM
# becomes OutOfMemoryError without its code, MISCONF stays a ResponseError
# with its code.
REFUSED = [
    OutOfMemoryError("command not allowed when used memory > 'maxmemory'."),
    ResponseError("MISCONF Valkey is configured to save RDB snapshots, but it's currently unable to persist to disk."),
    ResponseError("READONLY You can't write against a read only replica."),
]
NOT_REFUSED = [
    NoPermissionError("this user has no permissions to run the 'incr' command"),
    ResponseError("WRONGTYPE Operation against a key holding the wrong kind of value"),
    ResponseError("ERR value is not an integer or out of range"),
    ResponseError(""),
    TimeoutError("Timeout reading from socket"),
]


@pytest.mark.parametrize("exc", REFUSED, ids=lambda e: type(e).__name__ + ":" + str(e)[:8])
def test_rate_limiter_fails_open_only_on_readonly_misconf_and_oom(exc, caplog, monkeypatch):
    monkeypatch.setattr(clients.RateLimiter, "_last_refusal_warning", None)
    rl = clients.RateLimiter(_refusing(exc), per_minute=1)
    with caplog.at_level(logging.WARNING, logger="xoxd_search.clients"):
        assert [rl.allow("203.0.113.7", now=600) for _ in range(3)] == [True, True, True]
    # The limit is off, so an operator sees it: one warning, not one per request.
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1, warnings
    assert "rate limit off" in warnings[0].getMessage()
    assert type(exc).__name__ in warnings[0].getMessage()
    assert "203.0.113" not in caplog.text


@pytest.mark.parametrize("exc", NOT_REFUSED, ids=lambda e: type(e).__name__ + ":" + str(e)[:8])
def test_rate_limiter_refuses_on_every_other_error(exc, caplog):
    # NOPERM from an ACL mistake or WRONGTYPE from a key collision must not
    # turn the limit off without a sign.
    with caplog.at_level(logging.WARNING, logger="xoxd_search.clients"):
        assert not clients.RateLimiter(_refusing(exc), per_minute=1).allow("203.0.113.7", now=600)
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_rate_limiter_warns_again_after_the_interval(caplog, monkeypatch):
    monkeypatch.setattr(clients.RateLimiter, "_last_refusal_warning", None)
    clock = [1000.0]
    monkeypatch.setattr(clients.time, "monotonic", lambda: clock[0])
    rl = clients.RateLimiter(ReadOnlyValkey(), per_minute=1)
    with caplog.at_level(logging.WARNING, logger="xoxd_search.clients"):
        rl.allow("a", now=600)
        clock[0] += clients.REFUSAL_WARN_INTERVAL - 1
        rl.allow("a", now=600)
        clock[0] += 2
        rl.allow("a", now=600)
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 2


# --- G9: one shared deadline, pipelined pfcount ----------------------------------


def test_sources_share_one_deadline_instead_of_waiting_in_turn():
    db = FakeDB()
    seed(db, "rust async", 3)

    def slow(q, lang):
        time.sleep(1.5)
        return ["late"]

    s = make(db, suggest_upstream_timeout=0.3, embed_timeout=0.3)
    real_prefix = s._prefix

    def slow_prefix(*a):
        time.sleep(1.5)
        return real_prefix(*a)

    s._prefix = slow_prefix
    started = time.monotonic()
    assert s.suggest("rust", "en", upstream=slow) == []
    # Two slow sources at 0.5 seconds each in turn would take 1 second.
    assert time.monotonic() - started < 0.8


def test_a_list_missing_a_late_source_is_not_kept_in_valkey():
    db = FakeDB()
    seed(db, "rust async", 3)
    vk = askers(db)

    def slow(q, lang):
        time.sleep(1.0)
        return ["late"]

    s = make(db, suggest_upstream_timeout=0.1, embed_timeout=0.1)
    assert s.suggest("rust", "en", upstream=slow) == ["rust async"]
    assert not any(k.startswith("xoxd:suggest:v1:") for k in vk.data)
    assert s.suggest("rust", "en") == ["rust async"]
    assert any(k.startswith("xoxd:suggest:v1:l:") for k in vk.data)


def test_distinct_asker_counts_take_one_pipelined_round_trip():
    db = FakeDB()
    for i in range(20):
        seed(db, f"rust {i:02d}", 3)
    vk = askers(db)
    vk.round_trips = 0
    got = make(db, suggest_limit=8).suggest("rust", "en")
    assert len(got) == 8
    assert vk.round_trips == 1


def test_counts_without_a_pipeline_or_with_a_broken_one():
    class NoPipe(FakeValkey):
        pipeline = None

    vk = NoPipe()
    counter = clients.ClientCounter(vk)
    counter.record("a", "198.51.100.1")
    assert counter.counts(["a", "b"]) == [1, 0]

    class BrokenPipe(FakeValkey):
        def pipeline(self, transaction=True):
            raise ConnectionError("valkey down")

    assert clients.ClientCounter(BrokenPipe()).counts(["a", "b"]) == [0, 0]
    assert clients.ClientCounter(None).counts(["a"]) == [0]


# --- the small embedder down or slow: lexical suggestions only -------------------


def test_small_embedder_down_leaves_prefix_matches_and_no_error():
    db = FakeDB()
    seed_small(db, "rust async", 3, svec=axis(1, dims=384))
    seed_small(db, "tokio runtime", 3, svec=axis(1, dims=384))
    s = make_small(db, {}, big_table={})
    s.suggest_embedder._transport.fail = True
    for text in ("rust", "rust a", "rust as", "rust asy"):
        assert s.suggest(text, "en") == ["rust async"]
    # Three failures pause the client, so the fourth keystroke sends nothing.
    assert len(s.suggest_embedder._transport.requests) == 3
    assert s.suggest_embedder.paused
    assert s.embedder._transport.requests == []  # never a fallback to bge-m3
    # A list without its neighbours is not kept, so it is not served after recovery.
    assert not any(k.startswith("xoxd:suggest:v1:") for k in db.vk.data)


class SlowGateway(FakeGateway):
    """A gateway that answers, but only after ``seconds``, past any deadline."""

    def __init__(self, table, seconds):
        super().__init__(table)
        self.seconds = seconds

    def __call__(self, url, body, headers, timeout):
        time.sleep(self.seconds)
        return super().__call__(url, body, headers, timeout)


def test_slow_small_embedder_is_bounded_and_never_starves_the_prefix_source():
    db = FakeDB()
    seed_small(db, "rust async", 3, svec=axis(1, dims=384))
    s = make_small(db, {}, suggest_embed_timeout=0.1)
    s.suggest_embedder._transport = SlowGateway({"query: rust": axis(1, dims=384)}, seconds=0.8)
    # More hung embed calls than the neighbour pool has workers.
    for _ in range(10):
        started = time.monotonic()
        assert s.suggest("rust", "en") == ["rust async"]
        # The neighbours wait at most the embed deadline plus the SQL margin.
        assert time.monotonic() - started < 0.1 + suggest.NEIGHBOUR_SQL_MARGIN + 0.25
    assert not any(k.startswith("xoxd:suggest:v1:") for k in db.vk.data)
    # Let the hung calls finish before the next test: all four workers must
    # be free at once to pass the barrier.
    gate = threading.Barrier(4, timeout=30)
    for fut in [suggest._NEIGHBOUR_POOL.submit(gate.wait) for _ in range(4)]:
        fut.result(timeout=30)


def test_expired_rows_are_never_offered():
    db = FakeDB()
    seed(db, "rust async", 3, vec=axis(1))
    seed_small(db, "rust tokio", 3, svec=axis(1, dims=384), vec=axis(1))
    for row in db.rows.values():
        row["live"] = False
    assert "expires_at > NOW()" in suggest.PREFIX_SQL
    assert "expires_at > NOW()" in suggest.NEIGHBOUR_SQL
    assert "expires_at > NOW()" in suggest.SUGGEST_NEIGHBOUR_SQL
    assert make(db).suggest("rust", "en") == []
    assert make(db, table={"rust asynchronous": axis(1)}).suggest("rust asynchronous", "en") == []
    small = make_small(db, {"query: rust asynchronous": axis(1, dims=384)})
    assert small.suggest("rust asynchronous", "en") == []


def test_a_list_in_valkey_answers_without_an_embed_call():
    db = FakeDB()
    seed(db, "tokio runtime", 3, vec=axis(1))
    s = make(db, table={"async rust": axis(1, tilt=0.3, j=2)})
    assert s.suggest("async rust", "en") == ["tokio runtime"]
    gw = s.embedder._transport
    assert len(gw.requests) == 1
    for _ in range(3):
        assert s.suggest("async rust", "en") == ["tokio runtime"]
    assert len(gw.requests) == 1
