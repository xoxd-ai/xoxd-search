# SPDX-License-Identifier: AGPL-3.0-or-later
"""Typeahead from cached queries, their vector neighbours and SearXNG autocomplete.

``GET /suggest?q=`` answers from three sources, in this order:

1. cached queries that start with the typed text, most hit first;
2. SearXNG's own autocomplete backend (only when the caller asks for it, as
   ``/autocompleter`` does; ``/suggest`` stays local and fast);
3. cached queries whose vector is near the typed text.

The neighbours come from one of two spaces. With ``XOXD_SUGGEST_EMBED_URL``
set they come from the typeahead's own small space (``suggest_embedding``,
384 dimensions, migration 0003). Unset, they come from the result cache's
bge-m3 space, as before. The two are never mixed in one answer.

A cached query is offered only after ``suggest_min_hits`` different clients
searched that exact text (``xoxd_search.clients``). One client repeating a
search, by reload, back or paging, still counts once, so a query only one person
typed is never shown to the next person. Without Valkey the count is 0 and
neither cached source answers; no embedding call is made. The merged list
is kept in Valkey for ``suggest_cache_ttl`` seconds under a hash of the text,
so the key never holds the query itself.
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import logging
import typing as t

from .clients import ClientCounter
from .config import Config
from .embed import EmbedClient, normalize_query, vector_literal

log = logging.getLogger("xoxd_search.suggest")

PREFIX_SQL = """SELECT min(query) AS query, sum(hit_count) AS hits
FROM searxng_cache
WHERE lower(query) LIKE %(prefix)s ESCAPE '\\'
  AND (%(language)s::text = 'all' OR language IN (%(language)s, 'all'))
  AND safesearch >= %(safesearch)s
GROUP BY lower(query)
ORDER BY sum(hit_count) DESC, lower(query)
LIMIT %(limit)s"""

NEIGHBOUR_SQL = """SELECT query, distance FROM (
    SELECT query, hit_count, query_embedding <=> %(vec)s::halfvec AS distance
    FROM searxng_cache
    WHERE query_embedding IS NOT NULL
      AND embed_model = %(model)s
      AND safesearch >= %(safesearch)s
    ORDER BY query_embedding <=> %(vec)s::halfvec
    LIMIT 32
) AS near
WHERE distance < %(threshold)s
ORDER BY distance"""

# The same query over the typeahead's own column and model (migration 0003).
SUGGEST_NEIGHBOUR_SQL = """SELECT query, distance FROM (
    SELECT query, hit_count, suggest_embedding <=> %(vec)s::halfvec AS distance
    FROM searxng_cache
    WHERE suggest_embedding IS NOT NULL
      AND suggest_embed_model = %(model)s
      AND safesearch >= %(safesearch)s
    ORDER BY suggest_embedding <=> %(vec)s::halfvec
    LIMIT 32
) AS near
WHERE distance < %(threshold)s
ORDER BY distance"""

# Candidates fetched per source before the distinct-client filter.
CANDIDATE_FACTOR = 4

UpstreamFn = t.Callable[[str, str], list[str]]

_POOL = concurrent.futures.ThreadPoolExecutor(max_workers=8, thread_name_prefix="xoxd-suggest")


def like_prefix(text: str) -> str:
    """A LIKE pattern for ``text%`` with %, _ and backslash escaped."""
    escaped = text.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return escaped + "%"


def valkey_key(text: str, language: str, safesearch: int, upstream: bool) -> str:
    digest = hashlib.sha256(text.lower().encode()).hexdigest()[:32]
    return f"xoxd:suggest:v1:{'u' if upstream else 'l'}:{language}:{safesearch}:{digest}"


def merge(typed: str, *sources: t.Iterable[str], limit: int) -> list[str]:
    """First-seen order, case-insensitive dedupe, never the typed text itself."""
    seen = {typed.strip().lower()}
    out: list[str] = []
    for source in sources:
        for item in source:
            item = normalize_query(item)
            low = item.lower()
            if not item or low in seen:
                continue
            seen.add(low)
            out.append(item)
            if len(out) >= limit:
                return out
    return out


class Suggester:
    def __init__(
        self,
        cfg: Config,
        pool: t.Any = None,
        valkey: t.Any = None,
        embedder: EmbedClient | None = None,
        clients: ClientCounter | None = None,
        suggest_embedder: EmbedClient | None = None,
    ):
        self.cfg = cfg
        self.pool = pool
        self.valkey = valkey
        self.embedder = embedder
        # The typeahead's own small space. None: neighbours use ``embedder``.
        self.suggest_embedder = suggest_embedder
        if clients is None and valkey is not None:
            clients = ClientCounter(valkey, cfg.suggest_client_ttl)
        self.clients = clients

    def _asked_enough(self, queries: t.Iterable[str]) -> list[str]:
        """Keep the queries ``suggest_min_hits`` distinct clients searched."""
        if self.clients is None:
            return []
        queries = list(queries)
        counts = self.clients.counts(queries)
        return [q for q, n in zip(queries, counts) if n >= self.cfg.suggest_min_hits]

    # --- sources -------------------------------------------------------------

    def _prefix(self, text: str, language: str, safesearch: int) -> list[str]:
        if self.pool is None or self.clients is None:
            return []
        with self.pool.connection() as conn:
            rows = conn.execute(
                PREFIX_SQL,
                {
                    "prefix": like_prefix(text),
                    "language": language,
                    "safesearch": safesearch,
                    "limit": self.cfg.suggest_limit * CANDIDATE_FACTOR,
                },
            ).fetchall()
        return self._asked_enough(r[0] for r in rows)[: self.cfg.suggest_limit]

    def _neighbours(self, text: str, safesearch: int) -> list[str]:
        if (
            self.pool is None
            or self.clients is None
            or not self.cfg.suggest_neighbours
            or len(text) < self.cfg.suggest_neighbour_min_chars
        ):
            return []
        if self.suggest_embedder is not None:
            embedder, sql = self.suggest_embedder, SUGGEST_NEIGHBOUR_SQL
            model, threshold = self.cfg.suggest_embed_model, self.cfg.suggest_embed_threshold
        elif self.embedder is not None:
            embedder, sql = self.embedder, NEIGHBOUR_SQL
            model, threshold = self.cfg.embed_model, self.cfg.suggest_neighbour_threshold
        else:
            return []
        vec = embedder.embed(text)
        if vec is None:
            return []
        with self.pool.connection() as conn:
            rows = conn.execute(
                sql,
                {
                    "vec": vector_literal(vec),
                    "model": model,
                    "safesearch": safesearch,
                    "threshold": threshold,
                },
            ).fetchall()
        return self._asked_enough(r[0] for r in rows)

    # --- valkey --------------------------------------------------------------

    def _cached(self, key: str) -> list[str] | None:
        if self.valkey is None:
            return None
        try:
            raw = self.valkey.get(key)
        except Exception as exc:  # pylint: disable=broad-except
            log.debug("valkey get failed: %s", exc.__class__.__name__)
            return None
        if raw is None:
            return None
        try:
            value = json.loads(raw)
        except ValueError:
            return None
        return value if isinstance(value, list) else None

    def _remember(self, key: str, items: list[str]) -> None:
        if self.valkey is None:
            return
        try:
            self.valkey.setex(key, self.cfg.suggest_cache_ttl, json.dumps(items, ensure_ascii=False))
        except Exception as exc:  # pylint: disable=broad-except
            log.debug("valkey setex failed: %s", exc.__class__.__name__)

    # --- entry point -----------------------------------------------------------

    def suggest(
        self,
        text: str,
        language: str = "all",
        safesearch: int = 0,
        upstream: UpstreamFn | None = None,
    ) -> list[str]:
        text = normalize_query(text)
        if not self.cfg.suggest_enabled or len(text) < self.cfg.suggest_min_chars:
            return []
        key = valkey_key(text, language, safesearch, upstream is not None)
        hit = self._cached(key)
        if hit is not None:
            return hit[: self.cfg.suggest_limit]

        futures = {
            "prefix": _POOL.submit(self._prefix, text, language, safesearch),
            "neighbours": _POOL.submit(self._neighbours, text, safesearch),
        }
        if upstream is not None:
            futures["upstream"] = _POOL.submit(upstream, text, language)

        # One deadline for every source together, not one wait per source in
        # turn. A source still running at the deadline answers nothing; its
        # thread finishes in the pool and its result is dropped.
        embed_timeout = (
            self.cfg.suggest_embed_timeout if self.suggest_embedder is not None else self.cfg.embed_timeout
        )
        deadline = max(self.cfg.suggest_upstream_timeout, embed_timeout) + 0.2
        concurrent.futures.wait(futures.values(), timeout=deadline)
        got: dict[str, list[str]] = {}
        late = False
        for name, fut in futures.items():
            if not fut.done():
                log.debug("suggest source %s missed the deadline", name)
                got[name] = []
                late = True
                continue
            try:
                got[name] = list(fut.result() or [])
            except Exception as exc:  # pylint: disable=broad-except
                log.debug("suggest source %s failed: %s", name, exc.__class__.__name__)
                got[name] = []

        items = merge(
            text,
            got["prefix"],
            got.get("upstream", []),
            got["neighbours"],
            limit=self.cfg.suggest_limit,
        )
        # A list missing a late source is not kept, so the next keystroke asks again.
        if not late:
            self._remember(key, items)
        return items


def opensearch_reply(text: str, items: list[str]) -> str:
    """The OpenSearch suggestions shape the SearXNG client reads (``o[1]``)."""
    return json.dumps([text, items], ensure_ascii=False)
