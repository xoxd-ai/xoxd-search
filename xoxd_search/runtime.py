# SPDX-License-Identifier: AGPL-3.0-or-later
"""Process-wide objects: the PostgreSQL pool, the embedding client, the cache
and the suggester. Built once on first use; every builder returns ``None`` or a
local-only object when its backend is not configured."""

from __future__ import annotations

import logging
import threading
import typing as t

from .cache import ResultCache
from .clients import ClientCounter, RateLimiter
from .config import Config
from .embed import EmbedClient
from .suggest import Suggester

log = logging.getLogger("xoxd_search.runtime")

# Re-entrant so that a builder which reaches another builder under the lock
# cannot deadlock the process. Builders still read config() before they take
# it; the RLock is the second line, not the first. TIN-8889.
_LOCK = threading.RLock()
_STATE: dict[str, t.Any] = {}


def config() -> Config:
    with _LOCK:
        if "config" not in _STATE:
            _STATE["config"] = Config.from_env()
        return _STATE["config"]


def _configure_connection(conn: t.Any) -> None:
    # pgvector 0.8: keep scanning the HNSW graph when the WHERE filters drop
    # candidates, so a filtered nearest-neighbour query still returns a row.
    try:
        conn.execute("SET hnsw.iterative_scan = relaxed_order")
    except Exception:  # pylint: disable=broad-except
        log.info("hnsw.iterative_scan not available; filtered scans use the default")


def pool() -> t.Any:
    cfg = config()
    with _LOCK:
        if "pool" in _STATE:
            return _STATE["pool"]
        _STATE["pool"] = None
        if not cfg.pg_url:
            log.warning("SEARXNG_PG_CACHE_URL not set; result cache and cached suggestions are off")
            return None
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
    return Suggester(cfg, pool=p, valkey=valkey, embedder=e, suggest_embedder=se)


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
