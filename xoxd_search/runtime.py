# SPDX-License-Identifier: AGPL-3.0-or-later
"""Process-wide objects: the PostgreSQL pool, the embedding client, the cache
and the suggester. Built once on first use; every builder returns ``None`` or a
local-only object when its backend is not configured."""

from __future__ import annotations

import functools
import logging
import os
import threading
import typing as t

from . import counters as ctr
from . import local_block, tool_dangers, tool_examples
from .cache import ResultCache
from .clients import ClientCounter, RateLimiter
from .config import Config
from .embed import EmbedClient
from .suggest import Suggester

log = logging.getLogger("xoxd_search.runtime")
# The one line each process logs when it reads its config. Set to INFO, because
# SearXNG sets the root logger to WARNING when ``debug`` is off.
startup_log = logging.getLogger("xoxd_search.startup")
startup_log.setLevel(logging.INFO)


def startup_line(cfg: Config) -> str:
    """The embed model, its vector space and the settings that decide whether
    a semantic hit can happen. Names and numbers only."""
    if not cfg.embedding_enabled:
        return "embed off: XOXD_EMBED_URL not set; semantic lookups are off, exact hits still answer"
    every = f"{max(cfg.counter_interval, ctr.MIN_INTERVAL):g}s" if cfg.counter_interval > 0 else "off"
    return (
        f"embed model {cfg.embed_model} stores and reads vectors of space {cfg.embed_space}: "
        f"embed_request_budget={cfg.embed_request_budget:.3f}s embed_timeout={cfg.embed_timeout:.3f}s "
        f"embed_max_inflight={cfg.embed_max_inflight} semantic_threshold={cfg.semantic_threshold:g} "
        f"embed_vector_ttl={cfg.embed_vector_ttl}s counter_interval={every}"
    )


# Re-entrant so that a builder which reaches another builder under the lock
# cannot deadlock the process. Builders still read config() before they take
# it; the RLock is the second line, not the first. TIN-8889.
_LOCK = threading.RLock()
_STATE: dict[str, t.Any] = {}


def config() -> Config:
    with _LOCK:
        if "config" not in _STATE:
            cfg = Config.from_env()
            if cfg.local_tool_near:
                # Raises while the image has no vectors for them.
                tool_examples.load(cfg.embed_space)
                tool_dangers.load(cfg.embed_space)
            startup_log.info("%s", startup_line(cfg))
            _STATE["config"] = cfg
        return _STATE["config"]


def _configure_connection(conn: t.Any) -> None:
    # pgvector 0.8: keep scanning the HNSW graph when the WHERE filters drop
    # candidates, so a filtered nearest-neighbour query still returns a row.
    try:
        conn.execute("SET hnsw.iterative_scan = relaxed_order")
    except Exception:  # pylint: disable=broad-except
        log.info("hnsw.iterative_scan not available; filtered scans use the default")


def blocking_threads(env: t.Mapping[str, str] | None = None) -> int | None:
    """Granian's request threads per worker, as the image or the Deployment
    sets them, or ``None`` when unset or not a number."""
    env = os.environ if env is None else env
    try:
        return int(env.get("GRANIAN_BLOCKING_THREADS", "").strip())
    except ValueError:
        return None


def pool_sizing_note(cfg: Config, threads: int | None) -> str | None:
    """A warning when the pool has fewer connections than the worker has
    request threads, or ``None``."""
    if threads is None:
        return None
    short = cfg.pool_short_of(threads)
    if not short:
        return None
    return (
        f"XOXD_PG_POOL_MAX={cfg.pg_pool_max} is under GRANIAN_BLOCKING_THREADS={threads}: "
        f"with every thread searching, {short} wait up to {cfg.pg_pool_timeout}s "
        "for a connection and then search uncached"
    )


def pool() -> t.Any:
    cfg = config()
    with _LOCK:
        if "pool" in _STATE:
            return _STATE["pool"]
        _STATE["pool"] = None
        if not cfg.pg_url:
            log.warning("SEARXNG_PG_CACHE_URL not set; result cache and cached suggestions are off")
            return None
        note = pool_sizing_note(cfg, blocking_threads())
        if note:
            log.warning(note)
        try:
            import psycopg_pool  # pylint: disable=import-outside-toplevel

            _STATE["pool"] = psycopg_pool.ConnectionPool(
                cfg.pg_url,
                min_size=1,
                max_size=cfg.pg_pool_max,
                # A short wait that fails open; psycopg_pool's default is 30 seconds.
                timeout=cfg.pg_pool_timeout,
                open=True,
                kwargs={"autocommit": True},
                configure=_configure_connection,
            )
        except Exception as exc:  # pylint: disable=broad-except
            log.error("PG cache pool init failed: %s", exc.__class__.__name__)
        return _STATE["pool"]


def embedder() -> EmbedClient | None:
    cfg = config()
    with _LOCK:
        if "embedder" not in _STATE:
            _STATE["embedder"] = EmbedClient(cfg) if cfg.embedding_enabled else None
        return _STATE["embedder"]


def suggest_embedder() -> EmbedClient | None:
    """The typeahead's small embedder, or ``None`` without XOXD_SUGGEST_EMBED_URL."""
    cfg = config()
    with _LOCK:
        if "suggest_embedder" not in _STATE:
            _STATE["suggest_embedder"] = (
                EmbedClient(cfg.suggest_embed_config(), prefix=cfg.suggest_embed_prefix)
                if cfg.suggest_embedding_enabled
                else None
            )
        return _STATE["suggest_embedder"]


def result_cache() -> ResultCache | None:
    cfg = config()
    p = pool()
    if p is None:
        return None
    e = embedder()
    se = suggest_embedder()
    with _LOCK:
        if _STATE.get("cache") is None:
            _STATE["cache"] = ResultCache(p, e, cfg, suggest_embedder=se)
        return _STATE["cache"]


def suggester(valkey: t.Any = None) -> Suggester:
    p = pool()
    e = embedder()
    se = suggest_embedder()
    cfg = config()
    found = local_block.lookup() if cfg.local_enabled else None
    # On a bounded pool of its own: a source that hangs never holds the
    # typeahead's workers, and typing never holds the places of a page.
    find = functools.partial(local_block.ask, found, pool=local_block.TYPING) if found is not None else None
    return Suggester(cfg, pool=p, valkey=valkey, embedder=e, suggest_embedder=se, local_lookup=find)


def client_counter(valkey: t.Any) -> ClientCounter | None:
    """The distinct-asker counter, or ``None`` without Valkey."""
    if valkey is None:
        return None
    return ClientCounter(valkey, config().suggest_client_ttl)


def suggest_allowed(valkey: t.Any, client: str | None) -> bool:
    """The /suggest rate limit. Without Valkey there is nothing to answer from."""
    counter = client_counter(valkey)
    if counter is None:
        return False
    return RateLimiter(valkey, config().suggest_rate_per_minute, counter).allow(client)


def reset() -> None:
    """Drop every object (tests)."""
    with _LOCK:
        _STATE.clear()
