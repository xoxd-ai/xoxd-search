# SPDX-License-Identifier: AGPL-3.0-or-later
"""PostgreSQL result cache with a bge-m3 semantic key.

A search first looks up its exact key: query, categories, language, page and
safe-search level. On a miss it embeds the query through the gateway and asks
the HNSW cosine index for the nearest cached query with the same categories,
language, page, safe-search level and embedding model. A neighbour closer than
``semantic_threshold`` answers the search. A search that ran its engines stores
its first 50 results, its vector and a TTL chosen by category.

A general row lives one hour. An exact hit in the last quarter of that hour
still answers from the row, and one background search runs the engines again
and stores the row anew (refresh-ahead). A search that includes news lives 300
seconds and is never refreshed ahead. Jess, TIN-8889 ``b4e1ce74``.
"""

from __future__ import annotations

import concurrent.futures
import dataclasses
import hashlib
import json
import logging
import threading
import typing as t

from .config import Config
from .embed import EmbedClient, vector_literal

log = logging.getLogger("xoxd_search.cache")

# Category TTLs in seconds; a multi-category search takes the longest, except
# that a search which includes news lives no longer than news does.
CATEGORY_TTLS = {
    "science": 86400,
    "images": 43200,
    "videos": 21600,
    "music": 21600,
    "files": 10800,
    "map": 3600,
    "it": 600,
    "general": 3600,
    "news": 300,
}
DEFAULT_TTL = 300
# Categories whose rows are refreshed ahead of their expiry.
REFRESH_AHEAD_CATEGORIES = frozenset({"general"})
# Background refreshes waiting or running per process. Each one asks every
# engine of its search, so the cap bounds the egress a busy hour adds.
REFRESH_WORKERS = 1
REFRESH_BACKLOG = 4
MAX_STORED_RESULTS = 50

EXACT_SQL = """SELECT results_json, result_count,
       EXTRACT(EPOCH FROM (expires_at - NOW())) AS remaining
FROM searxng_cache
WHERE query_hash = %s AND expires_at > NOW()"""

SEMANTIC_SQL = """SELECT query_hash, results_json, result_count,
       query_embedding <=> %(vec)s::halfvec AS distance
FROM searxng_cache
WHERE query_embedding IS NOT NULL
  AND expires_at > NOW()
  AND embed_model = %(model)s
  AND categories = %(categories)s
  AND language = %(language)s
  AND pageno = %(pageno)s
  AND safesearch = %(safesearch)s
ORDER BY query_embedding <=> %(vec)s::halfvec
LIMIT 1"""

HIT_SQL = "UPDATE searxng_cache SET hit_count = hit_count + 1 WHERE query_hash = %s"

STORE_SQL = """INSERT INTO searxng_cache
    (query_hash, query, categories, language, pageno, safesearch, result_count,
     results_json, query_embedding, embed_model, expires_at)
VALUES (%(key)s, %(query)s, %(categories)s, %(language)s, %(pageno)s, %(safesearch)s,
        %(count)s, %(results)s::jsonb, %(vec)s::halfvec, %(model)s,
        NOW() + make_interval(secs => %(ttl)s))
ON CONFLICT (query_hash) DO UPDATE SET
    results_json = EXCLUDED.results_json,
    result_count = EXCLUDED.result_count,
    query_embedding = COALESCE(EXCLUDED.query_embedding, searxng_cache.query_embedding),
    embed_model = COALESCE(EXCLUDED.embed_model, searxng_cache.embed_model),
    expires_at = EXCLUDED.expires_at"""


# The typeahead's small vector, written after the row exists (migration 0003).
SUGGEST_INDEX_SQL = """UPDATE searxng_cache
SET suggest_embedding = %(vec)s::halfvec, suggest_embed_model = %(model)s
WHERE query_hash = %(key)s"""

# Small-vector writes waiting or running. Past it a write is dropped: the row
# gets its vector the next time a search stores it.
SUGGEST_INDEX_BACKLOG = 32

_INDEX_POOL = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="xoxd-suggest-index")


def _in_background(fn: t.Callable[[], None]) -> None:
    _INDEX_POOL.submit(fn)


@dataclasses.dataclass(frozen=True)
class SearchParams:
    query: str
    categories: str
    language: str
    pageno: int
    safesearch: int

    @classmethod
    def from_search_query(cls, sq: t.Any) -> "SearchParams":
        return cls(
            query=sq.query,
            categories=",".join(sorted(sq.categories)),
            language=sq.lang,
            pageno=int(sq.pageno),
            safesearch=int(sq.safesearch),
        )

    @property
    def key(self) -> str:
        return cache_key(self.query, self.categories, self.language, self.pageno, self.safesearch)

    @property
    def ttl(self) -> int:
        return ttl_for(self.categories)


def cache_key(query: str, categories: str, language: str, pageno: int, safesearch: int = 0) -> str:
    """The k8s-overlay-v2 key, kept byte for byte so live rows still match."""
    raw = f"{query.strip().lower()}|{categories}|{language}|{pageno}|{safesearch}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def ttl_for(categories: str) -> int:
    cats = [c.strip() for c in categories.split(",") if c.strip()]
    if not cats:
        return DEFAULT_TTL
    if "news" in cats:
        return CATEGORY_TTLS["news"]
    return max(CATEGORY_TTLS.get(c, DEFAULT_TTL) for c in cats)


def refresh_due(categories: str, remaining: float | None, share: float) -> bool:
    """Whether an exact hit on a row with ``remaining`` seconds to live should
    start a refresh: the search is general only, and the row is in the last
    ``share`` of its life. ``share`` 0 turns refresh-ahead off."""
    if share <= 0 or remaining is None:
        return False
    cats = {c.strip() for c in categories.split(",") if c.strip()}
    if not cats or not cats <= REFRESH_AHEAD_CATEGORIES:
        return False
    return float(remaining) < ttl_for(categories) * share


def serialize_results(ordered: t.Iterable[t.Any], limit: int = MAX_STORED_RESULTS) -> list[dict[str, t.Any]]:
    """Plain JSON copies of result objects (dicts, MainResult or LegacyResult)."""
    out: list[dict[str, t.Any]] = []
    for r in ordered:
        if len(out) >= limit:
            break
        if hasattr(r, "items"):
            items = r.items()
        elif hasattr(r, "__dict__"):
            items = vars(r).items()
        elif hasattr(r, "__struct_fields__"):
            # A typed result (msgspec.Struct, MainResult) has no __dict__.
            items = ((f, getattr(r, f, None)) for f in r.__struct_fields__)
        else:
            continue
        result: dict[str, t.Any] = {}
        for k, v in items:
            if k.startswith("_"):
                continue
            if isinstance(v, (str, int, float, bool, type(None))):
                result[k] = v
            elif isinstance(v, (list, tuple)):
                result[k] = [str(x) for x in v]
        if result:
            out.append(result)
    return out


def _decode(results_json: t.Any) -> list[dict[str, t.Any]]:
    return json.loads(results_json) if isinstance(results_json, (str, bytes)) else list(results_json)


# Fields the result container derives again when it takes a result: the parsed
# URL (stored as a list of strings), the merge positions and the score.
DERIVED_FIELDS = ("parsed_url", "positions", "score", "engines")


def restore_results(rows: t.Iterable[dict[str, t.Any]]) -> list[tuple[str, dict[str, t.Any]]]:
    """Stored rows as ``(engine, result dict)`` pairs for
    ``ResultContainer.extend(engine, [result])``. The derived fields are
    dropped so the container rebuilds them from ``url``; a row without a URL
    is skipped, since the container cannot hash it."""
    out: list[tuple[str, dict[str, t.Any]]] = []
    for row in rows:
        if not isinstance(row, dict) or not row.get("url"):
            continue
        result = {k: v for k, v in row.items() if k not in DERIVED_FIELDS}
        out.append((str(result.get("engine") or ""), result))
    return out


VECTOR_SQL = """UPDATE searxng_cache
SET query_embedding = %(vec)s::halfvec, embed_model = %(model)s
WHERE query_hash = %(key)s AND query_embedding IS NULL"""


class Background:
    """A small thread pool with a cap on the work it holds.

    ``submit`` returns ``None`` instead of queueing past ``backlog``: a slow
    backend then costs skipped work, never a growing queue of threads."""

    def __init__(self, workers: int, backlog: int, name: str):
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=workers, thread_name_prefix=name)
        self._lock = threading.Lock()
        self._held = 0
        self.backlog = backlog

    def _done(self, _: concurrent.futures.Future) -> None:
        with self._lock:
            self._held -= 1

    def submit(self, fn: t.Callable[..., t.Any], *args: t.Any) -> concurrent.futures.Future | None:
        with self._lock:
            if self._held >= self.backlog:
                return None
            self._held += 1
        try:
            fut = self._pool.submit(fn, *args)
        except RuntimeError:  # the interpreter is shutting down
            with self._lock:
                self._held -= 1
            return None
        fut.add_done_callback(self._done)
        return fut

    @property
    def held(self) -> int:
        with self._lock:
            return self._held


@dataclasses.dataclass
class Lookup:
    results: list[dict[str, t.Any]] | None
    kind: str  # "exact", "semantic" or "miss"
    embedding: list[float] | None = None
    distance: float | None = None
    # True when the lookup already asked the gateway, or gave up on the pool.
    # ``store`` then never embeds again: a second call after a timeout costs a
    # second timeout on the request path.
    embed_tried: bool = False
    # The embed still running after ``embed_request_budget``; ``store`` takes
    # its vector when it arrives.
    pending: concurrent.futures.Future | None = None
    # An exact hit near its expiry: the caller answers from it and hands
    # ``ResultCache.refresh`` a search to run in the background.
    refresh: bool = False


def _is_pool_timeout(exc: BaseException) -> bool:
    """psycopg_pool.PoolTimeout, matched by name so tests need no psycopg."""
    return any(c.__name__ == "PoolTimeout" for c in type(exc).__mro__)


class ResultCache:
    """Lookup and store. No pool connection is held while the gateway embeds:
    the exact read returns its connection first, and the semantic read takes a
    new one after the vector arrives. A pool wait past ``pg_pool_timeout``
    fails open, so the search runs its engines.

    With ``embed_request_budget`` set, the embed runs on a background thread
    and the search waits only the budget for it. A late vector reaches the
    stored row through ``VECTOR_SQL``. With ``cache_store_async`` set, the
    write runs on a background thread too.

    With a typeahead embedder, a stored query also gets its small vector. That
    write runs off the request path (``background``) and never fails a search."""

    EMBED_WORKERS = 4
    STORE_WORKERS = 2

    def __init__(
        self,
        pool: t.Any,
        embedder: EmbedClient | None,
        cfg: Config,
        suggest_embedder: EmbedClient | None = None,
        background: t.Callable[[t.Callable[[], None]], None] = _in_background,
    ):
        self.pool = pool
        self.embedder = embedder
        self.cfg = cfg
        self._refreshes = Background(REFRESH_WORKERS, REFRESH_BACKLOG, "xoxd-refresh")
        self._refreshing: set[str] = set()
        self._refresh_lock = threading.Lock()
        self._embeds = Background(self.EMBED_WORKERS, cfg.background_backlog, "xoxd-embed")
        self._stores = Background(self.STORE_WORKERS, cfg.background_backlog, "xoxd-store")
        self.suggest_embedder = suggest_embedder
        self._background = background
        self._index_lock = threading.Lock()
        self._indexing = 0

    def _index_for_suggest(self, params: SearchParams) -> None:
        """Queue the small-space vector of a stored query."""
        if self.suggest_embedder is None:
            return
        with self._index_lock:
            if self._indexing >= SUGGEST_INDEX_BACKLOG:
                return
            self._indexing += 1

        def run() -> None:
            try:
                vec = self.suggest_embedder.embed(params.query)
                if vec is None:
                    return
                with self.pool.connection() as conn:
                    conn.execute(
                        SUGGEST_INDEX_SQL,
                        {"vec": vector_literal(vec), "model": self.cfg.suggest_embed_model, "key": params.key},
                    )
            except Exception as exc:  # pylint: disable=broad-except
                log.info("typeahead vector not stored: %s", exc.__class__.__name__)
            finally:
                with self._index_lock:
                    self._indexing -= 1

        try:
            self._background(run)
        except Exception:  # pylint: disable=broad-except
            with self._index_lock:
                self._indexing -= 1

    def _exact(self, params: SearchParams) -> tuple[list[dict[str, t.Any]], float | None] | None:
        """The stored results and the seconds the row has left."""
        with self.pool.connection() as conn:
            row = conn.execute(EXACT_SQL, (params.key,)).fetchone()
            if not row:
                return None
            conn.execute(HIT_SQL, (params.key,))
            remaining = float(row[2]) if len(row) > 2 and row[2] is not None else None
            return _decode(row[0]), remaining

    def refresh(self, params: SearchParams, run: t.Callable[[], list[dict[str, t.Any]]]) -> bool:
        """Run ``run`` in the background and store what it returns under
        ``params``. ``run`` asks the engines and returns serialized results.

        One refresh per key runs at a time in this process, and at most
        ``REFRESH_BACKLOG`` wait. A refresh that returns nothing, or fails,
        leaves the row as it was, so the row then expires on time. The stored
        row keeps its vector (``STORE_SQL``); no embed call is made."""
        key = params.key
        with self._refresh_lock:
            if key in self._refreshing:
                return False
            self._refreshing.add(key)

        def work() -> None:
            try:
                results = run()
                if results:
                    self._write(params, results, None)
            except Exception as exc:  # pylint: disable=broad-except
                log.info("refresh-ahead failed: %s", exc.__class__.__name__)
            finally:
                with self._refresh_lock:
                    self._refreshing.discard(key)

        if self._refreshes.submit(work) is None:
            with self._refresh_lock:
                self._refreshing.discard(key)
            return False
        return True

    def _nearest(self, params: SearchParams, vec: list[float]) -> tuple[t.Any, ...] | None:
        with self.pool.connection() as conn:
            row = conn.execute(
                SEMANTIC_SQL,
                {
                    "vec": vector_literal(vec),
                    "model": self.cfg.embed_model,
                    "categories": params.categories,
                    "language": params.language,
                    "pageno": params.pageno,
                    "safesearch": params.safesearch,
                },
            ).fetchone()
            if row and row[3] is not None and float(row[3]) < self.cfg.semantic_threshold:
                conn.execute(HIT_SQL, (row[0],))
                return row
            return None

    def _embed_within_budget(self, query: str) -> tuple[list[float] | None, concurrent.futures.Future | None]:
        """The vector, or ``None`` and the still running call."""
        assert self.embedder is not None
        budget = self.cfg.embed_request_budget
        if budget <= 0:
            return self.embedder.embed(query), None
        fut = self._embeds.submit(self.embedder.embed, query)
        if fut is None:
            log.info("embed backlog full; search runs without a vector")
            return None, None
        try:
            return fut.result(timeout=budget), None
        except concurrent.futures.TimeoutError:
            return None, fut
        except Exception as exc:  # pylint: disable=broad-except
            log.info("embed failed: %s", exc.__class__.__name__)
            return None, None

    def lookup(self, params: SearchParams) -> Lookup:
        try:
            exact = self._exact(params)
        except Exception as exc:  # pylint: disable=broad-except
            if not _is_pool_timeout(exc):
                raise
            log.warning("PG cache pool busy; search runs uncached")
            return Lookup(None, "miss", embed_tried=True)
        if exact is not None:
            results, remaining = exact
            due = refresh_due(params.categories, remaining, self.cfg.refresh_ahead_share)
            return Lookup(results, "exact", refresh=due)

        if self.embedder is None:
            return Lookup(None, "miss")
        vec, pending = self._embed_within_budget(params.query)
        if vec is None:
            return Lookup(None, "miss", embed_tried=True, pending=pending)
        try:
            row = self._nearest(params, vec)
        except Exception as exc:  # pylint: disable=broad-except
            if not _is_pool_timeout(exc):
                raise
            log.warning("PG cache pool busy; semantic lookup skipped")
            return Lookup(None, "miss", vec, embed_tried=True)
        if row is not None:
            return Lookup(_decode(row[1]), "semantic", vec, float(row[3]), embed_tried=True)
        return Lookup(None, "miss", vec, embed_tried=True)

    def store(
        self,
        params: SearchParams,
        results: list[dict[str, t.Any]],
        embedding: list[float] | None,
        embed_tried: bool = False,
        pending: concurrent.futures.Future | None = None,
    ) -> bool:
        if not results:
            return False
        if embedding is None and pending is None and self.embedder is not None and not embed_tried:
            embedding = self.embedder.embed(params.query)
        if self.cfg.cache_store_async:
            if self._stores.submit(self._store_later, params, results, embedding, pending) is None:
                log.warning("PG cache store backlog full; results not stored")
                return False
            return True
        if embedding is None and pending is not None and pending.done():
            embedding, pending = _vector_of(pending), None
        if not self._write(params, results, embedding):
            return False
        if embedding is None and pending is not None:
            # Added after the write, so the UPDATE finds the row.
            pending.add_done_callback(lambda fut: self._stores.submit(self._attach_vector, params, fut))
        return True

    def _store_later(
        self,
        params: SearchParams,
        results: list[dict[str, t.Any]],
        embedding: list[float] | None,
        pending: concurrent.futures.Future | None,
    ) -> None:
        try:
            if embedding is None and pending is not None:
                # The call is bounded by embed_timeout from its own start.
                embedding = _vector_of(pending, self.cfg.embed_timeout)
            self._write(params, results, embedding)
        except Exception as exc:  # pylint: disable=broad-except
            log.warning("PG cache write error: %s", exc.__class__.__name__)

    def _attach_vector(self, params: SearchParams, fut: concurrent.futures.Future) -> None:
        vec = _vector_of(fut)
        if vec is None:
            return
        try:
            with self.pool.connection() as conn:
                conn.execute(
                    VECTOR_SQL, {"vec": vector_literal(vec), "model": self.cfg.embed_model, "key": params.key}
                )
        except Exception as exc:  # pylint: disable=broad-except
            log.info("late vector not stored: %s", exc.__class__.__name__)

    def _write(self, params: SearchParams, results: list[dict[str, t.Any]], embedding: list[float] | None) -> bool:
        try:
            with self.pool.connection() as conn:
                conn.execute(
                    STORE_SQL,
                    {
                        "key": params.key,
                        "query": params.query[:500],
                        "categories": params.categories,
                        "language": params.language,
                        "pageno": params.pageno,
                        "safesearch": params.safesearch,
                        "count": len(results),
                        "results": json.dumps(results, ensure_ascii=False),
                        "vec": vector_literal(embedding) if embedding is not None else None,
                        "model": self.cfg.embed_model if embedding is not None else None,
                        "ttl": params.ttl,
                    },
                )
        except Exception as exc:  # pylint: disable=broad-except
            if not _is_pool_timeout(exc):
                raise
            log.warning("PG cache pool busy; results not stored")
            return False
        self._index_for_suggest(params)
        return True


def _vector_of(fut: concurrent.futures.Future, timeout: float | None = 0) -> list[float] | None:
    """The vector a background embed returned, or ``None``."""
    try:
        return fut.result(timeout=timeout)
    except Exception:  # pylint: disable=broad-except
        return None
