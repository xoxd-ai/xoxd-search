# SPDX-License-Identifier: AGPL-3.0-or-later
"""Result cache, embedding client and migrations (TIN-8889)."""

from __future__ import annotations

import concurrent.futures
import contextlib
import hashlib
import json
import re
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).absolute().parent))

from fakes import FakeDB, FakeGateway, axis  # noqa: E402

from xoxd_search import cache, migrate  # noqa: E402
from xoxd_search.config import Config  # noqa: E402
from xoxd_search.embed import EmbedClient, EmbedError, check_vector, vector_literal  # noqa: E402

URL = "https://models-switch.models.svc:8443/v1/embeddings"


def params(q="rust async", cats="general", lang="en", page=1, safe=0):
    return cache.SearchParams(q, cats, lang, page, safe)


def client(table, tmp_path=None, fail=False, **kw):
    token = ""
    if tmp_path is not None:
        tf = tmp_path / "token"
        tf.write_text("a" * 64 + "\n")
        token = str(tf)
    cfg = Config(embed_url=URL, embed_token_file=token, **kw)
    gw = FakeGateway(table, fail=fail)
    return EmbedClient(cfg, transport=gw), gw, cfg


# --- key and TTL ---------------------------------------------------------------


def test_cache_key_is_the_overlay_key_so_live_rows_still_match():
    raw = "rust async|general|en|1|0"
    assert cache.cache_key("  Rust Async ", "general", "en", 1, 0) == hashlib.sha256(raw.encode()).hexdigest()[:32]
    assert cache.cache_key("q", "general", "en", 1, 0) != cache.cache_key("q", "general", "en", 1, 2)


def test_cache_key_holds_the_time_range_and_the_sorted_engine_list():
    plain = cache.cache_key("q", "general", "en", 1, 0)
    assert cache.cache_key("q", "general", "en", 1, 0, "", ()) == plain
    assert cache.cache_key("q", "general", "en", 1, 0, "week") != plain
    assert cache.cache_key("q", "general", "en", 1, 0, "", ["ddg"]) != plain
    assert cache.cache_key("q", "general", "en", 1, 0, "", ["b", "a"]) == cache.cache_key(
        "q", "general", "en", 1, 0, "", ["a", "b", "a"]
    )
    assert cache.SearchParams("q", "general", "en", 1, 0, None, ("b", "a")).engines == ("a", "b")


class _Ref:
    def __init__(self, name, category="general"):
        self.name = name
        self.category = category


class _SQ:
    def __init__(self, time_range=None, engines=("bing", "duckduckgo")):
        self.query = "rust async"
        self.engineref_list = [_Ref(e) for e in engines]
        self.categories = sorted({r.category for r in self.engineref_list})
        self.lang = "en"
        self.pageno = 1
        self.safesearch = 0
        self.time_range = time_range


def test_from_search_query_reads_the_time_range_and_the_engines():
    p = cache.SearchParams.from_search_query(_SQ("month", ("duckduckgo", "bing", "bing")))
    assert p.time_range == "month" and p.engines == ("bing", "duckduckgo")
    assert cache.SearchParams.from_search_query(_SQ()).time_range == ""


def test_a_time_range_or_custom_engine_search_never_answers_an_unfiltered_one():
    db = FakeDB()
    emb, _, cfg = client({"rust async": axis(1)})
    rc = cache.ResultCache(db, emb, cfg)
    plain = cache.SearchParams.from_search_query(_SQ())
    dated = cache.SearchParams.from_search_query(_SQ("day"))
    custom = cache.SearchParams.from_search_query(_SQ(engines=("wikipedia",)))
    for p, tag in ((dated, "dated"), (custom, "custom")):
        found = rc.lookup(p)
        assert found.kind == "miss"
        assert rc.store(p, [{"url": f"https://{tag}.test", "title": tag}], found.embedding)
    assert len({plain.key, dated.key, custom.key}) == 3
    # Same text, same vector: neither the exact key nor the neighbour answers.
    found = rc.lookup(plain)
    assert found.kind == "miss" and found.results is None
    assert rc.store(plain, [{"url": "https://plain.test", "title": "plain"}], found.embedding)
    # And the unfiltered row answers neither filtered search.
    assert rc.lookup(dated).results == [{"url": "https://dated.test", "title": "dated"}]
    assert rc.lookup(custom).results == [{"url": "https://custom.test", "title": "custom"}]
    week = cache.SearchParams.from_search_query(_SQ("week"))
    assert rc.lookup(week).kind == "miss"
    assert db.rows[dated.key]["time_range"] == "day"
    assert db.rows[custom.key]["engines"] == "wikipedia"


def test_a_degraded_search_lives_five_minutes():
    db = FakeDB()
    rc = cache.ResultCache(db, None, Config())
    p = params()
    q = params(q="science thing", cats="science")
    n = params(q="news thing", cats="news")
    assert rc.store(p, [{"url": "https://r.test", "title": "r"}], None, degraded=True)
    assert rc.store(q, [{"url": "https://s.test", "title": "s"}], None, degraded=True)
    assert rc.store(n, [{"url": "https://n.test", "title": "n"}], None, degraded=True)
    assert cache.DEGRADED_TTL == 300
    assert db.rows[p.key]["ttl"] == 300 and db.rows[q.key]["ttl"] == 300 and db.rows[n.key]["ttl"] == 300
    assert rc.store(p, [{"url": "https://r.test", "title": "r"}], None)
    assert db.rows[p.key]["ttl"] == 3600


def test_a_degraded_search_stored_off_the_request_thread_lives_five_minutes():
    db = FakeDB()
    rc = cache.ResultCache(db, None, Config(cache_store_async=True))
    p = params()
    assert rc.store(p, [{"url": "https://r.test", "title": "r"}], None, degraded=True)
    deadline = time.monotonic() + 5
    while p.key not in db.rows and time.monotonic() < deadline:
        time.sleep(0.01)
    assert db.rows[p.key]["ttl"] == 300


def test_ttl_takes_the_longest_category():
    # Jess, TIN-8889 b4e1ce74: general one hour, news 300 seconds.
    assert cache.ttl_for("general") == 3600
    assert cache.ttl_for("news") == 300
    assert cache.ttl_for("general,news") == 300
    assert cache.ttl_for("general,science") == 86400
    assert cache.ttl_for("") == cache.DEFAULT_TTL
    assert cache.ttl_for("unknown") == cache.DEFAULT_TTL


def test_serialize_keeps_plain_fields_and_caps_at_fifty():
    class Obj:
        def __init__(self, i):
            self.url = f"https://e.test/{i}"
            self.title = "t"
            self.engines = {"ddg"}
            self.parsed_url = object()
            self._private = 1
            self.positions = [1, 2]

    out = cache.serialize_results([Obj(i) for i in range(60)])
    assert len(out) == 50
    assert out[0] == {"url": "https://e.test/0", "title": "t", "positions": ["1", "2"]}
    assert cache.serialize_results([{"url": "u", "x": None}]) == [{"url": "u", "x": None}]


# --- embedding client ------------------------------------------------------------


def test_embed_sends_only_model_and_input_with_the_caller_bearer(tmp_path):
    vec = axis(3)
    emb, gw, _ = client({"rust async": vec}, tmp_path)
    assert emb.embed("  rust   async ") == pytest.approx(vec)
    url, payload, headers = gw.requests[0]
    assert url == URL
    assert payload == {"model": "bge-m3-q8_0", "input": ["rust async"]}
    assert headers["Authorization"] == "Bearer " + "a" * 64
    assert "searxng-cache" in headers["User-Agent"]


@pytest.mark.parametrize("vec", [[1.0] * 384, [0.5] * 1024])
def test_embed_refuses_a_wrong_space(vec):
    with pytest.raises(EmbedError):
        check_vector(vec, 1024)
    emb, _, _ = client({"q": vec})
    assert emb.embed("q") is None


def test_embed_failure_is_none_not_an_exception():
    emb, _, _ = client({}, fail=True)
    assert emb.embed("anything") is None


def test_embed_off_without_url():
    assert EmbedClient(Config(), transport=lambda *a: b"").embed("q") is None


def test_vector_literal_round_trips():
    lit = vector_literal([0.25, -1.0, 1e-9])
    assert lit.startswith("[") and lit.endswith("]")
    assert [float(x) for x in lit.strip("[]").split(",")] == pytest.approx([0.25, -1.0, 1e-9])


# --- lookup and store ------------------------------------------------------------


def test_miss_then_store_then_exact_hit_counts_the_hit():
    db = FakeDB()
    emb, _, cfg = client({"rust async": axis(1)})
    rc = cache.ResultCache(db, emb, cfg)
    p = params()
    first = rc.lookup(p)
    assert first.kind == "miss" and first.results is None and first.embedding is not None
    assert rc.store(p, [{"url": "https://r.test", "title": "r"}], first.embedding)
    row = db.rows[p.key]
    assert row["model"] == "bge-m3-q8_0" and len(row["vec"]) == 1024 and row["ttl"] == 3600
    again = rc.lookup(p)
    assert again.kind == "exact" and again.results == [{"url": "https://r.test", "title": "r"}]
    assert db.rows[p.key]["hits"] == 1


def test_semantic_hit_needs_same_filters_and_a_close_vector():
    db = FakeDB()
    table = {
        "rust async": axis(1),
        "async rust": axis(1, tilt=0.2, j=2),  # cosine distance about 0.019
        "python asyncio": axis(5),  # orthogonal
    }
    emb, _, cfg = client(table)
    rc = cache.ResultCache(db, emb, cfg)
    stored = params("rust async")
    rc.store(stored, [{"url": "https://tokio.test"}], None)

    near = rc.lookup(params("async rust"))
    assert near.kind == "semantic" and near.results == [{"url": "https://tokio.test"}]
    assert near.distance == pytest.approx(1 - 1 / (1 + 0.2**2) ** 0.5, abs=1e-6)
    assert db.rows[stored.key]["hits"] == 1  # the matched row, not the new key

    assert rc.lookup(params("python asyncio")).kind == "miss"
    # Same meaning, other safe-search level, language, page or categories: no hit.
    for other in (
        params("async rust", safe=2),
        params("async rust", lang="de"),
        params("async rust", page=2),
        params("async rust", cats="images"),
    ):
        assert rc.lookup(other).kind == "miss", other


def test_semantic_threshold_is_respected():
    db = FakeDB()
    table = {"a": axis(1), "b": axis(1, tilt=0.6, j=2)}  # distance about 0.142
    emb, _, cfg = client(table)
    rc = cache.ResultCache(db, emb, cfg)
    rc.store(params("a"), [{"url": "u"}], None)
    assert rc.lookup(params("b")).kind == "miss"
    emb2, _, cfg2 = client(table, semantic_threshold=0.2)
    assert cache.ResultCache(db, emb2, cfg2).lookup(params("b")).kind == "semantic"


def test_without_gateway_exact_hits_still_work():
    db = FakeDB()
    rc = cache.ResultCache(db, None, Config())
    p = params()
    rc.store(p, [{"url": "u"}], None)
    assert db.rows[p.key]["vec"] is None and db.rows[p.key]["model"] is None
    assert rc.lookup(p).kind == "exact"
    assert rc.lookup(params("other")).kind == "miss"
    assert cache.SEMANTIC_SQL not in db.statements


def test_empty_results_are_not_stored():
    db = FakeDB()
    assert not cache.ResultCache(db, None, Config()).store(params(), [], None)
    assert db.rows == {}


def test_sql_uses_halfvec_cosine_and_no_384_vector():
    for sql in (cache.SEMANTIC_SQL, cache.STORE_SQL):
        assert "::halfvec" in sql
        assert "::vector" not in sql
    assert "<=>" in cache.SEMANTIC_SQL and "<->" not in cache.SEMANTIC_SQL
    for col in ("categories", "language", "pageno", "safesearch", "embed_model"):
        assert re.search(rf"\b{col} = %\({col if col != 'embed_model' else 'model'}\)s", cache.SEMANTIC_SQL)


# --- migrations ------------------------------------------------------------------


def test_migration_files_move_to_bge_m3_halfvec_hnsw():
    migs = migrate.load()
    assert [m.version for m in migs] == [1, 2, 3, 4]
    # Check the statements, not the comment that explains the old column.
    m2 = re.sub(r"--[^\n]*", "", migs[1].sql)
    assert "DROP COLUMN IF EXISTS query_embedding" in m2
    assert "halfvec(1024)" in m2
    assert re.search(r"USING hnsw \(query_embedding halfvec_cosine_ops\)", m2)
    assert "text_pattern_ops" in m2
    assert "vector(384)" not in m2


def test_migration_3_adds_the_typeahead_space_and_leaves_the_bge_m3_key():
    m3 = re.sub(r"--[^\n]*", "", migrate.load()[2].sql)
    assert "ADD COLUMN suggest_embedding halfvec(384)" in m3
    assert "ADD COLUMN suggest_embed_model TEXT" in m3
    assert re.search(r"USING hnsw \(suggest_embedding halfvec_cosine_ops\)", m3)
    assert "query_embedding" not in m3 and "DROP" not in m3


def test_migration_4_adds_the_time_range_and_engine_filters():
    m4 = re.sub(r"--[^\n]*", "", migrate.load()[3].sql)
    assert "ADD COLUMN time_range TEXT NOT NULL DEFAULT ''" in m4
    assert "ADD COLUMN engines TEXT NOT NULL DEFAULT ''" in m4
    assert "DROP" not in m4
    assert "time_range = %(time_range)s" in cache.SEMANTIC_SQL
    assert "engines = %(engines)s" in cache.SEMANTIC_SQL


# The sha256 of each merged migration. An applied file is never edited.
MERGED_MIGRATIONS = {
    1: "41f679d58dc11ca3f21af845faf609396453af568f9e4f473b011db47610b3be",
    2: "28138a355882f759e14375fa4f944dd6423782dfd3e5101fb47c6365c340166b",
    3: "5a32ba13ed64fa12f5b5b5291291297c2bc4a64158a57ae2784f898008c0f8bc",
}


def test_merged_migrations_keep_their_bytes():
    for mig in migrate.load():
        if mig.version in MERGED_MIGRATIONS:
            assert mig.sha256 == MERGED_MIGRATIONS[mig.version], mig.name


def test_store_writes_the_typeahead_vector_off_the_request_path():
    db = FakeDB()
    cfg = Config(suggest_embed_url=URL)
    gw = FakeGateway({"query: rust async": axis(3, dims=384)})
    small = EmbedClient(cfg.suggest_embed_config(), transport=gw, prefix=cfg.suggest_embed_prefix)
    queued = []
    rc = cache.ResultCache(db, None, cfg, suggest_embedder=small, background=queued.append)
    assert rc.store(params(), [{"url": "u"}], None)
    row = db.rows[params().key]
    assert row["svec"] is None and gw.requests == []  # nothing ran on the request path
    (job,) = queued
    job()
    assert row["svec"] == pytest.approx(axis(3, dims=384)) and row["smodel"] == "multilingual-e5-small"
    assert row["vec"] is None and row["model"] is None  # the bge-m3 key is untouched
    assert gw.requests[0][1] == {"model": "multilingual-e5-small", "input": ["query: rust async"]}
    # A later store of the same search keeps the small vector.
    rc2 = cache.ResultCache(db, None, cfg)
    assert rc2.store(params(), [{"url": "u2"}], None)
    assert db.rows[params().key]["svec"] is not None


def test_typeahead_vector_failures_and_backlog_never_fail_a_store():
    db = FakeDB()
    cfg = Config(suggest_embed_url=URL)
    small = EmbedClient(cfg.suggest_embed_config(), transport=FakeGateway({}, fail=True))
    rc = cache.ResultCache(db, None, cfg, suggest_embedder=small, background=lambda fn: fn())
    assert rc.store(params(), [{"url": "u"}], None)
    assert db.rows[params().key]["svec"] is None and rc._indexing == 0

    def refuse(fn):
        raise RuntimeError("pool shut down")

    rc = cache.ResultCache(db, None, cfg, suggest_embedder=small, background=refuse)
    assert rc.store(params(), [{"url": "u"}], None) and rc._indexing == 0

    held = []
    rc = cache.ResultCache(db, None, cfg, suggest_embedder=small, background=held.append)
    for i in range(cache.SUGGEST_INDEX_BACKLOG + 5):
        assert rc.store(params(q=f"q{i}"), [{"url": "u"}], None)
    assert len(held) == cache.SUGGEST_INDEX_BACKLOG  # the rest are dropped, not queued


def test_migrate_applies_once_under_the_lock_and_refuses_an_edited_file():
    db = FakeDB()
    with db.connection() as conn:
        assert migrate.apply(conn) == [1, 2, 3, 4]
        assert migrate.apply(conn) == []
    assert db.locks == ["lock", "unlock", "lock", "unlock"]
    assert set(db.ledger) == {1, 2, 3, 4}

    edited = [migrate.Migration(m.version, m.name, m.sql + "\n-- edit") for m in migrate.load()]
    with db.connection() as conn, pytest.raises(migrate.MigrationError):
        migrate.apply(conn, edited)
    assert db.locks[-1] == "unlock"


def test_migration_names_must_be_contiguous(tmp_path):
    (tmp_path / "0001_a.sql").write_text("SELECT 1;")
    (tmp_path / "0003_c.sql").write_text("SELECT 1;")
    with pytest.raises(migrate.MigrationError):
        migrate.load(tmp_path)


def test_results_round_trip_through_json():
    db = FakeDB()
    rc = cache.ResultCache(db, None, Config())
    p = params("ünïcode")
    rc.store(p, [{"url": "https://ü.test/", "title": "ünïcode ✓"}], None)
    assert rc.lookup(p).results == [{"url": "https://ü.test/", "title": "ünïcode ✓"}]
    assert json.loads(json.dumps(db.rows[p.key]["results"], ensure_ascii=False))


def test_http_transport_posts_the_body_and_reads_the_vector():
    import http.server
    import threading

    seen = {}
    vec = axis(11)

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            seen["path"] = self.path
            seen["auth"] = self.headers.get("Authorization")
            seen["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            out = json.dumps({"data": [{"embedding": vec, "index": 0}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *args):  # keep the query out of the test log
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        cfg = Config(embed_url=f"http://127.0.0.1:{srv.server_address[1]}/v1/embeddings", embed_timeout=2.0)
        assert EmbedClient(cfg).embed("hello  world") == pytest.approx(vec)
        assert seen["path"] == "/v1/embeddings"
        assert seen["body"] == {"model": "bge-m3-q8_0", "input": ["hello world"]}
        assert seen["auth"] is None
    finally:
        srv.shutdown()


def test_missing_key_or_repeated_failure_pauses_the_client(tmp_path):
    now = [100.0]
    cfg = Config(embed_url=URL, embed_token_file=str(tmp_path / "absent"))
    gw = FakeGateway({"q": axis(1)})
    emb = EmbedClient(cfg, transport=gw, clock=lambda: now[0])
    assert emb.embed("q") is None and gw.requests == []
    now[0] += 30
    assert emb.embed("q") is None and gw.requests == []  # still paused
    (tmp_path / "absent").write_text("b" * 64)
    now[0] += 31
    assert emb.embed("q") is not None and len(gw.requests) == 1

    down = FakeGateway({}, fail=True)
    emb2 = EmbedClient(Config(embed_url=URL), transport=down, clock=lambda: now[0])
    for _ in range(EmbedClient.PAUSE_AFTER):
        assert emb2.embed("q") is None
    assert len(down.requests) == EmbedClient.PAUSE_AFTER
    assert emb2.embed("q") is None and len(down.requests) == EmbedClient.PAUSE_AFTER


# --- G4: no pool connection across embed, a short pool wait that fails open -------


class PoolTimeout(Exception):
    """Stands in for psycopg_pool.PoolTimeout; matched by class name."""


class CountingPool:
    """FakeDB behind a pool of ``size`` connections that records how many are
    out while the gateway embeds, and times out instead of waiting."""

    def __init__(self, db, size=1):
        self.db = db
        self.size = size
        self.out = 0
        self.busy = False

    @contextlib.contextmanager
    def connection(self):
        if self.busy or self.out >= self.size:
            raise PoolTimeout("couldn't get a connection after 0.50 sec")
        self.out += 1
        try:
            with self.db.connection() as conn:
                yield conn
        finally:
            self.out -= 1


class WatchingGateway(FakeGateway):
    def __init__(self, table, pool, fail=False):
        super().__init__(table, fail=fail)
        self.pool = pool
        self.out_during_embed: list[int] = []

    def __call__(self, url, body, headers, timeout):
        self.out_during_embed.append(self.pool.out)
        return super().__call__(url, body, headers, timeout)


def test_lookup_returns_the_pool_connection_before_it_embeds():
    db = FakeDB()
    pool = CountingPool(db, size=1)
    cfg = Config(embed_url=URL)
    gw = WatchingGateway({"rust async": axis(1), "async rust": axis(1, tilt=0.2, j=2)}, pool)
    rc = cache.ResultCache(pool, EmbedClient(cfg, transport=gw), cfg)
    rc.store(params("rust async"), [{"url": "https://tokio.test"}], None)
    # With a pool of one, the semantic read can only run if the exact read
    # gave its connection back before the embed.
    found = rc.lookup(params("async rust"))
    assert found.kind == "semantic"
    assert gw.out_during_embed == [0, 0]


def test_a_busy_pool_fails_open_and_store_does_not_embed():
    db = FakeDB()
    pool = CountingPool(db)
    pool.busy = True
    emb, gw, cfg = client({"rust async": axis(1)})
    rc = cache.ResultCache(pool, emb, cfg)
    found = rc.lookup(params())
    assert found.kind == "miss" and found.results is None and found.embed_tried
    assert gw.requests == []
    assert rc.store(params(), [{"url": "u"}], found.embedding, embed_tried=found.embed_tried) is False
    assert gw.requests == []


def test_a_busy_pool_after_the_embed_keeps_the_vector_for_store():
    db = FakeDB()
    pool = CountingPool(db)
    emb, gw, cfg = client({"rust async": axis(1)})
    rc = cache.ResultCache(pool, emb, cfg)
    real_nearest = rc._nearest

    def busy_nearest(p, vec):
        pool.busy = True
        try:
            return real_nearest(p, vec)
        finally:
            pool.busy = False

    rc._nearest = busy_nearest
    found = rc.lookup(params())
    assert found.kind == "miss" and found.embedding is not None and found.embed_tried
    assert rc.store(params(), [{"url": "u"}], found.embedding, embed_tried=True)
    assert len(gw.requests) == 1 and db.rows[params().key]["vec"] is not None


def test_store_does_not_embed_again_after_a_failed_embed():
    db = FakeDB()
    emb, gw, cfg = client({}, fail=True)
    rc = cache.ResultCache(db, emb, cfg)
    found = rc.lookup(params())
    assert found.kind == "miss" and found.embedding is None and found.embed_tried
    assert len(gw.requests) == 1
    assert rc.store(params(), [{"url": "u"}], found.embedding, embed_tried=found.embed_tried)
    assert len(gw.requests) == 1  # no second embed, no second timeout
    assert db.rows[params().key]["vec"] is None


def test_other_database_errors_still_raise():
    class Broken:
        @contextlib.contextmanager
        def connection(self):
            raise RuntimeError("connection refused")
            yield  # pragma: no cover

    rc = cache.ResultCache(Broken(), None, Config())
    with pytest.raises(RuntimeError):
        rc.lookup(params())


FLOAT_SETTINGS = (
    "XOXD_PG_POOL_TIMEOUT",
    "XOXD_EMBED_TIMEOUT",
    "XOXD_EMBED_REQUEST_BUDGET",
    "XOXD_EMBED_RETRY_AFTER_MAX",
    "XOXD_COUNTER_INTERVAL",
    "XOXD_SEARCH_DEADLINE",
    "XOXD_REFRESH_AHEAD_SHARE",
    "SEARXNG_PG_SEMANTIC_THRESHOLD",
    "XOXD_SUGGEST_NEIGHBOUR_THRESHOLD",
    "XOXD_SUGGEST_UPSTREAM_TIMEOUT",
    "XOXD_SUGGEST_EMBED_TIMEOUT",
    "XOXD_SUGGEST_EMBED_THRESHOLD",
    "XOXD_VALKEY_CONNECT_TIMEOUT",
    "XOXD_VALKEY_TIMEOUT",
    "XOXD_VALKEY_RETRY_PAUSE",
)


def test_every_float_setting_is_read_from_the_env():
    import inspect

    src = inspect.getsource(Config.from_env)
    assert sorted(FLOAT_SETTINGS) == sorted(re.findall(r'_float\(\s*env, "([A-Z_]+)"', src))


@pytest.mark.parametrize("key", FLOAT_SETTINGS)
@pytest.mark.parametrize("raw", ["nan", "NaN", "inf", "-inf", "Infinity", "1e999"])
def test_float_settings_refuse_nan_and_infinity(key, raw):
    # NaN passes every "<= 0" check, and an infinite timeout never ends.
    with pytest.raises(ValueError, match=key):
        Config.from_env({key: raw})


def test_pool_timeout_defaults_to_half_a_second_and_reads_the_env():
    assert Config().pg_pool_timeout == 0.5
    assert Config.from_env({"XOXD_PG_POOL_TIMEOUT": "0.25"}).pg_pool_timeout == 0.25
    with pytest.raises(ValueError):
        Config.from_env({"XOXD_PG_POOL_TIMEOUT": "0"})


# --- G6: one deadline per embed, keep-alive per thread, Host, thread-safe counters ---


class _Gateway:
    """A local HTTP/1.1 gateway that counts connections and can trickle bytes."""

    def __init__(self, vec, trickle=0.0, drop_idle=False):
        import http.server
        import threading

        self.connections = 0
        self.hosts: list[str] = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def setup(self):
                outer.connections += 1
                super().setup()

            def do_POST(self):  # noqa: N802
                outer.hosts.append(self.headers.get("Host"))
                self.rfile.read(int(self.headers["Content-Length"]))
                out = json.dumps({"data": [{"embedding": vec, "index": 0}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                if trickle:
                    for i in range(0, len(out), 256):
                        self.wfile.write(out[i : i + 256])
                        self.wfile.flush()
                        time.sleep(trickle)
                else:
                    self.wfile.write(out)
                if drop_idle:
                    # Close without a Connection: close header, as a server
                    # does when its keep-alive idle timer fires.
                    self.close_connection = True

            def log_message(self, *args):
                pass

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/v1/embeddings"

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def test_embed_reuses_one_connection_per_thread_and_sends_the_host_name():
    import threading

    vec = axis(7)
    gw = _Gateway(vec)
    try:
        emb = EmbedClient(Config(embed_url=gw.url, embed_timeout=2.0))
        for _ in range(3):
            assert emb.embed("hello") == pytest.approx(vec)
        assert gw.connections == 1
        assert gw.hosts == ["models.xoxd.ai"] * 3

        other = threading.Thread(target=lambda: emb.embed("hello"))
        other.start()
        other.join(5)
        assert gw.connections == 2  # a second thread opens its own
    finally:
        gw.close()


def test_embed_reconnects_once_when_the_kept_connection_went_stale():
    vec = axis(8)
    gw = _Gateway(vec, drop_idle=True)
    try:
        emb = EmbedClient(Config(embed_url=gw.url, embed_timeout=2.0))
        for _ in range(3):
            assert emb.embed("a") == pytest.approx(vec)
        assert gw.connections == 3
        assert emb._failures == 0
    finally:
        gw.close()


def test_a_trickling_gateway_cannot_stretch_the_embed_past_its_deadline():
    # About 20 KB at 256 bytes every 50 milliseconds is about 4 seconds. Each
    # socket read would finish inside a per-operation 0.4 second timeout.
    vec = axis(9)
    gw = _Gateway(vec, trickle=0.05)
    try:
        emb = EmbedClient(Config(embed_url=gw.url, embed_timeout=0.4))
        started = time.monotonic()
        assert emb.embed("slow") is None
        assert time.monotonic() - started < 1.0
    finally:
        gw.close()


class _RawGateway:
    """A local socket server that reads one request and then trickles a raw
    reply one byte at a time, each byte well inside the socket timeout."""

    def __init__(self, head: bytes, tail: bytes = b"", gap: float = 0.05):
        import socket
        import threading

        self.lsock = socket.socket()
        self.lsock.bind(("127.0.0.1", 0))
        self.lsock.listen(4)
        self.url = f"http://127.0.0.1:{self.lsock.getsockname()[1]}/v1/embeddings"

        def serve():
            try:
                conn, _ = self.lsock.accept()
            except OSError:
                return
            with conn:
                try:
                    conn.recv(65536)
                    conn.sendall(head)
                    for i in range(len(tail)):
                        conn.sendall(tail[i : i + 1])
                        time.sleep(gap)
                except OSError:
                    pass

        threading.Thread(target=serve, daemon=True).start()

    def close(self):
        self.lsock.close()


def test_a_trickled_status_line_and_headers_cannot_stretch_the_embed():
    # The status line arrives at once. About 100 header bytes at one every
    # 50 milliseconds is about 5 seconds.
    head = b"HTTP/1.1 200 OK\r\n"
    tail = b"Content-Type: application/json\r\nX-Pad: " + b"p" * 40 + b"\r\nContent-Length: 2\r\n\r\n{}"
    gw = _RawGateway(head, tail)
    try:
        emb = EmbedClient(Config(embed_url=gw.url, embed_timeout=0.4))
        started = time.monotonic()
        assert emb.embed("slow") is None
        assert time.monotonic() - started < 1.0
        assert emb._failures == 1
    finally:
        gw.close()


def test_a_trickled_chunk_size_line_cannot_stretch_the_embed():
    head = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\n\r\n"
    # A chunk-size line with a 120 byte extension, sent one byte at a time.
    tail = b"10;" + b"x" * 120 + b"\r\n"
    gw = _RawGateway(head, tail)
    try:
        emb = EmbedClient(Config(embed_url=gw.url, embed_timeout=0.4))
        started = time.monotonic()
        assert emb.embed("slow") is None
        assert time.monotonic() - started < 1.0
        assert emb._failures == 1
    finally:
        gw.close()


def test_the_watchdog_leaves_a_finished_call_on_its_kept_connection():
    vec = axis(10)
    gw = _Gateway(vec)
    try:
        emb = EmbedClient(Config(embed_url=gw.url, embed_timeout=1.5))
        assert emb.embed("a") == pytest.approx(vec)
        time.sleep(1.6)  # past the first call's deadline: its timer was canceled
        assert emb.embed("b") == pytest.approx(vec)
        assert gw.connections == 1
    finally:
        gw.close()


def test_dns_runs_under_the_deadline(monkeypatch):
    import socket

    from xoxd_search import embed as embed_mod

    def slow(host, *args, **kwargs):
        time.sleep(2.0)
        raise socket.gaierror("no lookup in tests")

    monkeypatch.setattr(embed_mod.socket, "getaddrinfo", slow)
    emb = EmbedClient(Config(embed_url="http://slow.invalid:9/v1/embeddings", embed_timeout=0.3))
    started = time.monotonic()
    assert emb.embed("q") is None
    assert time.monotonic() - started < 1.0


def test_key_read_counts_against_the_deadline(tmp_path):
    now = [0.0]
    token = tmp_path / "token"
    token.write_text("k" * 64)
    seen = []

    def transport(url, body, headers, timeout):
        seen.append(timeout)
        raise TimeoutError("slow")

    class SlowClock:
        def __call__(self):
            now[0] += 0.3
            return now[0]

    emb = EmbedClient(Config(embed_url=URL, embed_token_file=str(token), embed_timeout=0.8), transport=transport, clock=SlowClock())
    assert emb.embed("q") is None
    assert seen and seen[0] < 0.8


def test_pause_counters_are_exact_under_threads():
    import threading

    down = FakeGateway({}, fail=True)
    # Eight slots and a text of each thread's own, so no call is skipped or
    # shared and each of the 1600 reaches the gateway.
    emb = EmbedClient(Config(embed_url=URL, embed_max_inflight=8), transport=down, clock=lambda: 0.0)
    emb.PAUSE_AFTER = 10**9  # count only
    threads = [
        threading.Thread(target=lambda i=i: [emb.embed(f"q{i}") for _ in range(200)]) for i in range(8)
    ]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert emb._failures == 1600


# --- refresh-ahead ---------------------------------------------------------------


def _stored(db, p, rc, remaining):
    assert rc.store(p, [{"url": "https://old.test", "title": "old"}], None, embed_tried=True)
    db.rows[p.key]["remaining"] = remaining


def _wait_idle(rc):
    deadline = time.monotonic() + 5
    while rc._refreshes.held and time.monotonic() < deadline:  # pylint: disable=protected-access
        time.sleep(0.01)
    assert rc._refreshes.held == 0  # pylint: disable=protected-access


def test_refresh_is_due_only_for_general_rows_in_their_last_quarter():
    assert cache.refresh_due("general", 899, 0.25)
    assert not cache.refresh_due("general", 900, 0.25)
    assert not cache.refresh_due("general", 10, 0)
    assert not cache.refresh_due("general", None, 0.25)
    assert not cache.refresh_due("news", 10, 0.25)
    assert not cache.refresh_due("general,news", 10, 0.25)
    assert not cache.refresh_due("science", 10, 0.25)
    assert not cache.refresh_due("", 10, 0.25)


def test_exact_hit_near_expiry_asks_for_a_refresh_and_still_answers():
    db = FakeDB()
    rc = cache.ResultCache(db, None, Config())
    p = params()
    _stored(db, p, rc, 3000)
    young = rc.lookup(p)
    assert young.kind == "exact" and not young.refresh
    db.rows[p.key]["remaining"] = 120
    old = rc.lookup(p)
    assert old.kind == "exact" and old.refresh
    assert old.results == [{"url": "https://old.test", "title": "old"}]


def test_news_row_near_expiry_asks_for_no_refresh():
    db = FakeDB()
    rc = cache.ResultCache(db, None, Config())
    p = params(cats="news")
    _stored(db, p, rc, 5)
    assert db.rows[p.key]["ttl"] == 300
    assert not rc.lookup(p).refresh


def test_refresh_ahead_share_zero_turns_it_off():
    db = FakeDB()
    rc = cache.ResultCache(db, None, Config(refresh_ahead_share=0.0))
    p = params()
    _stored(db, p, rc, 5)
    assert not rc.lookup(p).refresh


def test_refresh_stores_the_new_results_and_keeps_the_vector():
    db = FakeDB()
    emb, gw, cfg = client({"rust async": axis(1)})
    rc = cache.ResultCache(db, emb, cfg)
    p = params()
    first = rc.lookup(p)
    assert rc.store(p, [{"url": "https://old.test", "title": "old"}], first.embedding)
    calls = len(gw.requests)
    assert rc.refresh(p, lambda: [{"url": "https://new.test", "title": "new"}])
    _wait_idle(rc)
    row = db.rows[p.key]
    assert row["results"] == [{"url": "https://new.test", "title": "new"}]
    assert row["vec"] is not None and row["remaining"] == 3600
    assert len(gw.requests) == calls  # a refresh embeds nothing


def test_refresh_with_no_results_or_an_error_leaves_the_row():
    db = FakeDB()
    now = [0.0]
    rc = cache.ResultCache(db, None, Config(), clock=lambda: now[0])
    p = params()
    _stored(db, p, rc, 60)

    def boom():
        raise RuntimeError("engines down")

    assert rc.refresh(p, lambda: [])
    _wait_idle(rc)
    now[0] += cache.REFRESH_COOLDOWN
    assert rc.refresh(p, boom)
    _wait_idle(rc)
    row = db.rows[p.key]
    assert row["results"] == [{"url": "https://old.test", "title": "old"}] and row["remaining"] == 60


def test_a_degraded_refresh_with_fewer_results_keeps_the_old_row():
    db = FakeDB()
    rc = cache.ResultCache(db, None, Config())
    p = params()
    old = [{"url": f"https://old{i}.test", "title": f"old{i}"} for i in range(3)]
    assert rc.store(p, old, None, embed_tried=True)
    db.rows[p.key]["remaining"] = 60
    found = rc.lookup(p)
    assert found.count == 3
    thin = [{"url": "https://thin.test", "title": "thin"}]
    assert rc.refresh(p, lambda: cache.Fresh(thin, degraded=True), found.count)
    _wait_idle(rc)
    assert db.rows[p.key]["results"] == old and db.rows[p.key]["remaining"] == 60


def test_a_degraded_refresh_with_as_many_results_stores_for_five_minutes():
    db = FakeDB()
    rc = cache.ResultCache(db, None, Config())
    p = params()
    old = [{"url": f"https://old{i}.test", "title": f"old{i}"} for i in range(2)]
    assert rc.store(p, old, None, embed_tried=True)
    new = [{"url": f"https://new{i}.test", "title": f"new{i}"} for i in range(2)]
    assert rc.refresh(p, lambda: cache.Fresh(new, degraded=True), 2)
    _wait_idle(rc)
    assert db.rows[p.key]["results"] == new and db.rows[p.key]["ttl"] == 300


def test_a_refresh_that_brings_nothing_starts_a_five_minute_cooldown():
    db = FakeDB()
    now = [1000.0]
    rc = cache.ResultCache(db, None, Config(), clock=lambda: now[0])
    p = params()
    _stored(db, p, rc, 60)
    assert cache.REFRESH_COOLDOWN == 300

    def boom():
        raise RuntimeError("engines down")

    for failing in (lambda: [], boom, lambda: cache.Fresh([], degraded=True)):
        assert rc.refresh(p, failing)
        _wait_idle(rc)
        assert not rc.refresh(p, lambda: [{"url": "https://new.test", "title": "new"}])
        now[0] += 299
        assert not rc.refresh(p, lambda: [{"url": "https://new.test", "title": "new"}])
        now[0] += 1
    # Past the cooldown a refresh runs again, and a good one starts none.
    other = params(q="other")
    assert rc.refresh(other, lambda: [])  # another key has its own cooldown
    _wait_idle(rc)
    assert rc.refresh(p, lambda: [{"url": "https://new.test", "title": "new"}])
    _wait_idle(rc)
    assert db.rows[p.key]["results"] == [{"url": "https://new.test", "title": "new"}]
    assert rc.refresh(p, lambda: [{"url": "https://new2.test", "title": "new2"}])
    _wait_idle(rc)
    assert not rc.refresh(other, lambda: [])


def test_one_refresh_per_key_and_a_bounded_backlog():
    import threading  # pylint: disable=import-outside-toplevel

    db = FakeDB()
    rc = cache.ResultCache(db, None, Config())
    gate = threading.Event()
    ran = []

    def slow(tag):
        def run():
            gate.wait(5)
            ran.append(tag)
            return [{"url": f"https://{tag}.test", "title": tag}]

        return run

    p = params()
    assert rc.refresh(p, slow("a"))
    assert not rc.refresh(p, slow("a2"))  # the same key is already in flight
    others = [params(q=f"q{i}") for i in range(cache.REFRESH_BACKLOG + 2)]
    taken = [rc.refresh(o, slow(f"o{i}")) for i, o in enumerate(others)]
    assert sum(taken) == cache.REFRESH_BACKLOG - 1  # the cap counts the running one
    gate.set()
    _wait_idle(rc)
    assert "a" in ran and "a2" not in ran
    assert rc.refresh(p, slow("a3"))  # the key is free again
    _wait_idle(rc)


# --- answers and infoboxes in a row (TIN-9053) ------------------------------------

ENGINES = {"wikipedia", "currency"}


def test_only_engine_answers_and_infoboxes_are_kept():
    rows = cache.serialize_extras(
        [
            {"answer": "Your IP is: 192.0.2.1", "engine": "plugin: self_info"},
            {"answer": "42", "engine": "answerer: random"},
            {"answer": "1 EUR = 1.1 USD", "engine": "currency", "url": "https://c.test/"},
            {"answer": "hola", "engine": "wikipedia", "template": "answer/translations.html"},
            {"answer": "", "engine": "wikipedia"},
        ],
        [
            {"infobox": "MD5", "engine": "wikipedia", "id": "https://w.test/MD5", "engines": {"wikipedia"},
             "parsed_url": ["https", "w.test"], "urls": [{"title": "w", "url": "https://w.test/"}]},
            {"infobox": "Box", "engine": "plugin: x"},
        ],
        lambda name: name in ENGINES,
    )
    assert rows == [
        {"xoxd_extra": "answer", "engine": "currency", "answer": "1 EUR = 1.1 USD", "answer_url": "https://c.test/"},
        {"xoxd_extra": "infobox", "data": {"infobox": "MD5", "engine": "wikipedia", "id": "https://w.test/MD5",
                                           "urls": [{"title": "w", "url": "https://w.test/"}]}},
    ]
    json.dumps(rows)


def test_extras_never_replay_as_results_and_do_not_count():
    extras = cache.serialize_extras([{"answer": "1 EUR = 1.1 USD", "engine": "currency"}],
                                    [{"infobox": "Euro", "engine": "wikipedia", "url": "https://w.test/Euro"}],
                                    lambda name: name in ENGINES)
    rows = [{"url": "https://a.test/", "engine": "bing"}] + extras
    # restore_results, as in images before this change, skips them.
    assert [r["url"] for _, r in cache.restore_results(rows)] == ["https://a.test/"]
    assert not cache.replayable(extras)
    answers, boxes = cache.restore_extras(rows)
    assert answers == [{"engine": "currency", "answer": "1 EUR = 1.1 USD", "url": None}]
    assert [b["infobox"] for b in boxes] == ["Euro"]
    db = FakeDB()
    rc = cache.ResultCache(db, None, Config())
    assert rc.store(params(), rows, None)
    assert db.rows[params().key]["count"] == 1
    assert rc.lookup(params()).results == rows


# --- embed spaces: the served id and the stored tag (TIN-9155) -------------------

OLD_ID, NEW_ID = "bge-m3-q8_0", "bge-m3-q8_0-search"
PAIR = ((NEW_ID, OLD_ID),)
FLIP_TABLE = {"rust async": axis(1), "async rust": axis(1, tilt=0.2, j=2)}


def _store_under(db, model, query="rust async", url="https://tokio.test", **kw):
    emb, _, cfg = client(FLIP_TABLE, embed_model=model, **kw)
    rc = cache.ResultCache(db, emb, cfg)
    p = params(query)
    found = rc.lookup(p)
    assert found.kind == "miss" and found.embedding is not None
    assert rc.store(p, [{"url": url}], found.embedding)
    return p


def test_a_paired_id_reads_the_vectors_of_its_space():
    db = FakeDB()
    stored = _store_under(db, OLD_ID)
    assert db.rows[stored.key]["model"] == OLD_ID
    emb, gw, cfg = client(FLIP_TABLE, embed_model=NEW_ID, embed_spaces=PAIR)
    assert cfg.embed_space == OLD_ID
    found = cache.ResultCache(db, emb, cfg).lookup(params("async rust"))
    assert found.kind == "semantic" and found.results == [{"url": "https://tokio.test"}]
    # The call names the route that embeds. The lookup names the space.
    assert [body["model"] for _, body, _ in gw.requests] == [NEW_ID]


def test_a_paired_id_stores_the_space_tag_not_its_own_id():
    db = FakeDB()
    stored = _store_under(db, NEW_ID, embed_spaces=PAIR)
    assert db.rows[stored.key]["model"] == OLD_ID
    # The old id reads it back: the flip can be rolled back warm.
    emb, _, cfg = client(FLIP_TABLE, embed_model=OLD_ID, embed_spaces=PAIR)
    assert cache.ResultCache(db, emb, cfg).lookup(params("async rust")).kind == "semantic"


def test_an_unpaired_id_never_reads_another_ids_vectors():
    db = FakeDB()
    _store_under(db, OLD_ID)
    # No pair at all, and a pair that names some other id: both fail closed.
    for spaces in ((), (("bge-m3-q4_k_m", OLD_ID),)):
        emb, gw, cfg = client(FLIP_TABLE, embed_model=NEW_ID, embed_spaces=spaces)
        assert cfg.embed_space == NEW_ID
        found = cache.ResultCache(db, emb, cfg).lookup(params("async rust"))
        assert found.kind == "miss" and found.embedding is not None, spaces
        assert [body["model"] for _, body, _ in gw.requests] == [NEW_ID]


def test_a_mixed_store_answers_each_space_from_its_own_rows():
    db = FakeDB()
    old = _store_under(db, OLD_ID, query="rust async", url="https://old.test")
    other = _store_under(db, "e5-large", query="async rust", url="https://other.test")
    assert {db.rows[old.key]["model"], db.rows[other.key]["model"]} == {OLD_ID, "e5-large"}
    # The new id, paired, finds only the bge-m3 row, though the e5 row has the
    # nearer vector for "async rust".
    emb, _, cfg = client(FLIP_TABLE, embed_model=NEW_ID, embed_spaces=PAIR)
    rc = cache.ResultCache(db, emb, cfg)
    # "async rust" has an exact row of its own, and an exact hit has no space.
    assert rc.lookup(params("async rust")).results == [{"url": "https://other.test"}]
    found = rc._nearest(params("x"), FLIP_TABLE["async rust"])
    assert found is not None and json.loads(found[1]) == [{"url": "https://old.test"}]
    # Unpaired, the new id finds neither row.
    emb, _, cfg = client(FLIP_TABLE, embed_model=NEW_ID)
    assert cache.ResultCache(db, emb, cfg)._nearest(params("x"), FLIP_TABLE["async rust"]) is None
    # A late vector is tagged with the space as well.
    emb, _, cfg = client(FLIP_TABLE, embed_model=NEW_ID, embed_spaces=PAIR)
    late = params("late query")
    db.rows[late.key] = dict(db.rows[old.key], vec=None, model=None)
    fut = concurrent.futures.Future()
    fut.set_result(axis(3))
    cache.ResultCache(db, emb, cfg)._attach_vector(late, fut)
    assert db.rows[late.key]["model"] == OLD_ID
