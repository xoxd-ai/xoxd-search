# SPDX-License-Identifier: AGPL-3.0-or-later
"""The local items as JSON, for agents and other programs (TIN-8889).

``GET /local/search.json?q=&kind=&limit=`` answers with the tools, events, news
and notices of ``xoxd_search.local.lookup``. ``/search?format=json`` keeps
SearXNG's own shape and carries none of them. Jess, January 1, 2027: "properly
expose our full search capabilities via MCP and agent skills".

A query is read as the page reads it (``place.py``), so "LA events" asks about
Lewiston-Auburn. One that names another place gets ``elsewhere: true`` and no
items. Nothing by meaning is added: every item is one the lookup gave.

A tool is here only when the page would offer it too: a sure match or one that
does the whole job, and none to a person who is hurt, stuck or without a home.
A loose match of a tool is left out, because a program reads it as advice.

``snippet`` is always empty for news. Two of the papers allow search to show
links and short excerpts and say ``use=reference``, so a program gets the
headline and the link.

A provider that failed or had no time makes the answer ``partial``. With no item
left to show it is a 503, so that a fault never reads as "nothing is on".

The lookups run on places of their own (``API``), so agents never take those of
a page or of the typeahead. No query is logged or stored. It imports nothing
from ``searx``. The route in ``searx/webapp.py`` calls :func:`reply`.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
import typing as t
import unicodedata

from . import local_block, local_index, runtime
from . import place as places
from .local import CLUB
from .local import SOURCE as CLUB_SOURCE
from .place import Place
from .sources import jobs, registry
from .sources.trouble import in_trouble

log = logging.getLogger("xoxd_search.local_api")

PATH = "/local/search.json"
VERSION = 1
AREA = "Lewiston-Auburn, Maine"
# agent_contract.json says the same. tests/test_local_api.py compares them.
KINDS = ("tool", "event", "news", "notice", "business", "page")
MAX_QUERY_CHARS = 200
DEFAULT_LIMIT = 10
MAX_LIMIT = 20
# Items asked for, so that a filter by kind has something left to keep.
ASK = 50
RETRY_RATE = 60
RETRY_BUSY = 5

API = local_block.Places("xoxd-local-api")

Reply = tuple[int, bytes, dict[str, str]]


def _json(status: int, body: dict[str, t.Any], **headers: str) -> Reply:
    text = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
    return status, text.encode("utf-8", "replace"), {"X-Content-Type-Options": "nosniff", **headers}


def _error(status: int, message: str, retry: int | None = None) -> Reply:
    headers = {"Cache-Control": "no-store"}
    if retry is not None:
        headers["Retry-After"] = str(retry)
    return _json(status, {"error": message}, **headers)


def _asked(args: t.Mapping[str, str]) -> tuple[str, str, int] | str:
    """The query, the kind and the limit, or the sentence of a 400."""
    query = " ".join((args.get("q") or "").split())
    if not query:
        return "q is required"
    if len(query) > MAX_QUERY_CHARS:
        return f"q holds more than {MAX_QUERY_CHARS} characters"
    if any(unicodedata.category(c) in ("Cc", "Cs") for c in query):
        return "q holds a control character"  # PostgreSQL stores no NUL
    kind = args.get("kind") or ""
    if kind and kind not in KINDS:
        return "kind is one of " + ", ".join(KINDS)
    limit = args.get("limit") or str(DEFAULT_LIMIT)
    if not re.fullmatch(r"[0-9]{1,2}", limit, re.ASCII) or not 1 <= int(limit) <= MAX_LIMIT:
        return f"limit is a whole number from 1 to {MAX_LIMIT}"
    return query, kind, int(limit)


def _events(events: list[t.Any], place: Place, now: dt.datetime) -> list[t.Any]:
    """Events in the order of the page's block. For a month the block keeps two
    of each source and four in all. Here the others of that month follow."""
    first = local_block._listed(events, place, now)  # pylint: disable=protected-access
    cities = local_index.read_query(place.local_query, now).cities
    away = any(local_index.other_city(cities, i) for i in first)
    days = local_index.days_asked(place.local_query, now)
    left = [
        i
        for i in local_block.in_order(events)
        if not any(i is j for j in first) and (away or not local_index.other_city(cities, i))
    ]
    left.sort(key=lambda i: not (days and local_block.on_days(i, days)))
    return [*first, *left]


def ordered(items: list[t.Any], place: Place, now: dt.datetime) -> list[t.Any]:
    """A search for events as such lists them by date, then the rest. Any other
    keeps the order of the lookup, with the strong matches first."""
    asked: list[t.Any] = []
    if place.whole_kind and "event" in place.kinds:
        asked = _events([i for i in items if i.kind == "event"], place, now)
        items = [i for i in items if i.kind != "event"]
    return [*asked, *sorted(items, key=lambda i: i.score < local_block.FLOOR)]


def _offered(items: list[t.Any], strong: bool, query: str) -> list[t.Any]:
    """``items`` with only the tools that ``local_block.chosen`` may offer."""
    if in_trouble(query):
        return [i for i in items if i.kind != "tool"]
    if strong and any(i.score >= local_block.FLOOR for i in items):
        return [i for i in items if i.kind != "tool" or i.score >= local_block.FLOOR]
    said = jobs.Query(query, trouble=False)
    return [i for i in items if i.kind != "tool" or said.finds(i.title)]


def _time(value: t.Any) -> str | None:
    at = local_block.when(value)
    return at[0].isoformat(timespec="seconds") if at else None


def _source_title(name: str) -> str:
    if name == CLUB_SOURCE:
        return CLUB
    known = registry.BY_NAME.get(name)
    return known.title if known else name


def _row(item: t.Any, days: tuple[dt.datetime, dt.datetime] | None) -> dict[str, t.Any]:
    starts = _time(item.starts_at)
    return {
        "kind": item.kind,
        "title": " ".join(str(item.title).split()),
        "url": item.url,
        "source": item.source,
        "source_title": _source_title(item.source),
        "snippet": "" if item.kind == "news" else " ".join(str(item.snippet or "").split()),
        "place": item.place or None,
        "starts_at": starts,
        "ends_at": _time(item.ends_at),
        "all_day": local_block.no_hour(item) if starts else None,
        "match": "strong" if item.score >= local_block.FLOOR else "related",
        "in_asked_days": local_block.on_days(item, days) if days and item.kind == "event" else None,
    }


def reply(
    args: t.Mapping[str, str],
    allowed: bool,
    now: dt.datetime | None = None,
    find: local_block.Lookup | None = None,
) -> Reply:
    """Status code, JSON body and headers of ``PATH``. ``allowed`` is False for
    an address over the limit. ``find`` stands for ``local.lookup`` in a test."""
    if not allowed:
        return _error(429, "too many requests", RETRY_RATE)
    asked = _asked(args)
    if isinstance(asked, str):
        return _error(400, asked)
    query, kind, limit = asked
    cfg = runtime.config()
    find = find or local_block.lookup()
    if not cfg.local_enabled or find is None:
        return _error(503, "the local search is off", RETRY_BUSY)
    now = now or dt.datetime.now(dt.timezone.utc)
    try:
        place = places.read(query, "all", now=now)
        items: list[t.Any] = []
        partial = False
        # A query for another place, or for events long past, asks nothing.
        if place.block and not place.elsewhere:
            answer = local_block.ask(find, place.local_query, place.local_lang, ASK, cfg.local_timeout, pool=API)
            items = local_block._usable(answer.items, now)  # pylint: disable=protected-access
            items = _offered(items, answer.strong, place.query)
            partial = bool(answer.missed)
        if kind:
            items = [i for i in items if i.kind == kind]
        days = local_index.days_asked(place.local_query, now)
        rows = [_row(i, days) for i in ordered(items, place, now)[:limit]]
    except local_block.Late:
        return _error(503, "the local search did not answer in time", RETRY_BUSY)
    except Exception as exc:  # pylint: disable=broad-except
        # The class only: a message could hold the query.
        log.warning("local search for a program failed: %s", exc.__class__.__name__)
        return _error(503, "the local search failed", RETRY_BUSY)
    if partial and not rows:
        return _error(503, "a part of the local search failed and the rest found nothing", RETRY_BUSY)
    body = {
        "version": VERSION,
        "query": query,
        "read_as": place.local_query,
        "area": AREA,
        "elsewhere": place.elsewhere,
        "partial": partial,
        "generated_at": now.astimezone(dt.timezone.utc).isoformat(timespec="seconds"),
        "items": rows,
    }
    return _json(200, body, **{"Cache-Control": "private, max-age=60"})
