# SPDX-License-Identifier: AGPL-3.0-or-later
"""Typeahead: cached queries, bge-m3 neighbours, SearXNG autocomplete, Valkey (TIN-8889)."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).absolute().parent))

from fakes import FakeDB, FakeGateway, FakeValkey, axis  # noqa: E402

from xoxd_search import cache, suggest  # noqa: E402
from xoxd_search.config import Config  # noqa: E402
from xoxd_search.embed import EmbedClient  # noqa: E402

URL = "https://models-switch.models.svc:8443/v1/embeddings"


def seed(db, query, hits, vec=None, lang="en", safe=0):
    p = cache.SearchParams(query, "general", lang, 1, safe)
    cache.ResultCache(db, None, Config()).store(p, [{"url": "u"}], vec)
    if vec is not None:
        db.rows[p.key]["model"] = "bge-m3-q8_0"
    db.rows[p.key]["hits"] = hits


def make(db=None, valkey=None, table=None, **kw):
    cfg = Config(embed_url=URL if table is not None else "", **kw)
    emb = EmbedClient(cfg, transport=FakeGateway(table)) if table is not None else None
    return suggest.Suggester(cfg, pool=db, valkey=valkey, embedder=emb)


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
    seed(db, "rust secret thing", 1)  # one search only: never offered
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
    vk = FakeValkey()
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


def test_broken_valkey_is_ignored():
    class Broken:
        def get(self, key):
            raise ConnectionError

        def setex(self, *a):
            raise ConnectionError

    db = FakeDB()
    seed(db, "rust async", 3)
    assert make(db, valkey=Broken()).suggest("rust", "en") == ["rust async"]


def test_opensearch_reply_is_the_shape_the_client_reads():
    body = json.loads(suggest.opensearch_reply("ru", ["rust", "ruby"]))
    assert body == ["ru", ["rust", "ruby"]]
    assert body[1] == ["rust", "ruby"]  # the SearXNG client reads o[1]


def test_no_database_means_upstream_only():
    s = make(None)
    assert s.suggest("rust", upstream=lambda q, lang: ["rust lang"]) == ["rust lang"]
