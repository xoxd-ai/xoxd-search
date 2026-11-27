# SPDX-License-Identifier: AGPL-3.0-or-later
"""Result cache, embedding client and migrations (TIN-8889)."""

from __future__ import annotations

import hashlib
import json
import re
import sys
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


def test_ttl_takes_the_longest_category():
    assert cache.ttl_for("general") == 300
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
    assert row["model"] == "bge-m3-q8_0" and len(row["vec"]) == 1024 and row["ttl"] == 300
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
    assert [m.version for m in migs] == [1, 2]
    # Check the statements, not the comment that explains the old column.
    m2 = re.sub(r"--[^\n]*", "", migs[1].sql)
    assert "DROP COLUMN IF EXISTS query_embedding" in m2
    assert "halfvec(1024)" in m2
    assert re.search(r"USING hnsw \(query_embedding halfvec_cosine_ops\)", m2)
    assert "text_pattern_ops" in m2
    assert "vector(384)" not in m2


def test_migrate_applies_once_under_the_lock_and_refuses_an_edited_file():
    db = FakeDB()
    with db.connection() as conn:
        assert migrate.apply(conn) == [1, 2]
        assert migrate.apply(conn) == []
    assert db.locks == ["lock", "unlock", "lock", "unlock"]
    assert set(db.ledger) == {1, 2}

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
    rc.store(p, [{"title": "ünïcode ✓"}], None)
    assert rc.lookup(p).results == [{"title": "ünïcode ✓"}]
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
