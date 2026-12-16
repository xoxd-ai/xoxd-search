# SPDX-License-Identifier: AGPL-3.0-or-later
"""PostgreSQL result cache with a bge-m3 semantic key (xoxd-search overlay).

The logic lives in ``xoxd_search.cache``; this plugin adapts it to SearXNG's
hooks. Configuration is environment only:

    SEARXNG_PG_CACHE_URL           postgresql://user:pass@host:5432/db
    SEARXNG_PG_SEMANTIC_THRESHOLD  cosine distance, default 0.08
    XOXD_EMBED_URL                 https://models-switch.models.svc:8443/v1/embeddings
    XOXD_EMBED_MODEL               bge-m3-q8_0
    XOXD_EMBED_TOKEN_FILE          the searxng-cache caller key, mounted from a Secret
    XOXD_EMBED_CA_FILE             CA bundle of the switch's in-cluster TLS listener

Without SEARXNG_PG_CACHE_URL the plugin stays inactive. Without XOXD_EMBED_URL
it answers exact hits only.
"""

from __future__ import annotations

import typing as t

import searx.valkeydb
from searx.plugins import Plugin, PluginInfo

from xoxd_search import counters as ctr
from xoxd_search import migrate, runtime
from xoxd_search.cache import (
    Fresh,
    SearchParams,
    restore_extras,
    restore_results,
    serialize_extras,
    serialize_results,
)

if t.TYPE_CHECKING:
    from searx.extended_types import SXNG_Request
    from searx.plugins import PluginCfg
    from searx.search import SearchWithPlugins


# Plugins whose results depend on the visitor's own preferences. The cache key
# holds no preference, so a search with one of them on neither reads nor stores
# a row. oa_doi_rewrite is off by default, but a visitor can turn it on and pick
# any doi_resolver; a stored row would hand that resolver's links to everyone
# who asks the same or a close query (TIN-9053, xoxd-search#13 review).
PER_VISITOR_PLUGINS = frozenset({"oa_doi_rewrite"})


# A search that sends an onion engine neither reads nor stores a row either.
# ahmia_filter drops onion results on Ahmia's blacklist, but a visitor can turn
# it off, and the refresh-ahead search runs no plugin at all. A stored row could
# then hand a blacklisted onion address to a later visitor (TIN-9053).
ONION_CATEGORY = "onions"

# Names of the loaded engines in the onions category. Engines load before the
# first search and do not change after, so the set is built once, on the first
# search that finds engines loaded.
_onion_engines: frozenset[str] | None = None


def onion_engine_names() -> frozenset[str]:
    global _onion_engines  # pylint: disable=global-statement
    if _onion_engines is not None:
        return _onion_engines
    from searx.engines import engines  # pylint: disable=import-outside-toplevel

    names = frozenset(
        name for name, engine in engines.items() if ONION_CATEGORY in (getattr(engine, "categories", None) or ())
    )
    if engines:
        _onion_engines = names
    return names


def onion_search(search) -> bool:
    """True when the search sends at least one engine of the onions category.
    Without an onion engine loaded it reads no engine reference."""
    names = onion_engine_names()
    if not names:
        return False
    return any(getattr(ref, "name", None) in names for ref in getattr(search.search_query, "engineref_list", None) or ())


# Site engines answer from an index in the memory of each process
# (xoxd_search.gftb). A row saves no time and would serve a page for up to its
# TTL after the site changed it. A search that sends one neither reads nor
# stores a row (TIN-8889).
SITE_ENGINES = frozenset({"gftb"})


def site_search(search) -> bool:
    """True when the search sends at least one engine of ``SITE_ENGINES``."""
    return any(
        getattr(ref, "name", None) in SITE_ENGINES
        for ref in getattr(search.search_query, "engineref_list", None) or ()
    )


def skip_reason(search) -> str | None:
    """The counter a search that neither reads nor stores a row adds, or None
    when the cache serves it. An onion search counts as ``onion_search`` even
    with a per-visitor plugin on, and a site search as ``site_search``."""
    if onion_search(search):
        return ctr.ONION_SEARCH
    if site_search(search):
        return ctr.SITE_SEARCH
    if not PER_VISITOR_PLUGINS.isdisjoint(getattr(search, "user_plugins", None) or ()):
        return ctr.PER_VISITOR
    return None


def per_visitor(search) -> bool:
    """True when the visitor turned on a plugin that rewrites results per visitor,
    or the search sends an onion engine or a site engine."""
    return skip_reason(search) is not None


def answerer_query(query: str) -> bool:
    """True when the first word of ``query`` names an answerer (random, avg,
    max ...). ``Search.search`` asks the answerers before any engine, and a
    cache hit skips ``Search.search``, so such a query never reads a row: a
    close row would hide the answerer's answer (TIN-9053)."""
    import searx.answerers  # pylint: disable=import-outside-toplevel

    words = query.split()
    return bool(words) and words[0] in searx.answerers.STORAGE


def _from_engine(name: str) -> bool:
    from searx.engines import engines  # pylint: disable=import-outside-toplevel

    return name in engines


def snapshot(container) -> list[dict]:
    """The rows to store for a closed container: its results, then the
    answers and infoboxes of its engines."""
    rows = serialize_results(container.get_ordered_results())
    rows.extend(
        serialize_extras(getattr(container, "answers", ()), getattr(container, "infoboxes", ()), _from_engine)
    )
    return rows


def replay_extras(container, rows) -> None:
    """Put a row's stored answers and infoboxes back on the page."""
    answers, infoboxes = restore_extras(rows)
    if answers:
        from searx.result_types import Answer  # pylint: disable=import-outside-toplevel

        for answer in answers:
            container.extend(answer["engine"], [Answer(answer=answer["answer"], url=answer["url"])])
    if infoboxes:
        container.extend(None, infoboxes)


class SXNGPlugin(Plugin):
    """PostgreSQL result cache with bge-m3 semantic deduplication."""

    id = "pg_cache"
    active = True

    def __init__(self, plg_cfg: "PluginCfg") -> None:
        super().__init__(plg_cfg)
        self.info = PluginInfo(
            id=self.id,
            name="PostgreSQL Cache",
            description="Caches search results in PostgreSQL, keyed by query and by bge-m3 meaning.",
            preference_section="general",
        )

    def init(self, app) -> bool:  # pylint: disable=unused-argument
        pool = runtime.pool()
        if pool is None:
            self.log.warning("PG cache plugin inactive: no database connection")
            return False
        try:
            with pool.connection() as conn:
                applied = migrate.apply(conn)
            if applied:
                self.log.info("PG cache migrations applied: %s", applied)
        except Exception as exc:  # pylint: disable=broad-except
            self.log.error("PG cache migration failed: %s", exc)
            return False
        if runtime.embedder() is None:
            self.log.info("semantic key off: XOXD_EMBED_URL not set")
        return True

    def pre_search(self, request: "SXNG_Request", search: "SearchWithPlugins") -> bool:
        cache = runtime.result_cache()
        if cache is None:
            return True
        params = SearchParams.from_search_query(search.search_query)
        reason = skip_reason(search)
        # Count this client once among the askers of this exact text; the
        # typeahead offers a query only after enough distinct clients. An
        # onion search is not counted, so its text never reaches another
        # visitor's suggestions. A per-visitor search still counts: its text
        # is an ordinary query, only its results are per visitor.
        valkey = searx.valkeydb.client()
        counter = runtime.client_counter(valkey)
        if counter is not None and reason != ctr.ONION_SEARCH:
            counter.record(params.query, getattr(request, "remote_addr", None))
        if reason is not None:
            # Not a lookup, so neither a hit nor a miss. The vector cache and
            # the store stay untouched. This runs before the answerer check,
            # so an onion or per-visitor search that starts with an answerer
            # keyword is counted and never stored either.
            cache.counters.add(reason)
            search._pg_cache_hit = False  # pylint: disable=protected-access
            search._xoxd_skip_store = True  # pylint: disable=protected-access
            return True
        if answerer_query(params.query):
            # The answerers answer, or the engines run and store as on a miss.
            search._pg_cache_hit = False  # pylint: disable=protected-access
            return True
        # Query vectors are shared through Valkey, so a repeat on the other
        # pod needs no embed call. Without Valkey every lookup embeds.
        cache.use_valkey(valkey)
        try:
            found = cache.lookup(params)
        except Exception as exc:  # pylint: disable=broad-except
            self.log.warning("PG cache read error: %s", exc.__class__.__name__)
            return True
        search._xoxd_embedding = found.embedding  # pylint: disable=protected-access
        search._xoxd_embed_tried = found.embed_tried  # pylint: disable=protected-access
        search._xoxd_pending = found.pending  # pylint: disable=protected-access
        if found.results is None:
            search._pg_cache_hit = False  # pylint: disable=protected-access
            return True
        try:
            restored = restore_results(found.results)
            if restored:
                # ResultContainer has no add_result. One extend call keeps the
                # stored order as the merge positions; each dict names its
                # own engine.
                container = search.result_container
                container.extend(None, [result for _, result in restored])
                from searx.engines import engines  # pylint: disable=import-outside-toplevel
                if any(getattr(engines.get(name), "paging", False) for name, _ in restored):
                    container.paging = True
                if found.kind == "exact":
                    # Only the row of this very query: a close query's answer
                    # (a sum, a conversion) is not this query's answer.
                    try:
                        replay_extras(container, found.results)
                    except Exception as exc:  # pylint: disable=broad-except
                        self.log.warning("PG cache answer replay error: %s", exc.__class__.__name__)
        except Exception as exc:  # pylint: disable=broad-except
            self.log.warning("PG cache replay error: %s", exc.__class__.__name__)
            restored = []
        if not restored:
            # The engines answer this search. Its results are stored once per
            # REPLAY_COOLDOWN for this key, not on every hit of a row that
            # cannot replay.
            search._pg_cache_hit = False  # pylint: disable=protected-access
            search._xoxd_skip_store = not cache.replay_failed(params)  # pylint: disable=protected-access
            return True
        search._pg_cache_hit = True  # pylint: disable=protected-access
        if found.refresh:
            self._refresh_ahead(cache, params, search.search_query, found.count)
        self.log.debug("PG cache %s hit (%d results)", found.kind, len(found.results))
        return False

    def _refresh_ahead(self, cache, params: SearchParams, search_query, stored_count) -> None:
        """Ask the engines again in the background for a row near its expiry.

        The visitor's page is already answered from the row. The background
        search is a plain ``Search``: it runs no plugin hook, so it neither
        reads the cache nor counts a client. Engine threads copy the request
        context, so the work starts under a copy of this request's context.
        A refresh in which an engine did not answer is marked degraded, so the
        cache keeps a fuller row and stores a thin one for five minutes only."""
        from flask import copy_current_request_context  # pylint: disable=import-outside-toplevel
        from searx.search import Search  # pylint: disable=import-outside-toplevel

        @copy_current_request_context
        def run() -> Fresh:
            fresh = Search(search_query)
            container = fresh.search()
            container.close()
            return Fresh(snapshot(container), degraded=bool(container.unresponsive_engines))

        try:
            cache.refresh(params, run, stored_count)
        except Exception as exc:  # pylint: disable=broad-except
            self.log.info("refresh-ahead not started: %s", exc.__class__.__name__)

    def post_search(self, request: "SXNG_Request", search: "SearchWithPlugins") -> None:
        if (
            getattr(search, "_pg_cache_hit", False)
            or getattr(search, "_xoxd_partial", False)
            or getattr(search, "_xoxd_skip_store", False)
            or per_visitor(search)
        ):
            return None
        cache = runtime.result_cache()
        if cache is None:
            return None
        after_close = getattr(search, "after_close", None)
        if after_close is None:
            self._store(cache, search)
        else:
            # get_ordered_results closes the container. Plugins whose
            # post_search runs after this one would lose their answers, so the
            # store waits until every plugin has answered (TIN-9053).
            after_close.append(lambda: self._store(cache, search))
        return None

    def _store(self, cache, search: "SearchWithPlugins") -> None:
        if per_visitor(search):
            # The deferred store checks again: nothing it writes, results,
            # answers or infoboxes, may come from an onion or per-visitor
            # search (TIN-9053).
            return None
        params = SearchParams.from_search_query(search.search_query)
        try:
            results = snapshot(search.result_container)
            cache.store(
                params,
                results,
                getattr(search, "_xoxd_embedding", None),
                embed_tried=getattr(search, "_xoxd_embed_tried", False),
                pending=getattr(search, "_xoxd_pending", None),
                degraded=bool(search.result_container.unresponsive_engines),
            )
        except Exception as exc:  # pylint: disable=broad-except
            self.log.warning("PG cache write error: %s", exc.__class__.__name__)
        return None
