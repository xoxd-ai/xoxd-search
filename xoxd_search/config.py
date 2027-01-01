# SPDX-License-Identifier: AGPL-3.0-or-later
"""Runtime configuration, read from the environment the Deployment sets.

Every value has a default, so a pod without the embedding gateway still serves
exact cache hits and SearXNG autocomplete.
"""

from __future__ import annotations

import dataclasses
import math
import os
import re
import typing as t

from . import tool_examples

EMBED_MODEL = "bge-m3-q8_0"
EMBED_DIMENSIONS = 1024

# The typeahead's own, smaller space (migration 0003). The candidate is
# multilingual-e5-small: 384 dimensions, unit-length vectors. Off until
# XOXD_SUGGEST_EMBED_URL is set.
SUGGEST_EMBED_MODEL = "multilingual-e5-small"
SUGGEST_EMBED_DIMENSIONS = 384
# E5 models embed text with a task prefix. Query to query matching uses
# "query: " on both sides.
SUGGEST_EMBED_PREFIX = "query: "

# The Great Falls Tool Bus site search (xoxd_search/gftb.py). A crawl reads at
# most GFTB_MAX_PAGES pages of the sitemap (XOXD_GFTB_MAX_PAGES). The setting
# may not pass GFTB_MAX_PAGES_CEILING: each page is one request to the club's
# host, every worker of every pod crawls on its own, and one crawl has
# gftb.CRAWL_DEADLINE seconds in all.
GFTB_MAX_PAGES = 200
GFTB_MAX_PAGES_CEILING = 1000
# The one origin whose pages may read the site search widget's JSON
# (xoxd_search/widget.py, XOXD_GFTB_WIDGET_ORIGIN): the club's public site.
GFTB_WIDGET_ORIGIN = "https://greatfallstoolbus.org"
# The members site. It holds private pages, so it is never an allowed origin and
# the page crawler never reads it. toolbus.py reads its two public feeds,
# /tools/cards.json and /notices.json, and no other path.
GFTB_REFUSED_HOSTS = frozenset({"members.greatfallstoolbus.org"})


def _float(env: t.Mapping[str, str], key: str, default: float) -> float:
    """A float setting. NaN and infinity are refused: every comparison with
    NaN is false, so a range check would let it through, and an infinite
    timeout never ends."""
    raw = env.get(key, "").strip()
    if not raw:
        return default
    value = float(raw)
    if not math.isfinite(value):
        raise ValueError(f"{key} must be a finite number, got {raw!r}")
    return value


def _int(env: t.Mapping[str, str], key: str, default: int) -> int:
    raw = env.get(key, "").strip()
    return int(raw) if raw else default


def _bool(env: t.Mapping[str, str], key: str, default: bool) -> bool:
    raw = env.get(key, "").strip().lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"{key} must be a boolean, got {raw!r}")


def gftb_max_pages(env: t.Mapping[str, str] | None = None) -> int:
    """``XOXD_GFTB_MAX_PAGES``: pages one crawl reads, 1 to
    ``GFTB_MAX_PAGES_CEILING``. Unset: ``GFTB_MAX_PAGES``."""
    env = os.environ if env is None else env
    raw = env.get("XOXD_GFTB_MAX_PAGES", "").strip()
    if not raw:
        return GFTB_MAX_PAGES
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"XOXD_GFTB_MAX_PAGES must be a whole number, got {raw!r}") from exc
    if not 1 <= value <= GFTB_MAX_PAGES_CEILING:
        raise ValueError(f"XOXD_GFTB_MAX_PAGES must be 1 to {GFTB_MAX_PAGES_CEILING}, got {value}")
    return value


_ORIGIN_HOST = re.compile(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+")


def parse_widget_origin(raw: str) -> str:
    """``XOXD_GFTB_WIDGET_ORIGIN``: one ``https://host`` origin, lower case,
    with no path, port, userinfo, wildcard or list. Empty: no origin may read
    the widget's JSON. The members host is refused."""
    raw = raw.strip()
    if not raw:
        return ""
    scheme, sep, host = raw.partition("://")
    if sep != "://" or scheme != "https" or not _ORIGIN_HOST.fullmatch(host):
        raise ValueError(f"XOXD_GFTB_WIDGET_ORIGIN must be one https origin such as {GFTB_WIDGET_ORIGIN}, got {raw!r}")
    if host in GFTB_REFUSED_HOSTS:
        raise ValueError("XOXD_GFTB_WIDGET_ORIGIN must not name the private members host")
    return raw


def parse_embed_spaces(raw: str) -> tuple[tuple[str, str], ...]:
    """``XOXD_EMBED_SPACES``: comma separated ``served=space`` pairs.

    Each pair says that the gateway id ``served`` returns vectors of the space
    tagged ``space``. The pairs are sorted, so two spellings of one mapping
    compare equal. Empty: no pairs, and every id is a space of its own."""
    pairs: dict[str, str] = {}
    for item in raw.split(","):
        item = item.strip()
        if not item:
            continue
        served, sep, space = (part.strip() for part in item.partition("="))
        if not sep or not served or not space:
            raise ValueError(f"XOXD_EMBED_SPACES entries are served=space, got {item!r}")
        if any(c.isspace() for c in served + space):
            raise ValueError(f"XOXD_EMBED_SPACES entries hold no spaces, got {item!r}")
        if served in pairs:
            raise ValueError(f"XOXD_EMBED_SPACES names {served!r} twice")
        pairs[served] = space
    return tuple(sorted(pairs.items()))


def _pool_default(env: t.Mapping[str, str]) -> int:
    """One connection per request thread: GRANIAN_BLOCKING_THREADS when it is
    a positive number, else 5. A search then never waits for a connection
    another request thread holds."""
    try:
        threads = int(env.get("GRANIAN_BLOCKING_THREADS", "").strip())
    except ValueError:
        return Config.pg_pool_max
    return threads if threads > 0 else Config.pg_pool_max


@dataclasses.dataclass(frozen=True)
class Config:
    """Settings of the cache, the embedding client and the suggest endpoint."""

    pg_url: str = ""
    # Connections one process may hold (XOXD_PG_POOL_MAX). Each Granian worker
    # is one process with GRANIAN_BLOCKING_THREADS request threads, 16 in the
    # image, and every search takes a connection for its exact lookup. A pool
    # smaller than the threads makes busy searches wait pg_pool_timeout and
    # then fail open. The database sees replicas times workers times pg_pool_max
    # connections at most, which must stay under its max_connections. See
    # "PG pool sizing" in AGENTS.md. Unset, from_env takes
    # GRANIAN_BLOCKING_THREADS when it is set, else 5.
    pg_pool_max: int = 5
    # Seconds a caller waits for a free pool connection. Past it the cache
    # fails open: the search runs its engines, the suggest source is empty.
    pg_pool_timeout: float = 0.5

    # Embedding gateway (fuzzy models-switch, POST /v1/embeddings).
    embed_url: str = ""
    # The id the gateway serves, sent as "model" in each embed call.
    embed_model: str = EMBED_MODEL
    # Gateway ids that return vectors of one space, as (served id, space tag)
    # pairs (XOXD_EMBED_SPACES). A stored vector carries the space tag in the
    # embed_model column and in its Valkey key, never the served id. An id
    # with no pair is a space of its own, so a new id reads no vector stored
    # under another id until a pair says the two are one space. TIN-9155.
    embed_spaces: tuple[tuple[str, str], ...] = ()
    embed_dimensions: int = EMBED_DIMENSIONS
    embed_token_file: str = ""
    embed_ca_file: str = ""
    # The name the switch's certificate carries; the URL dials the Service.
    embed_tls_server_name: str = "models.xoxd.ai"
    # One deadline for the whole embed call: DNS, connect, TLS, send and read.
    # A watchdog shuts the socket down at the deadline (embed._Watchdog).
    embed_timeout: float = 0.8
    # Seconds a search waits for its vector before it runs its engines. 0: the
    # search waits the whole embed_timeout. Past the budget the search runs
    # uncached, the call goes on in the background under embed_timeout, and
    # the stored row gets the vector when it arrives.
    embed_request_budget: float = 0.0
    # Background embeds and stores waiting or running. Past it a search skips
    # its embed, or its store, rather than queue behind a slow backend.
    background_backlog: int = 32
    # Embed calls one process holds in flight. The searxng-cache caller row
    # allows 1 (Jess, December 10 2026, TIN-9053: "Keep caps, fix the
    # client"). A call past it is skipped at once.
    embed_max_inflight: int = 1
    # The longest Retry-After the client honours on a 429 or 503, in seconds.
    embed_retry_after_max: float = 30.0
    # Seconds Valkey keeps a query vector, keyed by a hash of the model and
    # the query text, so a repeat on either pod needs no embed call. 0: off.
    embed_vector_ttl: int = 900

    # Seconds between the cache counter lines in the log, at least 60
    # (counters.MIN_INTERVAL). A window with no event logs no line. 0: no line.
    counter_interval: float = 60.0

    # Store the results after the response, off the request thread.
    cache_store_async: bool = False

    # Seconds from the start of a search, the cache lookup included, after
    # which it answers with the engines that have answered. 0: off, each search
    # waits for its slowest engine's timeout as SearXNG does.
    search_deadline: float = 0.0

    # The last share of a general row's life in which an exact hit also starts
    # a background search that stores the row anew. 0: no refresh-ahead.
    refresh_ahead_share: float = 0.25

    # Cosine distance (1 - cosine similarity) under which a cached query
    # answers a new one. bge-m3 vectors are unit length.
    semantic_threshold: float = 0.08

    # Suggest endpoint.
    suggest_enabled: bool = True
    suggest_min_chars: int = 2
    suggest_limit: int = 8
    suggest_min_hits: int = 2
    suggest_cache_ttl: int = 300
    suggest_neighbours: bool = True
    suggest_neighbour_min_chars: int = 4
    suggest_neighbour_threshold: float = 0.25
    suggest_upstream_timeout: float = 0.6
    # Requests per client and minute that /suggest answers; the rest get 429.
    suggest_rate_per_minute: int = 60
    # How long Valkey keeps the distinct askers of a query.
    suggest_client_ttl: int = 30 * 86400

    # Typeahead embedder: a second gateway route for the neighbour source only.
    # Unset, the neighbours use the bge-m3 space above. It shares the caller
    # key, the CA file and the TLS name of the main embedder.
    suggest_embed_url: str = ""
    suggest_embed_model: str = SUGGEST_EMBED_MODEL
    suggest_embed_dimensions: int = SUGGEST_EMBED_DIMENSIONS
    suggest_embed_prefix: str = SUGGEST_EMBED_PREFIX
    suggest_embed_timeout: float = 0.3
    # Cosine distance under which a cached query is a neighbour in the small
    # space. E5 similarities sit in a narrow high band, so this is tighter than
    # suggest_neighbour_threshold. Not measured on live queries yet.
    suggest_embed_threshold: float = 0.1

    # Valkey client (searx/valkeydb.py). Valkey is optional: the asker counts,
    # the query vectors and the typeahead all fail open without it. A node
    # that dies leaves its Service endpoint for some 40 to 50 seconds, and a
    # connect to it gets no answer. These bound each connect and each command
    # so a dead Valkey costs a request about a second, not the client's own
    # default of 5. After a failed reconnect the process does not dial Valkey
    # again for valkey_retry_pause seconds, so only one request in that
    # window pays the timeout.
    valkey_connect_timeout: float = 1.0
    valkey_timeout: float = 1.0
    valkey_retry_pause: float = 5.0

    # Two-phase HTML search with SSE progress. Off: slow engines would answer
    # into a closed result container and be lost (see searx/stream.py).
    two_phase_html: bool = False

    # Everything local on a result page and in the typeahead (XOXD_LOCAL): the
    # block, the strip, "LA" as Lewiston-Auburn and the local suggestions.
    local_enabled: bool = True
    # The longest the local lookups may hold a result page, in seconds. Past
    # it the page shows no local part.
    local_timeout: float = 0.2
    # Tools by meaning (XOXD_LOCAL_TOOL_NEAR), for a search no word rule
    # answers. The mean cosine similarity of the two nearest example searches of
    # one kind of tool must be at the floor or above and lead every other kind,
    # the counter-examples among them, by the gap. Both are settled only with
    # the file of vectors, so there is no default: turning it on without them
    # is refused. Only searches and examples in
    # local_tool_langs open the block: nobody has reviewed the other languages.
    # See tool_examples.py.
    local_tool_near: bool = False
    local_tool_floor: float = 0.0
    local_tool_gap: float = 0.0
    local_tool_langs: tuple[str, ...] = ("en",)
    local_tool_kinds: str = "gentle"

    # The site search: pages one crawl reads, and the origin whose pages may
    # read the widget's JSON ("" for none). See "Site search widget".
    gftb_max_pages: int = GFTB_MAX_PAGES
    gftb_widget_origin: str = GFTB_WIDGET_ORIGIN

    @property
    def embed_space(self) -> str:
        """The tag stored with each vector of ``embed_model`` and matched by
        every lookup: its pair in ``embed_spaces``, else the id itself."""
        return dict(self.embed_spaces).get(self.embed_model, self.embed_model)

    @property
    def embedding_enabled(self) -> bool:
        return bool(self.embed_url)

    @property
    def suggest_embedding_enabled(self) -> bool:
        return bool(self.suggest_embed_url)

    def suggest_embed_config(self) -> "Config":
        """This config as the typeahead embedder's client reads it."""
        return dataclasses.replace(
            self,
            embed_url=self.suggest_embed_url,
            embed_model=self.suggest_embed_model,
            # The small space has its own column and no pairs.
            embed_spaces=(),
            embed_dimensions=self.suggest_embed_dimensions,
            embed_timeout=self.suggest_embed_timeout,
        )

    # The least an engine gets under the deadline, so a search that spent the
    # deadline in its cache lookup still asks its engines briefly.
    MIN_ENGINE_TIMEOUT = 0.2

    def pool_short_of(self, blocking_threads: int) -> int:
        """How many of ``blocking_threads`` request threads can find no free
        connection when all of them search at once. 0: the pool covers them."""
        return max(0, blocking_threads - self.pg_pool_max)

    def engine_timeout(self, actual_timeout: float, elapsed: float) -> float:
        """The engines' timeout under ``search_deadline``. ``elapsed`` is the
        time the search spent before it sent its engines."""
        if self.search_deadline <= 0:
            return actual_timeout
        return min(actual_timeout, max(self.search_deadline - elapsed, self.MIN_ENGINE_TIMEOUT))

    @classmethod
    def from_env(cls, env: t.Mapping[str, str] | None = None) -> "Config":
        env = os.environ if env is None else env
        cfg = cls(
            pg_url=env.get("SEARXNG_PG_CACHE_URL", "").strip(),
            pg_pool_max=_int(env, "XOXD_PG_POOL_MAX", _pool_default(env)),
            pg_pool_timeout=_float(env, "XOXD_PG_POOL_TIMEOUT", cls.pg_pool_timeout),
            embed_url=env.get("XOXD_EMBED_URL", "").strip(),
            embed_model=env.get("XOXD_EMBED_MODEL", "").strip() or EMBED_MODEL,
            embed_spaces=parse_embed_spaces(env.get("XOXD_EMBED_SPACES", "")),
            embed_dimensions=_int(env, "XOXD_EMBED_DIMENSIONS", EMBED_DIMENSIONS),
            embed_token_file=env.get("XOXD_EMBED_TOKEN_FILE", "").strip(),
            embed_ca_file=env.get("XOXD_EMBED_CA_FILE", "").strip(),
            embed_tls_server_name=env.get("XOXD_EMBED_TLS_SERVER_NAME", "").strip() or cls.embed_tls_server_name,
            embed_timeout=_float(env, "XOXD_EMBED_TIMEOUT", cls.embed_timeout),
            embed_request_budget=_float(env, "XOXD_EMBED_REQUEST_BUDGET", cls.embed_request_budget),
            background_backlog=_int(env, "XOXD_BACKGROUND_BACKLOG", cls.background_backlog),
            embed_max_inflight=_int(env, "XOXD_EMBED_MAX_INFLIGHT", cls.embed_max_inflight),
            embed_retry_after_max=_float(env, "XOXD_EMBED_RETRY_AFTER_MAX", cls.embed_retry_after_max),
            embed_vector_ttl=_int(env, "XOXD_EMBED_VECTOR_TTL", cls.embed_vector_ttl),
            counter_interval=_float(env, "XOXD_COUNTER_INTERVAL", cls.counter_interval),
            cache_store_async=_bool(env, "XOXD_CACHE_STORE_ASYNC", cls.cache_store_async),
            search_deadline=_float(env, "XOXD_SEARCH_DEADLINE", cls.search_deadline),
            refresh_ahead_share=_float(env, "XOXD_REFRESH_AHEAD_SHARE", cls.refresh_ahead_share),
            semantic_threshold=_float(env, "SEARXNG_PG_SEMANTIC_THRESHOLD", cls.semantic_threshold),
            suggest_enabled=_bool(env, "XOXD_SUGGEST_ENABLED", cls.suggest_enabled),
            suggest_min_chars=_int(env, "XOXD_SUGGEST_MIN_CHARS", cls.suggest_min_chars),
            suggest_limit=_int(env, "XOXD_SUGGEST_LIMIT", cls.suggest_limit),
            suggest_min_hits=_int(env, "XOXD_SUGGEST_MIN_HITS", cls.suggest_min_hits),
            suggest_cache_ttl=_int(env, "XOXD_SUGGEST_CACHE_TTL", cls.suggest_cache_ttl),
            suggest_neighbours=_bool(env, "XOXD_SUGGEST_NEIGHBOURS", cls.suggest_neighbours),
            suggest_neighbour_min_chars=_int(
                env, "XOXD_SUGGEST_NEIGHBOUR_MIN_CHARS", cls.suggest_neighbour_min_chars
            ),
            suggest_neighbour_threshold=_float(
                env, "XOXD_SUGGEST_NEIGHBOUR_THRESHOLD", cls.suggest_neighbour_threshold
            ),
            suggest_upstream_timeout=_float(env, "XOXD_SUGGEST_UPSTREAM_TIMEOUT", cls.suggest_upstream_timeout),
            suggest_rate_per_minute=_int(env, "XOXD_SUGGEST_RATE_PER_MINUTE", cls.suggest_rate_per_minute),
            suggest_client_ttl=_int(env, "XOXD_SUGGEST_CLIENT_TTL", cls.suggest_client_ttl),
            suggest_embed_url=env.get("XOXD_SUGGEST_EMBED_URL", "").strip(),
            suggest_embed_model=env.get("XOXD_SUGGEST_EMBED_MODEL", "").strip() or SUGGEST_EMBED_MODEL,
            suggest_embed_dimensions=_int(env, "XOXD_SUGGEST_EMBED_DIMENSIONS", SUGGEST_EMBED_DIMENSIONS),
            # Not stripped: the prefix ends in a space. Set it empty for a
            # gateway row that adds the prefix itself.
            suggest_embed_prefix=env.get("XOXD_SUGGEST_EMBED_PREFIX", SUGGEST_EMBED_PREFIX),
            suggest_embed_timeout=_float(env, "XOXD_SUGGEST_EMBED_TIMEOUT", cls.suggest_embed_timeout),
            suggest_embed_threshold=_float(env, "XOXD_SUGGEST_EMBED_THRESHOLD", cls.suggest_embed_threshold),
            two_phase_html=_bool(env, "XOXD_TWO_PHASE_HTML", cls.two_phase_html),
            valkey_connect_timeout=_float(env, "XOXD_VALKEY_CONNECT_TIMEOUT", cls.valkey_connect_timeout),
            valkey_timeout=_float(env, "XOXD_VALKEY_TIMEOUT", cls.valkey_timeout),
            valkey_retry_pause=_float(env, "XOXD_VALKEY_RETRY_PAUSE", cls.valkey_retry_pause),
            local_enabled=_bool(env, "XOXD_LOCAL", cls.local_enabled),
            local_timeout=_float(env, "XOXD_LOCAL_TIMEOUT", cls.local_timeout),
            local_tool_near=_bool(env, "XOXD_LOCAL_TOOL_NEAR", cls.local_tool_near),
            local_tool_floor=_float(env, "XOXD_LOCAL_TOOL_FLOOR", cls.local_tool_floor),
            local_tool_gap=_float(env, "XOXD_LOCAL_TOOL_GAP", cls.local_tool_gap),
            local_tool_langs=tool_examples.parse_langs(env.get("XOXD_LOCAL_TOOL_LANGS", "en")),
            local_tool_kinds=tool_examples.parse_kinds(env.get("XOXD_LOCAL_TOOL_KINDS", cls.local_tool_kinds)),
            gftb_max_pages=gftb_max_pages(env),
            gftb_widget_origin=parse_widget_origin(env.get("XOXD_GFTB_WIDGET_ORIGIN", cls.gftb_widget_origin)),
        )
        cfg.validate()
        return cfg

    def validate(self) -> None:
        if not 0.0 < self.local_timeout <= 1.0:
            raise ValueError("XOXD_LOCAL_TIMEOUT must be above 0 and at most 1 second")
        if self.local_tool_near and not (0.0 < self.local_tool_floor < 1.0 and 0.0 < self.local_tool_gap < 1.0):
            raise ValueError("XOXD_LOCAL_TOOL_NEAR needs XOXD_LOCAL_TOOL_FLOOR and XOXD_LOCAL_TOOL_GAP between 0 and 1")
        if not 1 <= self.gftb_max_pages <= GFTB_MAX_PAGES_CEILING:
            raise ValueError(f"XOXD_GFTB_MAX_PAGES must be 1 to {GFTB_MAX_PAGES_CEILING}")
        if parse_widget_origin(self.gftb_widget_origin) != self.gftb_widget_origin:
            raise ValueError("XOXD_GFTB_WIDGET_ORIGIN must be one https origin")
        if self.embed_dimensions != EMBED_DIMENSIONS:
            raise ValueError(
                f"the cache column is halfvec({EMBED_DIMENSIONS}); XOXD_EMBED_DIMENSIONS={self.embed_dimensions}"
            )
        if self.suggest_embed_dimensions != SUGGEST_EMBED_DIMENSIONS:
            raise ValueError(
                f"the typeahead column is halfvec({SUGGEST_EMBED_DIMENSIONS}); "
                f"XOXD_SUGGEST_EMBED_DIMENSIONS={self.suggest_embed_dimensions}"
            )
        if self.suggest_embed_url and not self.suggest_embed_url.startswith(("https://", "http://")):
            raise ValueError("XOXD_SUGGEST_EMBED_URL must be an http or https URL")
        spaces = dict(self.embed_spaces)
        for served, space in self.embed_spaces:
            # One hop only: a space tag that is itself a served id must be its
            # own space, so no id reaches a space through a chain of pairs.
            if spaces.get(space, space) != space:
                raise ValueError(
                    f"XOXD_EMBED_SPACES maps {served!r} to {space!r}, which maps on to {spaces[space]!r}"
                )
        if self.suggest_embed_url and self.suggest_embed_model in (self.embed_model, self.embed_space):
            raise ValueError("XOXD_SUGGEST_EMBED_MODEL must differ from XOXD_EMBED_MODEL: the two spaces never mix")
        if not 0.0 < self.suggest_embed_threshold < 1.0:
            raise ValueError("XOXD_SUGGEST_EMBED_THRESHOLD must be a cosine distance between 0 and 1")
        if self.suggest_embed_timeout <= 0:
            raise ValueError("XOXD_SUGGEST_EMBED_TIMEOUT must be positive")
        # 0 or less would mean no timeout in the Valkey client.
        if self.valkey_connect_timeout <= 0:
            raise ValueError("XOXD_VALKEY_CONNECT_TIMEOUT must be positive")
        if self.valkey_timeout <= 0:
            raise ValueError("XOXD_VALKEY_TIMEOUT must be positive")
        if self.valkey_retry_pause < 0:
            raise ValueError("XOXD_VALKEY_RETRY_PAUSE must not be negative")
        if not 0.0 < self.semantic_threshold < 1.0:
            raise ValueError("SEARXNG_PG_SEMANTIC_THRESHOLD must be a cosine distance between 0 and 1")
        if not 0.0 < self.suggest_neighbour_threshold < 1.0:
            raise ValueError("XOXD_SUGGEST_NEIGHBOUR_THRESHOLD must be a cosine distance between 0 and 1")
        if self.pg_pool_max < 1:
            raise ValueError("XOXD_PG_POOL_MAX must be positive")
        if self.pg_pool_timeout <= 0 or self.embed_timeout <= 0 or self.suggest_upstream_timeout <= 0:
            raise ValueError("XOXD_PG_POOL_TIMEOUT, XOXD_EMBED_TIMEOUT and XOXD_SUGGEST_UPSTREAM_TIMEOUT must be positive")
        if self.embed_request_budget < 0 or self.search_deadline < 0:
            raise ValueError("XOXD_EMBED_REQUEST_BUDGET and XOXD_SEARCH_DEADLINE must not be negative")
        if not 0 <= self.refresh_ahead_share < 1:
            raise ValueError("XOXD_REFRESH_AHEAD_SHARE must be at least 0 and under 1")
        if self.embed_max_inflight < 1:
            raise ValueError("XOXD_EMBED_MAX_INFLIGHT must be positive")
        if self.embed_retry_after_max <= 0:
            raise ValueError("XOXD_EMBED_RETRY_AFTER_MAX must be positive")
        if self.embed_vector_ttl < 0 or self.counter_interval < 0:
            raise ValueError("XOXD_EMBED_VECTOR_TTL and XOXD_COUNTER_INTERVAL must not be negative")
        if self.background_backlog < 1:
            raise ValueError("XOXD_BACKGROUND_BACKLOG must be positive")
        if self.embed_url and not self.embed_url.startswith(("https://", "http://")):
            raise ValueError("XOXD_EMBED_URL must be an http or https URL")
        if self.suggest_limit < 1 or self.suggest_min_chars < 1 or self.suggest_min_hits < 1 or self.suggest_rate_per_minute < 1:
            raise ValueError("suggest limits must be positive")
