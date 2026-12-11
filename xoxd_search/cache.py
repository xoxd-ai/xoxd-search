# SPDX-License-Identifier: AGPL-3.0-or-later
"""PostgreSQL result cache with a bge-m3 semantic key.

A search first looks up its exact key: query, categories, language, page,
safe-search level, time range and the sorted list of engines it asks. On a miss
it embeds the query through the gateway and asks the HNSW cosine index for the
nearest cached query with the same filters and embedding model. A neighbour
closer than ``semantic_threshold`` answers the search. A search that ran its
engines stores its first 50 results, its vector and a TTL chosen by category.

A general row lives one hour. An exact hit in the last quarter of that hour
still answers from the row, and one background search runs the engines again
and stores the row anew (refresh-ahead). A search that includes news lives 300
seconds and is never refreshed ahead. Jess, TIN-8889 ``b4e1ce74``.

A search in which an engine did not answer lives at most ``DEGRADED_TTL``
seconds, so the page that names the missing engines is not served for an hour.
A refresh that comes back with a missing engine and fewer results than the row
holds leaves the row as it was. A refresh that returns nothing, fails or is
kept out so starts a cooldown of ``REFRESH_COOLDOWN`` seconds for its key.
"""

from __future__ import annotations

import concurrent.futures
import dataclasses
import hashlib
import json
import logging
import threading
import time
import typing as t

from . import counters as ctr
from . import embed as embed_mod
from .config import Config
from .embed import EmbedClient, vector_literal
from .vectors import VectorCache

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
# The longest life of a row stored while an engine did not answer.
DEGRADED_TTL = 300
# Categories whose rows are refreshed ahead of their expiry.
REFRESH_AHEAD_CATEGORIES = frozenset({"general"})
# Background refreshes waiting or running per process. Each one asks every
# engine of its search, so the cap bounds the egress a busy hour adds.
REFRESH_WORKERS = 1
REFRESH_BACKLOG = 4
# Seconds a key waits for its next refresh after one that brought nothing new.
REFRESH_COOLDOWN = 300
# Keys whose cooldown is remembered; past it expired entries are dropped.
REFRESH_COOLDOWN_KEYS = 4096
# Seconds after a failed replay of a key in which its searches store nothing.
# The first failure stores once, which repairs a row an older image wrote. A
# row that still fails is then not written again on every hit; it expires on
# its own TTL.
REPLAY_COOLDOWN = 300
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
  AND time_range = %(time_range)s
  AND engines = %(engines)s
ORDER BY query_embedding <=> %(vec)s::halfvec
LIMIT 1"""

HIT_SQL = "UPDATE searxng_cache SET hit_count = hit_count + 1 WHERE query_hash = %s"

STORE_SQL = """INSERT INTO searxng_cache
    (query_hash, query, categories, language, pageno, safesearch, time_range, engines,
     result_count, results_json, query_embedding, embed_model, expires_at)
VALUES (%(key)s, %(query)s, %(categories)s, %(language)s, %(pageno)s, %(safesearch)s,
        %(time_range)s, %(engines)s, %(count)s, %(results)s::jsonb, %(vec)s::halfvec, %(model)s,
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
    time_range: str = ""
    # The names of the engines the search asks, sorted and without repeats.
    engines: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "time_range", self.time_range or "")
        object.__setattr__(self, "engines", tuple(sorted({str(e) for e in self.engines})))

    @classmethod
    def from_search_query(cls, sq: t.Any) -> "SearchParams":
        return cls(
            query=sq.query,
            categories=",".join(sorted(sq.categories)),
            language=sq.lang,
            pageno=int(sq.pageno),
            safesearch=int(sq.safesearch),
            time_range=getattr(sq, "time_range", None) or "",
            engines=tuple(e.name for e in getattr(sq, "engineref_list", None) or ()),
        )

    @property
    def engines_text(self) -> str:
        return ",".join(self.engines)

    @property
    def key(self) -> str:
        return cache_key(
            self.query, self.categories, self.language, self.pageno, self.safesearch, self.time_range, self.engines
        )

    @property
    def ttl(self) -> int:
        return ttl_for(self.categories)


def cache_key(
    query: str,
    categories: str,
    language: str,
    pageno: int,
    safesearch: int = 0,
    time_range: str | None = "",
    engines: t.Iterable[str] = (),
) -> str:
    """The k8s-overlay-v2 key, plus the time range and the sorted engine list.

    With no time range and no engines the key is the overlay key byte for byte.
    A search with a time range or an engine list never shares a key with one
    without them."""
    raw = f"{query.strip().lower()}|{categories}|{language}|{pageno}|{safesearch}"
    names = sorted({str(e) for e in engines})
    if time_range or names:
        raw += "|" + json.dumps({"time_range": time_range or "", "engines": names}, separators=(",", ":"))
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


# A stored row's answers and infoboxes sit after its results, each one a dict
# with this key and no top-level "url". ``restore_results`` and images from
# before this key skip them, so they never become main results.
EXTRA_KEY = "xoxd_extra"
# The answer template of a plain text answer. Typed answers with a template of
# their own (translations, weather) are not stored.
PLAIN_ANSWER_TEMPLATE = "answer/legacy.html"
# Fields the container derives again from an infobox it takes.
INFOBOX_DERIVED = ("parsed_url", "positions", "score", "engines")


def is_extra(row: t.Any) -> bool:
    """Whether ``row`` is a stored answer or infobox, not a result."""
    return isinstance(row, dict) and EXTRA_KEY in row


def main_count(rows: t.Iterable[t.Any]) -> int:
    """The number of stored results, answers and infoboxes left out."""
    return sum(1 for row in rows if not is_extra(row))


def _field(obj: t.Any, name: str) -> t.Any:
    if hasattr(obj, "get"):
        return obj.get(name)
    return getattr(obj, name, None)


def _plain(value: t.Any, depth: int = 0) -> t.Any:
    """A JSON copy of ``value``: nested dicts and lists kept, anything else as text."""
    if isinstance(value, (str, int, float, bool, type(None))):
        return value
    if depth > 4:
        return str(value)
    if isinstance(value, dict) or hasattr(value, "items"):
        return {str(k): _plain(v, depth + 1) for k, v in value.items() if not str(k).startswith("_")}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_plain(v, depth + 1) for v in value]
    return str(value)


def serialize_extras(
    answers: t.Iterable[t.Any],
    infoboxes: t.Iterable[t.Any],
    from_engine: t.Callable[[str], bool],
) -> list[dict[str, t.Any]]:
    """The engine answers and infoboxes of a search, as rows to store after its
    results. ``from_engine`` names the engines. An answer from a plugin or an
    answerer is never stored: plugins answer again on every hit, and one of
    them (self_info) answers with the visitor's own address and user agent."""
    out: list[dict[str, t.Any]] = []
    for answer in answers:
        engine = _field(answer, "engine")
        text = _field(answer, "answer")
        if not (engine and from_engine(str(engine)) and isinstance(text, str) and text):
            continue
        if (_field(answer, "template") or PLAIN_ANSWER_TEMPLATE) != PLAIN_ANSWER_TEMPLATE:
            continue
        url = _field(answer, "url")
        out.append({EXTRA_KEY: "answer", "engine": str(engine), "answer": text,
                    "answer_url": url if isinstance(url, str) else None})
    for box in infoboxes:
        engine = _field(box, "engine")
        if not (engine and from_engine(str(engine)) and hasattr(box, "items")):
            continue
        data = {k: v for k, v in _plain(box).items() if k not in INFOBOX_DERIVED}
        if data.get("infobox"):
            out.append({EXTRA_KEY: "infobox", "data": data})
    return out


def restore_extras(rows: t.Iterable[t.Any]) -> tuple[list[dict[str, t.Any]], list[dict[str, t.Any]]]:
    """The stored answers, as ``{"engine", "answer", "url"}``, and the stored
    infobox dicts, in stored order."""
    answers: list[dict[str, t.Any]] = []
    infoboxes: list[dict[str, t.Any]] = []
    for row in rows:
        if not is_extra(row):
            continue
        if row[EXTRA_KEY] == "answer" and isinstance(row.get("answer"), str):
            answers.append({"engine": str(row.get("engine") or ""), "answer": row["answer"],
                            "url": row.get("answer_url")})
        elif row[EXTRA_KEY] == "infobox" and isinstance(row.get("data"), dict) and row["data"].get("infobox"):
            infoboxes.append(dict(row["data"]))
    return answers, infoboxes


def _decode(results_json: t.Any) -> list[dict[str, t.Any]]:
    return json.loads(results_json) if isinstance(results_json, (str, bytes)) else list(results_json)


# Fields the result container derives again when it takes a result: the parsed
# URL (stored as a list of strings), the merge positions and the score.
DERIVED_FIELDS = ("parsed_url", "positions", "score", "engines")


def replayable(rows: t.Iterable[t.Any]) -> bool:
    """Whether ``restore_results`` keeps at least one of ``rows``."""
    return any(isinstance(row, dict) and row.get("url") for row in rows)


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
    # The stored ``result_count`` of an exact hit.
    count: int | None = None


@dataclasses.dataclass
class Fresh:
    """What a background refresh brought back. ``degraded`` is true when an
    engine did not answer."""

    results: list[dict[str, t.Any]]
    degraded: bool = False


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
    write runs off the request path (``background``) and never fails a search.

    With Valkey (``use_valkey``) and ``embed_vector_ttl`` above 0, a query
    vector is read from Valkey before the gateway is asked, and every vector
    the gateway returns is kept there. ``counters`` counts each lookup."""

    EMBED_WORKERS = 4
    STORE_WORKERS = 2

    def __init__(
        self,
        pool: t.Any,
        embedder: EmbedClient | None,
        cfg: Config,
        suggest_embedder: EmbedClient | None = None,
        background: t.Callable[[t.Callable[[], None]], None] = _in_background,
        clock: t.Callable[[], float] = time.monotonic,
        counters: ctr.Counters | None = None,
        vectors: VectorCache | None = None,
    ):
        self.pool = pool
        self.counters = counters or ctr.Counters(cfg.counter_interval)
        self.vectors = vectors
        self.embedder = embedder
        self.cfg = cfg
        self._refreshes = Background(REFRESH_WORKERS, REFRESH_BACKLOG, "xoxd-refresh")
        self._refreshing: set[str] = set()
        self._refresh_lock = threading.Lock()
        # Key to the clock reading at which its cooldown ends.
        self._cooldown: dict[str, float] = {}
        # The same for keys whose stored row failed to replay.
        self._replay_cooldown: dict[str, float] = {}
        self._clock = clock
        self._embeds = Background(self.EMBED_WORKERS, cfg.background_backlog, "xoxd-embed")
        self._stores = Background(self.STORE_WORKERS, cfg.background_backlog, "xoxd-store")
        self.suggest_embedder = suggest_embedder
        self._background = background
        self._index_lock = threading.Lock()
        self._indexing = 0

    def use_valkey(self, valkey: t.Any) -> None:
        """Keep query vectors in ``valkey`` from now on. ``None``, a zero
        ``embed_vector_ttl`` or no embedder turn the vector cache off.

        The caller passes ``searx.valkeydb.client()`` on every search, which is
        ``None`` while Valkey is down and through its retry pause. The cache
        so drops a dead client at once and asks it nothing more, and takes
        the new client when Valkey is back (TIN-9053)."""
        if valkey is None or self.cfg.embed_vector_ttl <= 0 or self.embedder is None:
            self.vectors = None
            return
        if self.vectors is not None and self.vectors.valkey is valkey:
            return
        self.vectors = VectorCache(valkey, self.cfg.embed_model, self.cfg.embed_dimensions, self.cfg.embed_vector_ttl)

    def _embed_and_keep(self, query: str) -> tuple[list[float] | None, str | None]:
        """Ask the gateway, and keep a vector it returns in Valkey."""
        assert self.embedder is not None
        vec, reason = self.embedder.embed_result(query)
        vectors = self.vectors
        if vec is not None and vectors is not None:
            vectors.put(query, vec)
        return vec, reason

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

    def _exact(self, params: SearchParams) -> tuple[list[dict[str, t.Any]], float | None, int | None] | None:
        """The stored results, the seconds the row has left and its count."""
        with self.pool.connection() as conn:
            row = conn.execute(EXACT_SQL, (params.key,)).fetchone()
            if not row:
                return None
            conn.execute(HIT_SQL, (params.key,))
            remaining = float(row[2]) if len(row) > 2 and row[2] is not None else None
            count = int(row[1]) if len(row) > 1 and row[1] is not None else None
            return _decode(row[0]), remaining, count

    def _start_cooldown(self, key: str) -> None:
        with self._refresh_lock:
            _hold(self._cooldown, key, self._clock(), REFRESH_COOLDOWN)

    def replay_failed(self, params: SearchParams) -> bool:
        """Record that a found row could not be put back on the page. The
        caller then runs the engines. True: it may store their results. False:
        the key failed within ``REPLAY_COOLDOWN``, so it stores nothing, and a
        row that cannot replay costs one engine run per hit, not a write too."""
        key = params.key
        with self._refresh_lock:
            now = self._clock()
            end = self._replay_cooldown.get(key)
            if end is not None and now < end:
                return False
            self._replay_cooldown.pop(key, None)
            _hold(self._replay_cooldown, key, now, REPLAY_COOLDOWN)
        return True

    def refresh(
        self,
        params: SearchParams,
        run: t.Callable[[], "Fresh | list[dict[str, t.Any]]"],
        stored_count: int | None = None,
    ) -> bool:
        """Run ``run`` in the background and store what it returns under
        ``params``. ``run`` asks the engines and returns a ``Fresh`` or a plain
        list of serialized results.

        One refresh per key runs at a time in this process, and at most
        ``REFRESH_BACKLOG`` wait. A refresh that returns nothing, or fails,
        leaves the row as it was, so the row then expires on time. A degraded
        refresh with fewer results than ``stored_count`` leaves the row too.
        Each of those three starts the key's cooldown, in which ``refresh``
        starts nothing. The stored row keeps its vector (``STORE_SQL``); no
        embed call is made."""
        key = params.key
        with self._refresh_lock:
            end = self._cooldown.get(key)
            if end is not None:
                if self._clock() < end:
                    return False
                del self._cooldown[key]
            if key in self._refreshing:
                return False
            self._refreshing.add(key)

        def work() -> None:
            kept = True
            try:
                fresh = run()
                if not isinstance(fresh, Fresh):
                    fresh = Fresh(list(fresh or []))
                worse = fresh.degraded and stored_count is not None and main_count(fresh.results) < stored_count
                if replayable(fresh.results) and not worse:
                    kept = not self._write(params, fresh.results, None, degraded=fresh.degraded)
            except Exception as exc:  # pylint: disable=broad-except
                log.info("refresh-ahead failed: %s", exc.__class__.__name__)
            finally:
                if kept:
                    self._start_cooldown(key)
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
                    "time_range": params.time_range,
                    "engines": params.engines_text,
                },
            ).fetchone()
            if row and row[3] is not None and float(row[3]) < self.cfg.semantic_threshold:
                conn.execute(HIT_SQL, (row[0],))
                return row
            return None

    def _embed_within_budget(
        self, query: str
    ) -> tuple[list[float] | None, concurrent.futures.Future | None, str | None]:
        """The vector, or ``None``, the still running call and the counter
        that names why the search has no vector."""
        assert self.embedder is not None
        vectors = self.vectors
        if vectors is not None:
            vec = vectors.get(query)
            if vec is not None:
                self.counters.add(ctr.VECTOR_HIT)
                return vec, None, None
        budget = self.cfg.embed_request_budget
        if budget <= 0:
            vec, reason = self._embed_and_keep(query)
            return vec, None, _skip_counter(reason)
        fut = self._embeds.submit(self._embed_and_keep, query)
        if fut is None:
            log.info("embed backlog full; search runs without a vector")
            return None, None, ctr.SKIP_BACKLOG
        try:
            vec, reason = fut.result(timeout=budget)
            return vec, None, _skip_counter(reason)
        except concurrent.futures.TimeoutError:
            return None, fut, ctr.SKIP_LATE
        except Exception as exc:  # pylint: disable=broad-except
            log.info("embed failed: %s", exc.__class__.__name__)
            return None, None, ctr.SKIP_FAILED

    def lookup(self, params: SearchParams) -> Lookup:
        try:
            exact = self._exact(params)
        except Exception as exc:  # pylint: disable=broad-except
            if not _is_pool_timeout(exc):
                raise
            log.warning("PG cache pool busy; search runs uncached")
            self._missed(ctr.SKIP_POOL)
            return Lookup(None, "miss", embed_tried=True)
        if exact is not None:
            results, remaining, count = exact
            due = refresh_due(params.categories, remaining, self.cfg.refresh_ahead_share)
            self.counters.add(ctr.EXACT_HIT)
            return Lookup(results, "exact", refresh=due, count=count)

        if self.embedder is None:
            self._missed(None)
            return Lookup(None, "miss")
        vec, pending, skipped = self._embed_within_budget(params.query)
        if vec is None:
            self._missed(skipped or ctr.SKIP_FAILED)
            return Lookup(None, "miss", embed_tried=True, pending=pending)
        try:
            row = self._nearest(params, vec)
        except Exception as exc:  # pylint: disable=broad-except
            if not _is_pool_timeout(exc):
                raise
            log.warning("PG cache pool busy; semantic lookup skipped")
            self._missed(ctr.SKIP_POOL)
            return Lookup(None, "miss", vec, embed_tried=True)
        if row is not None:
            self.counters.add(ctr.SEMANTIC_HIT)
            return Lookup(_decode(row[1]), "semantic", vec, float(row[3]), embed_tried=True)
        self._missed(None)
        return Lookup(None, "miss", vec, embed_tried=True)

    def _missed(self, skipped: str | None) -> None:
        if skipped is not None:
            self.counters.add(skipped)
        self.counters.add(ctr.MISS)

    def store(
        self,
        params: SearchParams,
        results: list[dict[str, t.Any]],
        embedding: list[float] | None,
        embed_tried: bool = False,
        pending: concurrent.futures.Future | None = None,
        degraded: bool = False,
    ) -> bool:
        """Store a search that ran its engines. ``degraded`` (an engine did not
        answer) caps the row's life at ``DEGRADED_TTL``. Results of which no
        row has a URL are not stored: no hit could replay them."""
        if not replayable(results):
            return False
        if embedding is None and pending is None and self.embedder is not None and not embed_tried:
            embedding = self._embed_and_keep(params.query)[0]
        if self.cfg.cache_store_async:
            if self._stores.submit(self._store_later, params, results, embedding, pending, degraded) is None:
                log.warning("PG cache store backlog full; results not stored")
                self.counters.add(ctr.STORE_DROPPED)
                return False
            return True
        if embedding is None and pending is not None and pending.done():
            embedding, pending = _vector_of(pending), None
        if not self._write(params, results, embedding, degraded=degraded):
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
        degraded: bool = False,
    ) -> None:
        try:
            if embedding is None and pending is not None:
                # The call is bounded by embed_timeout from its own start.
                embedding = _vector_of(pending, self.cfg.embed_timeout)
            self._write(params, results, embedding, degraded=degraded)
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

    def _write(
        self,
        params: SearchParams,
        results: list[dict[str, t.Any]],
        embedding: list[float] | None,
        degraded: bool = False,
    ) -> bool:
        ttl = min(params.ttl, DEGRADED_TTL) if degraded else params.ttl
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
                        "time_range": params.time_range,
                        "engines": params.engines_text,
                        "count": main_count(results),
                        "results": json.dumps(results, ensure_ascii=False),
                        "vec": vector_literal(embedding) if embedding is not None else None,
                        "model": self.cfg.embed_model if embedding is not None else None,
                        "ttl": ttl,
                    },
                )
        except Exception as exc:  # pylint: disable=broad-except
            if not _is_pool_timeout(exc):
                raise
            log.warning("PG cache pool busy; results not stored")
            self.counters.add(ctr.STORE_DROPPED)
            return False
        self._index_for_suggest(params)
        return True


def _hold(cooldowns: dict[str, float], key: str, now: float, seconds: float) -> None:
    """Start ``key``'s cooldown. Past ``REFRESH_COOLDOWN_KEYS`` keys the ended
    ones are dropped first; a full table starts none."""
    if len(cooldowns) >= REFRESH_COOLDOWN_KEYS:
        for k in [k for k, end in cooldowns.items() if end <= now]:
            del cooldowns[k]
    if len(cooldowns) < REFRESH_COOLDOWN_KEYS:
        cooldowns[key] = now + seconds


def _vector_of(fut: concurrent.futures.Future, timeout: float | None = 0) -> list[float] | None:
    """The vector a background embed returned, or ``None``."""
    try:
        got = fut.result(timeout=timeout)
    except Exception:  # pylint: disable=broad-except
        return None
    # ``_embed_and_keep`` returns the vector and the reason it has none.
    return got[0] if isinstance(got, tuple) else got


_SKIP_COUNTERS = {
    embed_mod.SKIP_INFLIGHT: ctr.SKIP_INFLIGHT,
    embed_mod.SKIP_REFUSED: ctr.SKIP_REFUSED,
}


def _skip_counter(reason: str | None) -> str | None:
    """The counter for an embed that gave no vector, ``None`` when it gave one."""
    if reason is None:
        return None
    return _SKIP_COUNTERS.get(reason, ctr.SKIP_FAILED)
