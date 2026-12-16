# SPDX-License-Identifier: AGPL-3.0-or-later
"""Search latency: cache hits that answer, the embed budget, the background
store and the overall deadline (TIN-8889)."""

from __future__ import annotations

import ast
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).absolute().parent))

from fakes import FakeDB, FakeGateway, axis  # noqa: E402

from xoxd_search import cache, counters  # noqa: E402
from xoxd_search.config import Config  # noqa: E402
from xoxd_search.embed import EmbedClient  # noqa: E402

ROOT = Path(__file__).absolute().parents[1]
SEARX = ROOT / "third_party" / "searxng" / "searx"
URL = "https://models-switch.models.svc:8443/v1/embeddings"


def params(q="rust async"):
    return cache.SearchParams(q, "general", "en", 1, 0)


class SlowGateway(FakeGateway):
    """Answers after ``delay`` seconds, or once ``gate`` is set."""

    def __init__(self, table, delay=0.0, gate: threading.Event | None = None):
        super().__init__(table)
        self.delay = delay
        self.gate = gate

    def __call__(self, url, body, headers, timeout):
        if self.gate is not None:
            self.gate.wait(5)
        else:
            time.sleep(self.delay)
        return super().__call__(url, body, headers, timeout)


def until(cond, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


def make(gw, **kw):
    cfg = Config(embed_url=URL, **kw)
    db = FakeDB()
    return cache.ResultCache(db, EmbedClient(cfg, transport=gw), cfg), db


# --- cache hits answer --------------------------------------------------------


def test_the_vendored_container_has_extend_and_no_add_result():
    tree = ast.parse((SEARX / "results.py").read_text())
    (cls,) = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "ResultContainer"]
    methods = {n.name for n in cls.body if isinstance(n, ast.FunctionDef)}
    assert "extend" in methods and "add_result" not in methods


def test_pg_cache_restores_a_hit_through_extend():
    # The live image called result_container.add_result, which raised on every
    # hit; SearXNG logged it and ran the engines again.
    src = (SEARX / "plugins" / "pg_cache.py").read_text()
    attrs = {n.attr for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Attribute)}
    assert "add_result" not in attrs
    assert "extend" in attrs and "restore_results" in src


def test_restore_drops_derived_fields_and_keeps_order():
    rows = [
        {"url": "https://a.test/", "title": "a", "engine": "bing", "parsed_url": ["https", "a.test"],
         "positions": ["1"], "score": 3.0, "template": "default.html"},
        {"title": "no url"},
        {"url": "https://b.test/", "engine": "mwmbl"},
    ]
    out = cache.restore_results(rows)
    assert [e for e, _ in out] == ["bing", "mwmbl"]
    assert out[0][1] == {"url": "https://a.test/", "title": "a", "engine": "bing", "template": "default.html"}


def test_serialize_reads_typed_results_without_a_dict():
    class Typed:
        __slots__ = ("url", "title", "engine", "parsed_url")
        __struct_fields__ = ("url", "title", "engine", "parsed_url")

        def __init__(self):
            self.url = "https://t.test/"
            self.title = "typed"
            self.engine = "mwmbl"
            self.parsed_url = None

    assert cache.serialize_results([Typed()]) == [
        {"url": "https://t.test/", "title": "typed", "engine": "mwmbl", "parsed_url": None}
    ]


# --- embed budget ---------------------------------------------------------------


def test_budget_zero_embeds_inline_as_before():
    rc, _ = make(SlowGateway({"rust async": axis(1)}, delay=0.05))
    found = rc.lookup(params())
    assert found.embedding is not None and found.pending is None


def test_a_slow_embed_is_cut_at_the_budget_and_its_vector_lands_later():
    gw = SlowGateway({"rust async": axis(1)}, delay=0.4)
    rc, db = make(gw, embed_request_budget=0.05)
    t0 = time.monotonic()
    found = rc.lookup(params())
    assert time.monotonic() - t0 < 0.3
    assert found.kind == "miss" and found.embedding is None and found.embed_tried
    assert found.pending is not None
    assert rc.store(params(), [{"url": "u"}], None, embed_tried=True, pending=found.pending)
    assert db.rows[params().key]["vec"] is None
    assert until(lambda: db.rows[params().key]["vec"] is not None)
    assert len(gw.requests) == 1


def test_a_fast_embed_inside_the_budget_still_finds_a_neighbour():
    gw = FakeGateway({"rust async": axis(1), "async rust": axis(1, tilt=0.2, j=2)})
    rc, _ = make(gw, embed_request_budget=0.5)
    rc.store(params("rust async"), [{"url": "https://tokio.test"}], None)
    found = rc.lookup(params("async rust"))
    assert found.kind == "semantic" and found.pending is None


def test_a_full_backlog_skips_the_embed_instead_of_queueing():
    gate = threading.Event()
    gw = SlowGateway({"a": axis(1), "b": axis(2)}, gate=gate)
    rc, _ = make(gw, embed_request_budget=0.02, background_backlog=1)
    first = rc.lookup(params("a"))
    t0 = time.monotonic()
    second = rc.lookup(params("b"))
    assert time.monotonic() - t0 < 0.02 + 0.2
    assert first.pending is not None and second.pending is None and second.embed_tried
    gate.set()
    assert until(lambda: first.pending.done())


# --- background store -----------------------------------------------------------


def test_async_store_returns_before_the_write_and_waits_for_the_vector():
    gw = SlowGateway({"rust async": axis(1)}, delay=0.2)
    rc, db = make(gw, embed_request_budget=0.02, cache_store_async=True)
    found = rc.lookup(params())
    assert rc.store(params(), [{"url": "u"}], None, embed_tried=True, pending=found.pending)
    assert until(lambda: params().key in db.rows and db.rows[params().key]["vec"] is not None)


def test_async_store_off_writes_on_the_request_thread():
    rc, db = make(FakeGateway({"rust async": axis(1)}))
    assert rc.store(params(), [{"url": "u"}], axis(1))
    assert params().key in db.rows


# --- overall deadline -----------------------------------------------------------


def test_async_store_still_queues_the_typeahead_vector():
    # Both features after the merge with main: the background write (PR 5) is
    # the one place that queues the typeahead's small vector (PR 4).
    cfg = Config(suggest_embed_url=URL, cache_store_async=True)
    db = FakeDB()
    small_gw = FakeGateway({"query: rust async": axis(3, dims=384)})
    small = EmbedClient(cfg.suggest_embed_config(), transport=small_gw, prefix=cfg.suggest_embed_prefix)
    queued = []
    rc = cache.ResultCache(db, None, cfg, suggest_embedder=small, background=queued.append)
    assert rc.store(params(), [{"url": "u"}], None)
    assert until(lambda: len(queued) == 1)
    row = db.rows[params().key]
    assert row["svec"] is None and small_gw.requests == []
    queued[0]()
    assert row["svec"] == pytest.approx(axis(3, dims=384)) and row["smodel"] == "multilingual-e5-small"


def test_deadline_off_keeps_searxng_timeouts():
    assert Config().engine_timeout(5.0, 0.7) == 5.0


def test_deadline_counts_the_lookup_and_keeps_a_floor():
    cfg = Config(search_deadline=2.0)
    assert cfg.engine_timeout(5.0, 0.5) == pytest.approx(1.5)
    assert cfg.engine_timeout(1.0, 0.5) == 1.0
    assert cfg.engine_timeout(5.0, 3.0) == Config.MIN_ENGINE_TIMEOUT


def test_the_search_overlay_applies_the_deadline():
    src = (SEARX / "search" / "__init__.py").read_text()
    assert "engine_timeout(actual_timeout" in src and "_xoxd_created = default_timer()" in src


def test_latency_settings_read_the_env_and_default_to_current_behaviour():
    cfg = Config.from_env({})
    assert (cfg.embed_request_budget, cfg.cache_store_async, cfg.search_deadline) == (0.0, False, 0.0)
    cfg = Config.from_env(
        {
            "XOXD_EMBED_REQUEST_BUDGET": "0.15",
            "XOXD_CACHE_STORE_ASYNC": "true",
            "XOXD_SEARCH_DEADLINE": "2.5",
            "XOXD_BACKGROUND_BACKLOG": "8",
        }
    )
    assert (cfg.embed_request_budget, cfg.cache_store_async, cfg.search_deadline, cfg.background_backlog) == (
        0.15,
        True,
        2.5,
        8,
    )
    with pytest.raises(ValueError):
        Config.from_env({"XOXD_SEARCH_DEADLINE": "-1"})


# --- a row that cannot replay ---------------------------------------------------


def test_a_failed_replay_stores_once_per_cooldown():
    now = [1000.0]
    rc = cache.ResultCache(FakeDB(), None, Config(), clock=lambda: now[0])
    p = params()
    assert cache.REPLAY_COOLDOWN == 300
    assert rc.replay_failed(p)
    assert not rc.replay_failed(p)
    assert rc.replay_failed(params("another key"))
    now[0] += 299
    assert not rc.replay_failed(p)
    now[0] += 1
    assert rc.replay_failed(p)


def test_results_no_hit_could_replay_are_not_stored():
    rc, db = make(FakeGateway({"rust async": axis(1)}))
    assert not rc.store(params(), [{"title": "no url"}, {"answer": "42"}], axis(1))
    assert db.rows == {}
    assert cache.replayable([{"title": "no url"}, {"url": "https://a.test/"}])
    assert not cache.replayable([{"url": ""}, "https://a.test/"])


def test_a_refresh_with_nothing_replayable_keeps_the_row():
    db = FakeDB()
    rc = cache.ResultCache(db, None, Config())
    p = params()
    rc.store(p, [{"url": "https://old.test/"}], None)
    assert rc.refresh(p, lambda: [{"title": "no url"}])
    assert until(lambda: rc._refreshes.held == 0)  # pylint: disable=protected-access
    assert db.rows[p.key]["results"] == [{"url": "https://old.test/"}]


def _load_plugin(monkeypatch, rc):
    """searx/plugins/pg_cache.py over stub searx modules and ``rc``."""
    import importlib.util
    import logging
    import types

    from xoxd_search import runtime

    class Plugin:
        def __init__(self, plg_cfg):
            self.log = logging.getLogger("pg_cache_test")

    plugins = types.ModuleType("searx.plugins")
    plugins.Plugin, plugins.PluginInfo = Plugin, lambda **kw: kw
    engines = types.ModuleType("searx.engines")
    engines.engines = {"bing": types.SimpleNamespace(paging=False), "wikipedia": types.SimpleNamespace(paging=False)}
    valkeydb = types.ModuleType("searx.valkeydb")
    valkeydb.client = lambda: None
    answerers = types.ModuleType("searx.answerers")
    answerers.STORAGE = {"random": [], "avg": []}
    result_types = types.ModuleType("searx.result_types")

    class Answer(dict):
        def __init__(self, answer, url=None):
            super().__init__(answer=answer, url=url, template="answer/legacy.html")

    result_types.Answer = Answer
    searx = types.ModuleType("searx")
    searx.plugins, searx.engines, searx.valkeydb = plugins, engines, valkeydb
    searx.answerers, searx.result_types = answerers, result_types
    for name, mod in (("searx", searx), ("searx.plugins", plugins), ("searx.engines", engines),
                      ("searx.valkeydb", valkeydb), ("searx.answerers", answerers),
                      ("searx.result_types", result_types)):
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.setattr(runtime, "result_cache", lambda: rc)
    spec = importlib.util.spec_from_file_location("pg_cache_under_test", SEARX / "plugins" / "pg_cache.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.SXNGPlugin(None)


class _Query:
    query, categories, lang, pageno, safesearch, time_range, engineref_list = (
        "rust async", ["general"], "en", 1, 0, None, [],
    )


class _Container:
    unresponsive_engines = ()

    def __init__(self, fail):
        self.fail, self.taken, self.closed = fail, [], False
        self.answers, self.infoboxes = [], []

    def extend(self, engine, results):
        if self.fail:
            raise TypeError("cannot replay")
        if self.closed:
            return  # as ResultContainer.extend: a closed container drops results
        for result in results:
            if "answer" in result:
                self.answers.append({**result, "engine": result.get("engine") or engine})
            elif "infobox" in result:
                self.infoboxes.append({**result, "engine": result.get("engine") or engine})
            else:
                self.taken.append(result)

    def get_ordered_results(self):
        self.closed = True  # as ResultContainer.get_ordered_results
        return [{"url": "https://fresh.test/", "engine": "bing"}]


class _Search:
    def __init__(self, fail, user_plugins=("pg_cache",)):
        self.search_query = _Query()
        self.result_container = _Container(fail)
        self.user_plugins = list(user_plugins)


def test_the_plugin_answers_a_hit_and_stores_nothing(monkeypatch):
    db = FakeDB()
    rc = cache.ResultCache(db, None, Config())
    p = params()
    rc.store(p, [{"url": "https://old.test/", "engine": "bing"}], None)
    plugin = _load_plugin(monkeypatch, rc)
    search = _Search(fail=False)
    assert plugin.pre_search(None, search) is False
    assert search.result_container.taken == [{"url": "https://old.test/", "engine": "bing"}]
    writes = db.statements.count(cache.STORE_SQL)
    plugin.post_search(None, search)
    assert db.statements.count(cache.STORE_SQL) == writes


def test_a_per_visitor_plugin_neither_reads_nor_stores_a_row(monkeypatch):
    # TIN-9053, xoxd-search#13 review: with oa_doi_rewrite on, the results carry
    # this visitor's doi_resolver links. The cache key holds no preference, so
    # a stored row would serve those links to every later visitor.
    db = FakeDB()
    rc = cache.ResultCache(db, None, Config())
    p = params()
    rc.store(p, [{"url": "https://old.test/", "engine": "bing"}], None)
    plugin = _load_plugin(monkeypatch, rc)
    valkey_calls = []
    monkeypatch.setattr(rc, "use_valkey", valkey_calls.append)
    reads = len(db.statements)
    search = _Search(fail=False, user_plugins=("pg_cache", "oa_doi_rewrite"))
    assert plugin.pre_search(None, search) is True  # the engines answer
    assert search.result_container.taken == []
    assert len(db.statements) == reads
    # Not a lookup: neither a hit nor a miss, and the vector cache stays unset.
    snap = rc.counters.snapshot()
    assert snap[counters.PER_VISITOR] == 1
    assert (snap[counters.EXACT_HIT], snap[counters.SEMANTIC_HIT], snap[counters.MISS]) == (0, 0, 0)
    assert valkey_calls == []
    plugin.post_search(None, search)
    assert len(db.statements) == reads
    assert db.rows[p.key]["results"] == [{"url": "https://old.test/", "engine": "bing"}]
    # post_search refuses on its own too, whatever pre_search left behind.
    late = _Search(fail=False, user_plugins=("oa_doi_rewrite",))
    plugin.post_search(None, late)
    assert len(db.statements) == reads
    # The default set, which rewrites nothing per visitor, still stores.
    miss = _Search(fail=False, user_plugins=("pg_cache", "tracker_url_remover", "hostnames"))
    miss.search_query = type("Q", (_Query,), {"query": "other words"})()
    assert plugin.pre_search(None, miss) is True
    stores = db.statements.count(cache.STORE_SQL)
    plugin.post_search(None, miss)
    assert db.statements.count(cache.STORE_SQL) == stores + 1


def test_an_onion_search_neither_reads_nor_stores_a_row(monkeypatch):
    # TIN-9053: ahmia_filter can be turned off by a visitor and the refresh-ahead
    # search runs no plugin, so a stored onion row could skip the blacklist.
    db = FakeDB()
    rc = cache.ResultCache(db, None, Config())
    p = params()
    rc.store(p, [{"url": "https://old.test/", "engine": "bing"}], None)
    plugin = _load_plugin(monkeypatch, rc)
    sys.modules["searx.engines"].engines.update({
        "torch": type("E", (), {"categories": ["onions", "other"]})(),
        "bing": type("E", (), {"categories": ["general", "web"]})(),
    })
    ref = type("Ref", (), {})
    torch_ref, bing_ref = ref(), ref()
    torch_ref.name, bing_ref.name = "torch", "bing"
    reads = len(db.statements)
    search = _Search(fail=False)
    search.search_query = type("Q", (_Query,), {"engineref_list": [bing_ref, torch_ref]})()
    assert plugin.pre_search(None, search) is True
    assert search.result_container.taken == []
    assert len(db.statements) == reads
    snap = rc.counters.snapshot()
    assert snap[counters.ONION_SEARCH] == 1
    assert snap[counters.PER_VISITOR] == 0
    plugin.post_search(None, search)
    assert len(db.statements) == reads
    # A search without an onion engine is not held back.
    per_visitor = plugin.pre_search.__globals__["per_visitor"]
    plain = _Search(fail=False)
    plain.search_query = type("Q", (_Query,), {"engineref_list": [bing_ref]})()
    assert per_visitor(plain) is False
    assert per_visitor(search) is True


def test_a_gftb_search_neither_reads_nor_stores_a_row(monkeypatch):
    # TIN-8889: gftb answers from an index in memory. A row saves no time and
    # would serve club pages after the club changed them.
    db = FakeDB()
    rc = cache.ResultCache(db, None, Config())
    p = params()
    rc.store(p, [{"url": "https://old.test/", "engine": "bing"}], None)
    plugin = _load_plugin(monkeypatch, rc)
    ref = type("Ref", (), {})
    gftb_ref, bing_ref = ref(), ref()
    gftb_ref.name, bing_ref.name = "gftb", "bing"
    reads = len(db.statements)
    for refs in ([gftb_ref], [bing_ref, gftb_ref]):
        search = _Search(fail=False)
        search.search_query = type("Q", (_Query,), {"engineref_list": refs})()
        assert plugin.pre_search(None, search) is True
        assert search.result_container.taken == []
        plugin.post_search(None, search)
        assert len(db.statements) == reads
    snap = rc.counters.snapshot()
    assert snap[counters.SITE_SEARCH] == 2
    assert snap[counters.MISS] == 0 and snap[counters.ONION_SEARCH] == 0
    # A search without gftb still reads its row.
    plain = _Search(fail=False)
    assert plugin.pre_search(None, plain) is False
    assert plain.result_container.taken == [{"url": "https://old.test/", "engine": "bing"}]


def test_without_an_onion_engine_no_reference_is_read(monkeypatch):
    # blahaj#2965 review: the onion check runs on every search. With no onion
    # engine loaded it returns before it reads the search's engine references.
    rc = cache.ResultCache(FakeDB(), None, Config())
    plugin = _load_plugin(monkeypatch, rc)
    sys.modules["searx.engines"].engines.update({"bing": type("E", (), {"categories": ["general"]})()})
    onion_search = plugin.pre_search.__globals__["onion_search"]

    class Refs:
        def __iter__(self):
            raise AssertionError("read the engine references")

    search = _Search(fail=False)
    search.search_query = type("Q", (_Query,), {"engineref_list": Refs()})()
    assert onion_search(search) is False
    assert plugin.pre_search.__globals__["_onion_engines"] == frozenset()


def test_a_replay_error_runs_the_engines_and_rewrites_the_row_once(monkeypatch):
    # Item C of the search-scale plan: the replay error went up to the plugin
    # storage, the engines ran and post_search stored the row on every hit.
    db = FakeDB()
    now = [1000.0]
    rc = cache.ResultCache(db, None, Config(), clock=lambda: now[0])
    p = params()
    rc.store(p, [{"url": "https://old.test/", "engine": "bing"}], None)
    plugin = _load_plugin(monkeypatch, rc)

    def hit():
        search = _Search(fail=True)
        assert plugin.pre_search(None, search) is True  # the engines answer
        before = db.statements.count(cache.STORE_SQL)
        plugin.post_search(None, search)
        return db.statements.count(cache.STORE_SQL) - before

    assert hit() == 1
    assert [hit() for _ in range(5)] == [0] * 5
    assert db.rows[p.key]["results"] == [{"url": "https://fresh.test/", "engine": "bing"}]
    now[0] += cache.REPLAY_COOLDOWN
    assert hit() == 1


# --- pool sizing and the full wait ------------------------------------------------


def test_pool_size_reads_the_env_and_refuses_zero():
    assert Config.from_env({}).pg_pool_max == 5
    assert Config.from_env({"XOXD_PG_POOL_MAX": "16"}).pg_pool_max == 16
    with pytest.raises(ValueError):
        Config.from_env({"XOXD_PG_POOL_MAX": "0"})


def test_a_pool_under_the_worker_threads_is_reported():
    from xoxd_search import runtime

    assert runtime.blocking_threads({"GRANIAN_BLOCKING_THREADS": "16"}) == 16
    assert runtime.blocking_threads({}) is None
    assert runtime.blocking_threads({"GRANIAN_BLOCKING_THREADS": "many"}) is None
    note = runtime.pool_sizing_note(Config(), 16)
    assert note is not None and "XOXD_PG_POOL_MAX=5" in note and "11 wait" in note
    assert runtime.pool_sizing_note(Config(pg_pool_max=16), 16) is None
    assert runtime.pool_sizing_note(Config(), None) is None


def test_the_full_wait_stays_the_default():
    # Jess, TIN-8889: "Keep the full wait". No deadline cuts the engines and
    # the two-phase page, which drops slow engines, stays off.
    cfg = Config.from_env({})
    assert cfg.search_deadline == 0.0 and cfg.engine_timeout(8.0, 1.0) == 8.0
    assert cfg.two_phase_html is False


# --- answers on a fresh search and on a hit (TIN-9053) ---------------------------


class _HookedSearch(_Search):
    """A search with SearchWithPlugins' ``after_close`` list."""

    def __init__(self, fail=False, query="rust async"):
        super().__init__(fail)
        self.search_query = type("Q", (_Query,), {"query": query})()
        self.after_close = []

    def finish(self):
        self.result_container.get_ordered_results()
        for fn in self.after_close:
            fn()


def test_the_store_waits_for_the_plugins_after_it(monkeypatch):
    # Live on December 10 2026: pg_cache read the ordered results in its
    # post_search, which closed the container, so hash_plugin and self_info,
    # when they ran after it, lost their answers on every fresh search.
    db = FakeDB()
    rc = cache.ResultCache(db, None, Config())
    plugin = _load_plugin(monkeypatch, rc)
    search = _HookedSearch(query="md5 hello")
    assert plugin.pre_search(None, search) is True
    plugin.post_search(None, search)
    assert search.result_container.closed is False
    assert db.statements.count(cache.STORE_SQL) == 0
    # A plugin after pg_cache still answers.
    search.result_container.extend("plugin: hash_plugin", [{"answer": "md5 hash digest: 5d41"}])
    search.result_container.extend("wikipedia", [{"answer": "MD5 is a hash function"}])
    search.result_container.extend("wikipedia", [{"infobox": "MD5", "id": "https://en.wikipedia.org/wiki/MD5",
                                                   "urls": [{"title": "w", "url": "https://w.test/"}]}])
    search.finish()
    assert [a["answer"] for a in search.result_container.answers] == [
        "md5 hash digest: 5d41", "MD5 is a hash function"]
    assert db.statements.count(cache.STORE_SQL) == 1
    row = db.rows[cache.SearchParams("md5 hello", "general", "en", 1, 0).key]
    # The plugin's answer is not stored: plugins answer again on a hit, and
    # self_info's answer is the visitor's own address.
    assert [r.get("answer") for r in row["results"] if cache.is_extra(r)] == ["MD5 is a hash function", None]
    assert row["count"] == 1


def test_an_exact_hit_shows_the_engine_answer_and_infobox(monkeypatch):
    db = FakeDB()
    rc = cache.ResultCache(db, None, Config())
    p = params("user-agent")
    rc.store(p, [{"url": "https://ua.test/", "engine": "bing"}] + cache.serialize_extras(
        [{"answer": "a header", "engine": "wikipedia", "url": None}],
        [{"infobox": "User-Agent header", "engine": "wikipedia", "urls": [{"url": "https://w.test/"}]}],
        lambda e: True), None)
    plugin = _load_plugin(monkeypatch, rc)
    search = _HookedSearch(query="user-agent")
    assert plugin.pre_search(None, search) is False
    assert search.result_container.taken == [{"url": "https://ua.test/", "engine": "bing"}]
    assert [(a["engine"], a["answer"]) for a in search.result_container.answers] == [("wikipedia", "a header")]
    assert [b["infobox"] for b in search.result_container.infoboxes] == ["User-Agent header"]
    assert search.result_container.infoboxes[0]["urls"] == [{"url": "https://w.test/"}]


def test_a_semantic_hit_shows_no_stored_answer(monkeypatch):
    # "3 km in m" must not show the stored answer of "5 km in m".
    gw = FakeGateway({"5 km in m": axis(1), "3 km in m": axis(1, tilt=0.2, j=2)})
    rc, _ = make(gw)
    rc.store(params("5 km in m"), [{"url": "https://km.test/", "engine": "bing"}] + cache.serialize_extras(
        [{"answer": "5,000 m", "engine": "wikipedia"}], [], lambda e: True), None)
    assert rc.lookup(params("3 km in m")).kind == "semantic"
    plugin = _load_plugin(monkeypatch, rc)
    search = _HookedSearch(query="3 km in m")
    assert plugin.pre_search(None, search) is False
    assert search.result_container.taken == [{"url": "https://km.test/", "engine": "bing"}]
    assert search.result_container.answers == []


def test_an_answerer_query_reads_no_row(monkeypatch):
    db = FakeDB()
    rc = cache.ResultCache(db, None, Config())
    rc.store(params("random int"), [{"url": "https://r.test/", "engine": "bing"}], None)
    plugin = _load_plugin(monkeypatch, rc)
    reads = len(db.statements)
    search = _HookedSearch(query="random int")
    assert plugin.pre_search(None, search) is True
    assert len(db.statements) == reads
    assert search.result_container.taken == []


def _onion_query(query):
    """A query class that sends torch, with torch loaded in the onions category."""
    sys.modules["searx.engines"].engines.update({
        "torch": type("E", (), {"categories": ["onions", "other"]})(),
    })
    torch_ref = type("Ref", (), {"name": "torch"})()
    return type("Q", (_Query,), {"query": query, "engineref_list": [torch_ref]})


def test_an_onion_search_is_never_stored_on_the_deferred_path(monkeypatch):
    # xoxd-search#17 moved the store after the container closes. An onion
    # search must still never read, store, refresh or count as anything but
    # onion_search, even with an answerer keyword and a per-visitor plugin.
    db = FakeDB()
    rc = cache.ResultCache(db, None, Config())
    rc.store(params("random onion"), [{"url": "https://r.test/", "engine": "bing"}], None)
    plugin = _load_plugin(monkeypatch, rc)
    lookups, refreshes = [], []
    monkeypatch.setattr(rc, "lookup", lambda p: lookups.append(p))
    monkeypatch.setattr(rc, "refresh", lambda *a, **kw: refreshes.append(a))
    search = _HookedSearch(query="random onion")
    search.search_query = _onion_query("random onion")()
    search.user_plugins.append("oa_doi_rewrite")
    writes = db.statements.count(cache.STORE_SQL)
    assert plugin.pre_search(None, search) is True
    assert search.result_container.taken == []
    plugin.post_search(None, search)
    assert search.after_close == []
    search.result_container.extend("torch", [{"answer": "an onion answer"}])
    search.result_container.extend("torch", [{"infobox": "Onion", "id": "x", "urls": []}])
    search.finish()
    # The deferred store refuses on its own too.
    plugin._store(rc, search)  # pylint: disable=protected-access
    assert db.statements.count(cache.STORE_SQL) == writes
    assert lookups == [] and refreshes == []
    snap = rc.counters.snapshot()
    assert snap[counters.ONION_SEARCH] == 1
    assert snap[counters.PER_VISITOR] == 0
    assert (snap[counters.EXACT_HIT], snap[counters.SEMANTIC_HIT], snap[counters.MISS]) == (0, 0, 0)


def test_a_check_before_engines_load_caches_no_empty_set(monkeypatch):
    # xoxd-search#16 review: without the ``if engines:`` guard a search that
    # ran before the engines loaded would cache an empty set, and that worker
    # would then store every onion search.
    db = FakeDB()
    rc = cache.ResultCache(db, None, Config())
    plugin = _load_plugin(monkeypatch, rc)
    names = plugin.pre_search.__globals__["onion_engine_names"]
    engines = sys.modules["searx.engines"].engines
    engines.clear()
    assert names() == frozenset()
    assert plugin.pre_search.__globals__["_onion_engines"] is None
    search = _HookedSearch(query="hidden wiki")
    search.search_query = _onion_query("hidden wiki")()
    writes = db.statements.count(cache.STORE_SQL)
    assert plugin.pre_search(None, search) is True
    plugin.post_search(None, search)
    search.finish()
    assert db.statements.count(cache.STORE_SQL) == writes
    assert rc.counters.snapshot()[counters.ONION_SEARCH] == 1


class _Askers:
    def __init__(self):
        self.recorded = []

    def record(self, query, client):
        self.recorded.append((query, client))


def test_an_onion_search_is_not_counted_toward_the_typeahead(monkeypatch):
    # xoxd-search#16 review: the client counter feeds suggestions shown to
    # every visitor. An onion query is not recorded. A per-visitor search is
    # recorded as before, because only its results depend on the visitor.
    from xoxd_search import runtime

    rc = cache.ResultCache(FakeDB(), None, Config())
    plugin = _load_plugin(monkeypatch, rc)
    askers = _Askers()
    monkeypatch.setattr(sys.modules["searx.valkeydb"], "client", lambda: object())
    monkeypatch.setattr(runtime, "client_counter", lambda valkey: askers)
    monkeypatch.setattr(rc, "use_valkey", lambda valkey: None)
    request = type("R", (), {"remote_addr": "203.0.113.9"})()

    onion = _HookedSearch(query="hidden wiki")
    onion.search_query = _onion_query("hidden wiki")()
    onion.user_plugins.append("oa_doi_rewrite")
    assert plugin.pre_search(request, onion) is True
    assert askers.recorded == []

    visitor = _Search(fail=False, user_plugins=("pg_cache", "oa_doi_rewrite"))
    visitor.search_query = type("Q", (_Query,), {"query": "doi lookup"})()
    assert plugin.pre_search(request, visitor) is True
    plain = _HookedSearch(query="rust async")
    assert plugin.pre_search(request, plain) is True
    assert askers.recorded == [("doi lookup", "203.0.113.9"), ("rust async", "203.0.113.9")]


def test_search_with_plugins_closes_before_the_deferred_work():
    src = (SEARX / "search" / "__init__.py").read_text()
    tree = ast.parse(src)
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "SearchWithPlugins")
    methods = {f.name: ast.get_source_segment(src, f) for f in cls.body if isinstance(f, ast.FunctionDef)}
    assert "self.after_close" in methods["__init__"]
    assert "return self.finish()" in methods["search"]
    assert "result_container.close()" not in methods["search"]
    finish = methods["finish"]
    assert finish.index("close()") < finish.index("fn()")
    webapp = (SEARX / "webapp.py").read_text()
    assert "result_container = search_obj.finish()" in webapp



class _HungValkey:
    """Valkey that passed its ping, then hung: every command waits out the
    client's read timeout and raises, as valkey-py does (TIN-9053)."""

    timeout = 0.3

    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        def command(*args, **kwargs):
            self.calls.append(name)
            time.sleep(self.timeout)
            raise TimeoutError("Timeout reading from socket")

        return command


def test_a_search_runs_its_engines_when_valkey_hangs(monkeypatch):
    # Each Valkey command times out once and fails open. The search goes on
    # to its lookup and its engines.
    gw = FakeGateway({"rust async": axis(1)})
    rc, _ = make(gw)
    plugin = _load_plugin(monkeypatch, rc)
    vk = _HungValkey()
    monkeypatch.setattr(sys.modules["searx.valkeydb"], "client", lambda: vk)
    search = _Search(fail=False)
    start = time.monotonic()
    assert plugin.pre_search(None, search) is True
    took = time.monotonic() - start
    assert search._pg_cache_hit is False
    # The vector read, then the write of the vector the gateway returned. The
    # asker count needs a client address, which this request has not.
    assert vk.calls == ["get", "setex"], vk.calls
    assert len(gw.requests) == 1  # the vector came from the gateway instead
    assert took < 2 * _HungValkey.timeout + 0.5, took
