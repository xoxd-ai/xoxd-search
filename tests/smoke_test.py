# SPDX-License-Identifier: AGPL-3.0-or-later
"""Smoke: one search's path through the cache and the typeahead, end to end on fakes.

A first asker searches twice; the engines run once and the cache stores the
answer with its bge-m3 vector. A second asker types a paraphrase, answered from
the cache with no engine run. The typeahead offers the cached query only once a
second client has searched that exact text. The overlay sources must compile and must
call only names that xoxd_search defines.
"""

from __future__ import annotations

import ast
import json
import py_compile
import sys
from pathlib import Path

ROOT = Path(__file__).absolute().parents[1]
sys.path.insert(0, str(Path(__file__).absolute().parent))

from fakes import FakeDB, FakeGateway, FakeValkey, axis  # noqa: E402

import xoxd_search.brand as brand_mod  # noqa: E402
import xoxd_search.cache as cache_mod  # noqa: E402
import xoxd_search.clients as clients_mod  # noqa: E402
import xoxd_search.counters as counters_mod  # noqa: E402
import xoxd_search.marks as marks_mod  # noqa: E402
import xoxd_search.migrate as migrate_mod  # noqa: E402
import xoxd_search.runtime as runtime_mod  # noqa: E402
import xoxd_search.stage as stage_mod  # noqa: E402
import xoxd_search.suggest as suggest_mod  # noqa: E402
from xoxd_search.config import Config  # noqa: E402
from xoxd_search.embed import EmbedClient  # noqa: E402

OVERLAY_PY = [
    "searx/plugins/pg_cache.py",
    "searx/search/__init__.py",
    "searx/stream.py",
    "searx/valkeydb.py",
    "searx/botdetection/valkeydb.py",
    "searx/botdetection/ip_limit.py",
    "searx/webapp.py",
]


def test_one_execution_then_stored_answers():
    db = FakeDB()
    with db.connection() as conn:
        migrate_mod.apply(conn)
    table = {
        "how to bake sourdough": axis(7),
        "sourdough baking guide": axis(7, tilt=0.15, j=8),
        "sour": axis(7, tilt=0.4, j=9),
    }
    gw = FakeGateway(table)
    cfg = Config.from_env(
        {
            "SEARXNG_PG_CACHE_URL": "postgresql://fake",
            "XOXD_EMBED_URL": "https://models-switch.models.svc:8443/v1/embeddings",
        }
    )
    emb = EmbedClient(cfg, transport=gw)
    rc = cache_mod.ResultCache(db, emb, cfg)
    vk = FakeValkey()
    askers = clients_mod.ClientCounter(vk)
    engine_runs = 0

    def search(q, client="203.0.113.1"):
        nonlocal engine_runs
        askers.record(q, client)  # what searx/plugins/pg_cache.py does first
        p = cache_mod.SearchParams(q, "general", "en", 1, 0)
        found = rc.lookup(p)
        if found.results is not None:
            return found.kind, found.results
        engine_runs += 1
        results = [{"url": "https://bread.test", "title": "Sourdough"}]
        rc.store(p, results, found.embedding)
        return "engines", results

    assert search("how to bake sourdough")[0] == "engines"
    assert search("how to bake sourdough")[0] == "exact"
    kind, results = search("sourdough baking guide", client="203.0.113.2")
    assert kind == "semantic" and results[0]["url"] == "https://bread.test"
    assert engine_runs == 1

    sug = suggest_mod.Suggester(cfg, pool=db, valkey=vk, embedder=emb, clients=askers)
    assert sug.suggest("how to", "en") == []  # one client typed it, however often
    vk.data.clear()
    assert search("how to bake sourdough", client="203.0.113.3")[0] == "exact"
    assert sug.suggest("how to", "en") == ["how to bake sourdough"]
    assert sug.suggest("sour", "en") == ["how to bake sourdough"]  # neighbour of the cached query
    body = json.loads(suggest_mod.opensearch_reply("sour", sug.suggest("sour", "en")))
    assert body == ["sour", ["how to bake sourdough"]]


def test_a_cached_answer_survives_the_embed_id_flip_under_a_pair(monkeypatch):
    """TIN-9155. The app's own builders read the Deployment env twice: before
    and after XOXD_EMBED_MODEL moves to the search entry. One database and one
    Valkey stand for the shared backends. Under XOXD_EMBED_SPACES the paraphrase
    is a semantic hit and the repeat needs no embed call. Without the pair the
    new id reads nothing stored under the old one."""
    import types

    db, vk = FakeDB(), FakeValkey()
    with db.connection() as conn:
        migrate_mod.apply(conn)
    fake_psycopg_pool = types.ModuleType("psycopg_pool")
    fake_psycopg_pool.ConnectionPool = lambda *a, **kw: db
    monkeypatch.setitem(sys.modules, "psycopg_pool", fake_psycopg_pool)
    table = {"how to bake sourdough": axis(7), "sourdough baking guide": axis(7, tilt=0.15, j=8)}
    base = {
        "SEARXNG_PG_CACHE_URL": "postgresql://cache.test/searxng",
        "XOXD_EMBED_URL": "https://models-xoxd.models.svc.cluster.local:443/v1/embeddings",
        "XOXD_EMBED_SPACES": "bge-m3-q8_0-search=bge-m3-q8_0",
    }

    def boot(env):
        for k in ("XOXD_EMBED_MODEL", "XOXD_EMBED_SPACES"):
            monkeypatch.delenv(k, raising=False)
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        runtime_mod.reset()
        gw = FakeGateway(table)
        rc = runtime_mod.result_cache()
        rc.embedder = EmbedClient(runtime_mod.config(), transport=gw)
        rc.use_valkey(vk)
        return rc, gw

    def search(rc, q, page=1):
        p = cache_mod.SearchParams(q, "general", "en", page, 0)
        found = rc.lookup(p)
        if found.results is None:
            rc.store(p, [{"url": "https://bread.test", "title": "Sourdough"}], found.embedding)
        return found.kind

    try:
        rc, gw = boot({**base, "XOXD_EMBED_MODEL": "bge-m3-q8_0"})
        assert search(rc, "how to bake sourdough") == "miss"
        assert search(rc, "how to bake sourdough") == "exact"
        assert [b["model"] for _, b, _ in gw.requests] == ["bge-m3-q8_0"]

        rc, gw = boot({**base, "XOXD_EMBED_MODEL": "bge-m3-q8_0-search"})
        assert runtime_mod.config().embed_space == "bge-m3-q8_0"
        assert search(rc, "sourdough baking guide") == "semantic"
        # Page 2 has no row of its own; its vector comes from Valkey.
        assert search(rc, "how to bake sourdough", page=2) == "miss"
        assert [b["model"] for _, b, _ in gw.requests] == ["bge-m3-q8_0-search"]
        assert rc.counters.snapshot()[counters_mod.VECTOR_HIT] == 1

        unpaired = {k: v for k, v in base.items() if k != "XOXD_EMBED_SPACES"}
        rc, gw = boot({**unpaired, "XOXD_EMBED_MODEL": "bge-m3-q8_0-search"})
        assert runtime_mod.config().embed_space == "bge-m3-q8_0-search"
        vk.data.clear()
        assert search(rc, "sourdough baking guide") == "miss"
        assert [b["model"] for _, b, _ in gw.requests] == ["bge-m3-q8_0-search"]
    finally:
        runtime_mod.reset()


def test_runtime_builds_nothing_without_backends(monkeypatch):
    monkeypatch.delenv("SEARXNG_PG_CACHE_URL", raising=False)
    monkeypatch.delenv("XOXD_EMBED_URL", raising=False)
    runtime_mod.reset()
    try:
        assert runtime_mod.pool() is None
        assert runtime_mod.embedder() is None
        assert runtime_mod.result_cache() is None
        assert runtime_mod.suggester().suggest("anything") == []
    finally:
        runtime_mod.reset()


def test_result_cache_with_live_pool_does_not_deadlock(monkeypatch):
    """TIN-8889: result_cache() once called config() while it held _LOCK, so
    the first /search in a process with a PG pool hung for ever."""
    import threading
    import types

    fake_psycopg_pool = types.ModuleType("psycopg_pool")
    fake_psycopg_pool.ConnectionPool = lambda *a, **kw: FakeDB()
    monkeypatch.setitem(sys.modules, "psycopg_pool", fake_psycopg_pool)
    monkeypatch.setenv("SEARXNG_PG_CACHE_URL", "postgresql://cache.test/searxng")
    monkeypatch.delenv("XOXD_EMBED_URL", raising=False)
    runtime_mod.reset()
    got: list[object] = []
    worker = threading.Thread(target=lambda: got.append(runtime_mod.result_cache()), daemon=True)
    try:
        worker.start()
        worker.join(timeout=2)
        assert not worker.is_alive(), "runtime.result_cache() hung: a lock path re-enters _LOCK"
        assert len(got) == 1 and isinstance(got[0], cache_mod.ResultCache)
        assert isinstance(got[0].pool, FakeDB)
        assert runtime_mod.result_cache() is got[0]
    finally:
        if not worker.is_alive():
            runtime_mod.reset()


def test_overlay_sources_compile(tmp_path):
    for rel in OVERLAY_PY:
        py_compile.compile(str(ROOT / "third_party/searxng" / rel), cfile=str(tmp_path / "x.pyc"), doraise=True)


def test_overlay_calls_only_defined_xoxd_names():
    modules = {
        "xoxd_search.brand": brand_mod,
        "xoxd_search.runtime": runtime_mod,
        "xoxd_search.cache": cache_mod,
        "xoxd_search.suggest": suggest_mod,
        "xoxd_search.marks": marks_mod,
        "xoxd_search.stage": stage_mod,
        "xoxd_search": __import__("xoxd_search"),
    }
    for rel in ("searx/plugins/pg_cache.py", "searx/webapp.py"):
        tree = ast.parse((ROOT / "third_party/searxng" / rel).read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("xoxd_search"):
                mod = modules[node.module]
                for alias in node.names:
                    if node.module == "xoxd_search":
                        __import__(f"xoxd_search.{alias.name}")
                    else:
                        assert hasattr(mod, alias.name), f"{rel}: {node.module}.{alias.name}"
    webapp = (ROOT / "third_party/searxng/searx/webapp.py").read_text()
    for name in (
        "xoxd_runtime.suggester(",
        "xoxd_runtime.config()",
        "@app.route('/suggest'",
        "xoxd_runtime.suggest_allowed(",
        "get_value('autocomplete')",
        "status=429",
    ):
        assert name in webapp
    plugin = (ROOT / "third_party/searxng/searx/plugins/pg_cache.py").read_text()
    assert "runtime.client_counter(" in plugin and "counter.record(params.query" in plugin
    assert plugin.index("counter.record(") < plugin.index("cache.lookup(params)")
    assert "falling back to standard" not in webapp


def test_pool_is_built_with_a_short_wait_that_fails_open(monkeypatch):
    """G4 (TIN-8889): psycopg_pool waits 30 seconds by default; the pool here
    waits XOXD_PG_POOL_TIMEOUT, 0.5 seconds unless set."""
    import types

    seen: dict[str, object] = {}

    def pool(*a, **kw):
        seen.update(kw)
        return FakeDB()

    fake_psycopg_pool = types.ModuleType("psycopg_pool")
    fake_psycopg_pool.ConnectionPool = pool
    monkeypatch.setitem(sys.modules, "psycopg_pool", fake_psycopg_pool)
    monkeypatch.setenv("SEARXNG_PG_CACHE_URL", "postgresql://cache.test/searxng")
    monkeypatch.delenv("XOXD_PG_POOL_TIMEOUT", raising=False)
    runtime_mod.reset()
    try:
        assert isinstance(runtime_mod.pool(), FakeDB)
        assert seen["timeout"] == 0.5 and seen["max_size"] == 5
    finally:
        runtime_mod.reset()


def test_plugin_hands_embed_tried_from_lookup_to_store():
    plugin = (ROOT / "third_party/searxng/searx/plugins/pg_cache.py").read_text()
    assert "search._xoxd_embed_tried = found.embed_tried" in plugin
    assert 'embed_tried=getattr(search, "_xoxd_embed_tried", False)' in plugin
