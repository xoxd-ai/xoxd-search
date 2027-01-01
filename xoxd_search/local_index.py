# SPDX-License-Identifier: AGPL-3.0-or-later
"""The stored provider of the local search: ``local_docs`` in PostgreSQL (TIN-8889).

:func:`stored_items` is a provider of ``xoxd_search/local.py``. It ranks with
three legs and joins them by reciprocal rank:

- full text over title, match words, place and text
- trigrams over the title, for typing mistakes, when pg_trgm is there
- bge-m3 neighbours, when the word legs gave no strong match and the query
  names this area, asks for events or news or asks to borrow

Any other search never asks the embedder: it would wait for a neighbour that
cannot change its page, and take the one slot that web searches share. The
word legs answer first. The neighbours get what is left of the deadline, so a
slow, busy or missing embedder costs its leg and nothing else. Every error
fails open to fewer items. Each statement leaves out expired rows and events
that have ended, whatever the ingest job did last.

A query that only asks what is on ("events this weekend", "LA news") has no
word to match. It lists the coming events or the newest news instead, and so
does one that asks for music ("live music"). A query that names days gets the
events of those days, and after them the next ones, none of which is strong.

The days of one event are rows of their own. Each statement gives the first of
them that it may, so a weekly event never fills a list. A query that names one
of the two cities gets what belongs to that city first, and nothing that
belongs to the other alone is strong.

An item scores at ``local.STRONG`` or above by the rules of ``local.py`` and
``match.py``, the ones the copy in memory follows, so a stored copy never undoes
them: see :func:`_strong`. The words for a job, a trigram and a neighbour find
an item and never make it strong. A list is strong when the visitor asked for
events or news by name. Both bands stay under the in-memory provider's own, so
a live tool card with its availability wins over its stored copy.

The deadline holds on this side too. ``statement_timeout`` runs in the server,
which says nothing when it is stopped, so a watchdog shuts the connection's
socket when the time is up.

It imports nothing from ``searx``. It logs no query.
"""

from __future__ import annotations

import concurrent.futures
import contextlib
import dataclasses
import datetime as dt
import json
import logging
import os
import re
import socket
import threading
import time
import typing as t

from . import config as _config
from . import day_words, local, match, tool_dangers, tool_examples, toolbus, zone
from .embed import EmbedClient, normalize_query, vector_literal
from .gftb import _Watchdog
from .local import STRONG, LocalItem
from .sources import when
from .sources.text import is_closure
from .vectors import VectorCache

log = logging.getLogger("xoxd_search.local_index")

# Neither number is measured on live queries. The query set in tests/relevance
# is to set them.
NEAR_DISTANCE = 0.45
# Of each word. "sewng" and "sewing" share 0.444, "hang" and "hand" 0.429.
TYPO_FLOOR = 0.44

LEG_ROWS = 40
NEAR_ROWS = 12
SNIPPET_CHARS = 240
# The constant of reciprocal rank fusion.
RRF_K = 60
# Share of its words a query of three or more must find in an item.
COVERAGE = 0.6
# Seconds kept back from the embedder for the neighbour statement.
NEAR_SQL_MARGIN = 0.05
MIN_LEG_SECONDS = 0.01
# The server's own limit ends a statement this much before the watchdog does:
# a canceled statement leaves the connection usable.
SERVER_MARGIN = 0.02
# A missing table rests the index for ERROR_PAUSE. Any other database error, or
# a wait that gave no connection, may be one slow moment of a healthy server.
# In a leg of less than POOL_SECONDS it is not counted. Two in a row rest the
# index for FIRST_PAUSE, and each further one for twice as long, up to
# ERROR_PAUSE.
ERROR_PAUSE = 30.0
FIRST_PAUSE = 2.0
POOL_SECONDS = 0.05
# A missing pg_trgm is looked for again after this long.
TRGM_RECHECK = 300.0
MAX_WORDS = 12

_COLUMNS = "d.id, d.source, d.kind, d.title, d.url, d.text, d.place, d.starts_at, d.ends_at"
# An event with no end counts for three hours when a query names its days, and
# for its whole day when it starts at midnight: it then has no hour.
_LIVE = """d.expires_at > now() AND (d.ends_at IS NULL OR d.ends_at > now())
  AND (%(kind)s::text IS NULL OR d.kind = %(kind)s)
  AND (%(until)s::timestamptz IS NULL OR d.starts_at IS NULL
       OR (d.starts_at < %(until)s AND COALESCE(d.ends_at,
               CASE WHEN (d.starts_at AT TIME ZONE '""" + zone.NAME + """')::time = '00:00' THEN d.expires_at
                    ELSE d.starts_at + interval '3 hours' END) > %(since)s))
  AND (%(after)s::timestamptz IS NULL OR d.starts_at >= %(after)s)"""
# Counts the days of one event, which share a source and a title.
_NTH = """row_number() OVER (
    PARTITION BY d.source, d.kind,
        CASE WHEN d.kind IN ('event', 'notice') AND d.starts_at IS NOT NULL THEN lower(d.title) ELSE d.url END
    ORDER BY d.starts_at, d.id)"""

TRGM_SQL = "SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm'"

# A word of four letters or more also matches a longer word it starts, except
# in news, where "port" must not bring every Portland headline.
WORDS_SQL = f"""
WITH q AS MATERIALIZED (
    SELECT '''' || lex || '''' AS lex, CASE WHEN length(lex) >= 4 THEN ':*' ELSE ':' END AS pre
    FROM unnest(tsvector_to_array(to_tsvector('english', %(q)s))) AS lex
), a AS MATERIALIZED (
    SELECT count(*) AS n, string_agg(lex || rtrim(pre, ':'), ' | ')::tsquery AS hit FROM q
)
SELECT * FROM (
SELECT {_COLUMNS}, a.n, c.every, c.key, c.title AS named, {_NTH} AS nth,
       ts_rank_cd(d.tsv, a.hit) AS weight, d.published_at
FROM a CROSS JOIN local_docs d CROSS JOIN LATERAL (
    SELECT count(*) FILTER (WHERE d.tsv @@ (lex || p)::tsquery) AS every,
           count(*) FILTER (WHERE d.tsv @@ (lex || p || 'AB')::tsquery) AS key,
           count(*) FILTER (WHERE d.tsv @@ (lex || p || 'A')::tsquery) AS title
    FROM q, LATERAL (SELECT CASE WHEN d.kind = 'news' THEN ':' ELSE pre END AS p) AS x
) AS c
WHERE a.n > 0 AND d.tsv @@ a.hit AND {_LIVE}
) AS d
WHERE d.nth = 1
ORDER BY d.named DESC, d.key DESC, d.every DESC, d.weight DESC,
         d.starts_at NULLS LAST, d.published_at DESC NULLS LAST, d.id
LIMIT {LEG_ROWS}
"""

# Every word must be close to a word of the title. Compared as a whole,
# "metal music" would be half a "Metal Detector". The longest word drives the
# index.
TYPO_SQL = f"""
SELECT * FROM (
SELECT {_COLUMNS}, c.near, {_NTH} AS nth
FROM local_docs d CROSS JOIN LATERAL (
    SELECT min(strict_word_similarity(w, d.title)) AS near FROM unnest(string_to_array(%(q)s, ' ')) AS w
) AS c
WHERE d.title %%>> %(longest)s AND c.near > {TYPO_FLOOR} AND d.kind <> 'news' AND {_LIVE}
) AS d
WHERE d.nth = 1
ORDER BY d.near DESC, d.id
LIMIT {LEG_ROWS}
"""

# Every live row is measured. There are some hundreds, and a walk of the vector
# index would end among the days of one event.
NEAR_SQL = f"""
SELECT * FROM (
SELECT {_COLUMNS}, d.embedding <=> %(vec)s::halfvec AS distance, {_NTH} AS nth
FROM local_docs d
WHERE d.embedding IS NOT NULL AND d.embed_model = %(model)s AND {_LIVE}
) AS d
WHERE d.nth = 1
ORDER BY d.distance, d.id
LIMIT {NEAR_ROWS}
"""

# The vector of a search that the result cache answered by an exact hit.
CACHED_VECTOR_SQL = """
SELECT query_embedding::text FROM searxng_cache
WHERE query_hash = %(key)s AND embed_model = %(model)s AND query_embedding IS NOT NULL
"""

# Titles of government meetings. They are open to the public and few people who
# ask what is on mean them, so they come after everything else unless the query
# has such a word itself.
MEETING = (
    r"\m(meetings?|(sub)?committees?|councils?|commissions?|task force|working group|board of"
    r"|(school|planning|zoning|finance|appeals|advisory|library) board)\M"
)
# Headlines near first. The two cities, without the university in Alabama.
CITIES = {"lewiston": r"\mlewiston\M(?!,? (idaho|id|ny|new york))", "auburn": r"\mauburn\M(?! (university|tigers))"}
# Towns and places around them, reviewed by hand. A name that is as often a
# country, another city or a person counts only after "in": Turner, Greene.
# Poland, Durham, Leeds and Wales are left out: "in Poland" is the country.
NEARBY = (
    r"\m(androscoggin|sabattus|lisbon( falls)?|mechanic falls|minot|livermore( falls)?|bates college|great falls"
    r"|central maine (medical|healthcare)|st\.? mary's (hospital|regional))\M|\min (turner|greene)\M"
)
AREA = "|".join([*CITIES.values(), NEARBY])
# The city of a source that is about one.
_CITY_OF = {
    "lewiston-news": "lewiston",
    "lewiston-alerts": "lewiston",
    "lewiston-calendar": "lewiston",
    "lewiston-library": "lewiston",
    "dla-events": "lewiston",
    "auburn": "auburn",
}
# Bodies of the two cities together, such as the LA community forest board.
JOINT = r"\m(l-?a|lacfb)\M"
# What tells the city of an item. The place of a headline is its newspaper's.
_ABOUT = " ".join(
    ["d.title || CASE WHEN d.kind = 'news' THEN '' ELSE ' ' || d.place END || CASE d.source", *(f"WHEN '{name}' THEN ' {city}'" for name, city in _CITY_OF.items()), "ELSE '' END"]
)
# Words in a title that say an event is music.
MUSIC_TITLE = (
    r"\m(concerts?|live music|open mic|jazz|blues|bluegrass|folk music|orchestra|symphony|choir|chorus|choral|recital"
    r"|bands?|singers?|tribute)\M"
)

# The next items of every source in turn, so one busy calendar does not push
# the others off a short list. They are then shown in order of time, meetings
# last. When one city was asked for, what belongs to the other alone comes after
# all that. News goes by place first: the city that was asked for, either city, a
# town nearby, one of them in the excerpt, the rest of Maine.
LIST_SQL = f"""
SELECT * FROM (
    SELECT e.*, row_number() OVER (
        PARTITION BY e.source, e.meeting, e.far
        ORDER BY CASE WHEN e.kind = 'news' THEN NULL ELSE e.starts_at END, e.published_at DESC NULLS LAST, e.id
    ) AS turn
    FROM (
        SELECT {_COLUMNS}, d.published_at, d.kind = 'event' AND d.title ~* '{MEETING}' AS meeting,
               CASE WHEN d.kind <> 'news' THEN ({_ABOUT} ~* %(cities)s AND NOT {_ABOUT} ~* %(city)s
                         AND d.title !~* '{JOINT}')::int
                    WHEN {_ABOUT} ~* %(city)s THEN 0
                    WHEN {_ABOUT} ~* %(cities)s THEN 1
                    WHEN d.title ~* %(nearby)s THEN 2
                    WHEN d.text ~* %(cities)s OR d.text ~* %(nearby)s THEN 3
                    ELSE 4 END AS far,
               {_NTH} AS nth
        FROM local_docs d
        WHERE {_LIVE}
          AND (%(music)s::text IS NULL OR d.title ~* %(music)s OR d.text ~* '\\m(concerts?|live music)\\M')
    ) AS e
    WHERE e.nth = 1
) AS d
ORDER BY d.far, d.meeting, d.turn, d.starts_at NULLS LAST, d.published_at DESC NULLS LAST, d.id
LIMIT %(limit)s
"""


def _python(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern.replace(r"\m", r"\b").replace(r"\M", r"\b"), re.I)


_IS_MEETING = _python(MEETING)
_IS_NEAR = _python(AREA)
_IS_JOINT = _python(JOINT)
_IS_CITY = {city: _python(pattern) for city, pattern in CITIES.items()}


def is_meeting(title: str) -> bool:
    """Whether a title is that of a government meeting."""
    return bool(_IS_MEETING.search(title))


def other_city(cities: t.Sequence[str], item: t.Any) -> bool:
    """Whether an item belongs to the city that the query did not name, and to
    that one alone. ``cities`` are those it named. The same test as ``far`` in
    ``LIST_SQL``. A tool and a link belong to no city."""
    if len(cities) != 1 or item.kind not in ("event", "notice", "news") or _IS_JOINT.search(str(item.title)):
        return False
    about = [item.title, _CITY_OF.get(item.source, ""), "" if item.kind == "news" else item.place or ""]
    found = {city for city, pattern in _IS_CITY.items() if pattern.search(" ".join(map(str, about)))}
    return bool(found) and cities[0] not in found


# --- what the query asks ------------------------------------------------------

_WORD = re.compile(r"[^\W_]+")
# The words for events and news in the site's languages. Every non-English
# one is a machine draft.
EVENT_WORDS = frozenset(
    "event events happening happenings evento eventos événement événements evenement evenements "
    "dhacdo dhacdooyin فعاليات".split()
)
NEWS_WORDS = frozenset("news headlines noticias notícias nouvelles actualités actualites wararka أخبار".split())
_WHAT_TO_DO = ["what", "to", "do"]
_THINGS_TO_DO = re.compile(r"\bthings? to do\b|\bwhat(?:'|’)?s (?:on|going on|happening)\b", re.I)
PLACE_WORDS = frozenset("la l a lewiston auburn maine me near nearby here local downtown twin cities area".split())
FILLER = frozenset(
    "a an the i my we our you is are am do does can could in on at of for to and or with any some there "
    "where when how what which who s this next upcoming coming find show get need want please "
    "borrow borrowing rent lend loan tool tools de del du des da en em el le les à".split()
)
TIME_WORDS = frozenset(["today", "tonight", "tomorrow", day_words.OVERMORROW, "weekend", "week"])
# With one of these a weekday, a date or a month is read: "may" and "march" are
# verbs too, and "friday" alone is a film.
DATED_WORDS = frozenset("festival festivals concert concerts gig gigs".split())
# Words around "news" and "events" that name no subject.
LATEST = frozenset("latest breaking newest recent".split())
# These name none when nothing else is left: "community events", but not
# "community college events" or "new york news".
ALONE = frozenset("community public new top all more calendar schedule list".split())
# The places that tie a query to this area. "la" is also Los Angeles.
NEAR_WORDS = frozenset("lewiston auburn near nearby local downtown".split())
# The town beside ours, and not the capital.
_LISBON = re.compile(r"\blisbon (?:falls|maine|me)\b")
# These ask for a concert, "live music" too. "music" alone asks for a song.
CONCERT_WORDS = frozenset("concert concerts gig gigs".split())
# A gig is a job too, so alone it lists the concerts and is not strong.
GIG_WORDS = frozenset("gig gigs".split())
MUSIC_WORDS = CONCERT_WORDS | {"live", "music"}
# A slip in one of these is still that word: "evnts", "wekend". Words and names
# that are themselves and one slip away are in _OTHER_WORDS: Lewistown is a town
# in Montana and in Pennsylvania.
_MISSPELT = tuple("events event weekend tonight tomorrow lewiston auburn concerts concert".split())
_ALSO = {"tonite": "tonight", "2nite": "tonight", "tmrw": "tomorrow", "todays": "today"}
_OTHER_WORDS = frozenset(
    "advents concept concepts concern concerns concerto concertos concret concrete conceit conceits consort consorts"
    " convert converts evens evert everts evens eventing levinston weekends"
    " concent concents concerta evant lewisson lewistown weekender weeknd".split()
)
# The singer, unless the words beside it say that it is the weekend.
_SINGER = "weeknd"


@dataclasses.dataclass(frozen=True)
class Ask:
    """What a query asks of the index. ``words`` holds what is left to match."""

    words: str
    kind: str | None = None
    since: dt.datetime | None = None
    until: dt.datetime | None = None
    # The query says "events" or "news", not only a day.
    named: bool = False
    # It names a place of this area.
    near: bool = False
    # The cities it names, or both.
    cities: tuple[str, ...] = tuple(CITIES)
    # It asks for music, whatever the event's own words are.
    music: bool = False
    # It asks to borrow. "land for rent" does not.
    borrow: bool = False


def _window(words: list[str], now: dt.datetime) -> tuple[dt.datetime | None, dt.datetime | None]:
    """The Eastern days the query names, as an open interval in UTC."""
    day = when.to_local(now).replace(hour=0, minute=0, second=0, microsecond=0)
    one = dt.timedelta(days=1)
    later = dt.timedelta(days=7) if "next" in words else dt.timedelta()
    if "weekend" in words:
        # Friday from 5 PM to the end of Sunday. On a Sunday it is today.
        monday = day - day.weekday() * one + later
        start, end = monday + 4 * one + dt.timedelta(hours=17), monday + 7 * one
    elif "week" in words:
        start = day - day.weekday() * one + later
        end = start + 7 * one
    elif day_words.OVERMORROW in words:
        start, end = day + 2 * one, day + 3 * one
    elif "tomorrow" in words:
        start, end = day + one, day + 2 * one
    elif "tonight" in words:
        start, end = day + dt.timedelta(hours=17), day + one
    elif "today" in words:
        start, end = day, day + one
    else:
        return None, None
    return max(when.to_utc(start), now), when.to_utc(end)


def _dated_window(found: day_words.Dated, now: dt.datetime) -> tuple[dt.datetime, dt.datetime]:
    """The days of a weekday, a date or a month, as an interval like that of
    :func:`_window`. Each is the next one to come, or the current one."""
    today = when.to_local(now).replace(hour=0, minute=0, second=0, microsecond=0)
    one = dt.timedelta(days=1)
    if found.weekdays:
        first, *others = found.weekdays
        if found.after:
            start = today + (7 - today.weekday() + first) * one
        else:
            start = today + (first - today.weekday()) % 7 * one
        # "saturday and sunday": each of the others after the first.
        end = start + max([0, *((day - first) % 7 for day in others)]) * one + one
        if found.evening:
            start += dt.timedelta(hours=17)
    else:
        assert found.month is not None
        year = found.year or today.year + (found.month < today.month)
        start = dt.datetime(year, found.month, 1)
        end = dt.datetime(year + found.month // 12, found.month % 12 + 1, 1)
        if found.days:
            try:
                start = dt.datetime(year, found.month, found.days[0])
                if found.year is None and start < today:
                    start = dt.datetime(year + 1, found.month, found.days[0])
                last = dt.datetime(start.year, found.month, found.days[-1])
                end = max(start, last) + one
            except ValueError:
                pass  # "february 30" is read as the month
    since, until = when.to_utc(start), when.to_utc(end)
    return (since if until <= now else max(since, now)), until


def _meant(word: str) -> str:
    """``word``, or the word of ``_MISSPELT`` it is one slip from."""
    if word in _ALSO:
        return _ALSO[word]
    known = word in _MISSPELT or word in _OTHER_WORDS or word in EVENT_WORDS
    if known or len(word) < 5 or not word.isascii():
        return word
    return next((w for w in _MISSPELT if w[0] == word[0] and match.edit_distance(word, w, 1) <= 1), word)


def put_right(words: t.Iterable[str]) -> list[str]:
    """The words of one query, in lower case, with slips in the words for
    events, days and the two cities put right. "weeknd" is the weekend after
    "this" or "next", or in a query for events where no "the" stands before
    it: "events this weeknd", but not "the weeknd news"."""
    out = [_meant(word) for word in words]
    events = bool(EVENT_WORDS.intersection(out) or _THINGS_TO_DO.search(" ".join(out)))
    for at, word in enumerate(out):
        before = out[at - 1] if at else ""
        if word == _SINGER and (before in ("this", "next") or (events and before != "the")):
            out[at] = "weekend"
        elif word == "lewistown" and out[at + 1 : at + 2] in (["maine"], ["me"]):
            out[at] = "lewiston"
    return out


def day_names(words: t.Sequence[str]) -> frozenset[str]:
    """Those of ``words`` that say when, in a query for events."""
    found = day_words.dated(words)
    return (TIME_WORDS | {"next"} | (found.used if found else frozenset())).intersection(words)


def _what_to_do(words: list[str]) -> list[str]:
    """Read "what to do today" as a search for events. "what to do with old
    paint" is none, so nothing but a day or a place here may stand beside it."""
    for at in range(len(words) - 2):
        if words[at : at + 3] == _WHAT_TO_DO:
            rest = [*words[:at], *words[at + 3 :]]
            if PLACE_WORDS.union(day_names(rest), "in on at for the this around".split()).issuperset(rest):
                return ["events", *rest]
    return words


def read_words(query: str) -> list[str]:
    """The words of ``query``, put right, with the days in English."""
    asked = _THINGS_TO_DO.sub(" events ", normalize_query(query)[:200])
    words = day_words.english([w.casefold() for w in _WORD.findall(asked)])
    return _what_to_do(put_right(words))


def days_asked(query: str, now: dt.datetime) -> tuple[dt.datetime, dt.datetime] | None:
    """The start and end of the days ``query`` names, or None."""
    ask = read_query(query, now)
    since, until = ask.since, ask.until
    return (since, until) if since and until else None


def asks_for_all(query: str, now: dt.datetime) -> bool:
    """Whether ``query`` asks for events of any sort in both cities. Only then
    does an empty answer say that no source lists anything."""
    ask = read_query(query, now)
    return ask.kind == "event" and not ask.words and not ask.music and len(ask.cities) == len(CITIES)


def one_day(days: tuple[dt.datetime, dt.datetime]) -> bool:
    """Whether the interval lies in one Eastern day."""
    return when.to_local(days[0]).date() == when.to_local(days[1] - dt.timedelta(seconds=1)).date()


def read_query(query: str, now: dt.datetime) -> Ask:
    words = read_words(query)
    since, until = _window(words, now)
    kind = None
    named = True
    drop = PLACE_WORDS | FILLER | TIME_WORDS
    if "calendar" in words and "community" in words:
        words.append("events")
    events = not EVENT_WORDS.isdisjoint(words)
    if events or not DATED_WORDS.isdisjoint(words) or {"live", "music"}.issubset(words):
        found = day_words.dated(words)
        if found and (until is None or found.days or (found.weekdays and "week" in words)):
            since, until = _dated_window(found, now)
        drop = drop | (found.used if found else frozenset())
    if events:
        kind = "event"
        drop = drop | EVENT_WORDS | NEWS_WORDS | LATEST
    elif NEWS_WORDS.intersection(words):
        kind = "news"
        since = until = None
        drop = drop | NEWS_WORDS | LATEST
    else:
        named = False
        if "weekend" in words or "tonight" in words:
            kind = "event"
    left = [w for w in dict.fromkeys(words) if w not in drop]
    music = bool(CONCERT_WORDS.intersection(left)) or (
        "music" in left and ("live" in left or kind == "event" or until is not None)
    )
    music = music and kind != "news" and MUSIC_WORDS.issuperset(left)
    if music and "tool" in words:
        # The band. The word is filler everywhere else.
        music, left = False, ["tool", *left]
    if music:
        named = named or until is not None or not GIG_WORDS.issuperset(left)
        kind, left = "event", []
    if named and ALONE.issuperset(left):
        left = []
    # "concert tonight" names its own word, so a notice may answer it too.
    if left and not named:
        kind = None
    return Ask(
        " ".join(left[:MAX_WORDS]),
        kind,
        since,
        until,
        named,
        bool(NEAR_WORDS.intersection(words) or _LISBON.search(" ".join(words))),
        tuple(city for city in CITIES if city in words) or tuple(CITIES),
        music,
        bool(local.BORROWING & local.tool_words(query, match.Index(()))[1]),
    )


# --- ranking ------------------------------------------------------------------


# (lowest, span) of the scores of sure and of other matches.
SURE = (STRONG + 0.02, 0.16)
LOOSE = (0.12, 0.2)


@dataclasses.dataclass
class _Hit:
    row: tuple
    fused: float = 0.0
    strong: bool = False

    @property
    def score(self) -> float:
        """``fused`` is 1 for an item that leads all three legs."""
        low, span = SURE if self.strong else LOOSE
        return low + span * min(self.fused * (RRF_K + 1) / 3, 1.0)


def _singular(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def _same_thing(words: str, title: str) -> bool:
    """Does the query end in the noun a tool's name ends in? "table saw" and
    "Hand saw" do. "saw movie" does not."""
    names = [w.casefold() for w in _WORD.findall(title.partition("(")[0])]
    return bool(names) and _singular(words.split()[-1]) == _singular(names[-1])


# Their titles are everyday words: "Teen Video Games", "Library CLOSED for
# Memorial Day", "Parks & Recreation Advisory Board".
_EVERYDAY = frozenset({"auburn", "lewiston-library"})
_LOCAL_HINTS = frozenset({"library", "offices"})
# Of those titles, the words that most often ask for something to play or buy.
_GAMING = frozenset({"video", "game", "teen"})


def _meant_here(ask: Ask, words: list[str], title: str) -> bool:
    """May a title of ``_EVERYDAY`` answer this query? When the query says the
    whole title, names this area, asks for events or has a word for a public
    meeting, the library or the city's offices. "video games" has none. Of
    "working group", either word alone or both with no subject name none."""
    plain = {_singular(w) for w in words}
    whole = set(words).issuperset(match.query_tokens(title))
    if _GAMING.issuperset(plain) and not (ask.near and whole):
        return False
    if "group" in plain and ("working" not in plain or plain == {"working", "group"}):
        return False
    return (
        ask.near
        or ask.kind == "event"
        or not _LOCAL_HINTS.isdisjoint(words)
        or is_meeting(ask.words)
        or whole
    )


def _keep(words: str, row: tuple) -> bool:
    """Is one row of the full text leg worth showing?"""
    kind, title = row[2], row[3]
    n, every, key, in_title = row[9:13]
    need = n if n <= 2 else COVERAGE * n
    if kind == "news":
        # A word in passing in an excerpt says little. The headline must match.
        every = in_title
    return every >= need or (kind == "tool" and in_title > 0 and _same_thing(words, title))


def _strong(query: str, ask: Ask, rows: list[tuple], until: float | None = None) -> set[int]:
    """The ids of the rows that answer the query itself, by the rules the copy
    in memory follows.

    - A tool: ``local.is_strong_tool``, over its name and description. The job
      words of ``sources/jobs.py`` do not count, so "cutting board" finds saws
      and is not strong.
    - An event or a notice: ``local.is_strong_notice`` over its title. Or the
      query says "events" and names this area, and each word is a sure match
      in the title or the place: "jazz events in Lewiston". An item of
      ``_EVERYDAY`` needs more: see :func:`_meant_here`.
    - News: the same rule over the headline, and the query must say "news" or
      name this area. Two everyday words share a headline too often.
    """
    strong: set[int] = set()
    tools = match.Index(
        match.Entry((row[0], toolbus.Tool(row[3], row[4])), row[4], row[3], ((row[3], match.NAME), (row[5], match.DESCRIPTION)))
        for row in rows
        if row[2] == "tool"
    )
    if len(tools):
        words, filler = local.tool_words(query, tools)
        for hit in tools.search(query, words, until):
            row_id, tool = hit.item
            if local.is_strong_tool(dataclasses.replace(hit, item=tool), words, filler):
                strong.add(row_id)
    others = match.Index(
        match.Entry(row, row[4], row[3], ((row[3], match.NAME), (row[6] if row[2] != "news" else "", match.CATEGORY)))
        for row in rows
        if row[2] != "tool"
    )
    words = match.query_tokens(ask.words)
    for hit in others.search(ask.words, words, until) if len(others) else ():
        if hit.item[2] == "news":
            good = (ask.named or ask.near) and local.is_strong_notice(hit, words)
        else:
            good = local.is_strong_notice(hit, words) or (
                ask.kind == "event"
                and ask.near
                and all(m is not None and m.sure for m in hit.matches)
                and any(local.tells(word) for word in words)
            )
            good = good and (hit.item[1] not in _EVERYDAY or _meant_here(ask, words, hit.item[3]))
        if good and not other_city(ask.cities, _item(hit.item, 0.0)):
            strong.add(hit.item[0])
    return strong


def _item(row: tuple, score: float) -> LocalItem:
    _, source, kind, title, url, text, place, starts_at, ends_at = row[:9]
    if kind == "tool" and not text:
        text = f"Tool to borrow from the {place}."
    if len(text) > SNIPPET_CHARS:
        text = text[: SNIPPET_CHARS - 3].rpartition(" ")[0] + "..."
    return LocalItem(source, kind, title, url, text, place or None, starts_at, ends_at, round(score, 4))


@contextlib.contextmanager
def bounded(pool: t.Any, seconds: float) -> t.Iterator[t.Any]:
    """A connection in a transaction that this process leaves within
    ``seconds``, whatever the server does. The server gets a slightly shorter
    limit for each statement."""
    end = time.monotonic() + seconds
    with pool.connection(timeout=seconds) as conn:
        left = max(end - time.monotonic(), MIN_LEG_SECONDS)
        # A descriptor of its own: shutting it down ends the connection under
        # it, and it cannot be closed and reused by another thread.
        sock = socket.socket(fileno=os.dup(conn.fileno()))
        watchdog = _Watchdog(left)
        try:
            watchdog.watch(sock)
            with conn.transaction():
                limit = max(left - SERVER_MARGIN, MIN_LEG_SECONDS)
                conn.execute("SELECT set_config('statement_timeout', %s, true)", (f"{int(limit * 1000)}ms",))
                yield conn
        finally:
            late = watchdog.stop()
            sock.close()
            if late:
                # Never back to the pool as a good one.
                conn.close()


class LocalIndex:
    def __init__(
        self,
        pool: t.Any,
        embedder: EmbedClient | None = None,
        space: str = _config.EMBED_MODEL,
        vectors: t.Callable[[], VectorCache | None] = lambda: None,
        near_distance: float = NEAR_DISTANCE,
        clock: t.Callable[[], float] = time.monotonic,
        now: t.Callable[[], dt.datetime] = lambda: dt.datetime.now(when.UTC),
    ):
        self.pool = pool
        self.embedder = embedder
        self.space = space
        self.near_distance = near_distance
        self._vectors = vectors
        self._clock = clock
        self._now = now
        self._trgm: bool | None = None
        self._trgm_at = 0.0
        self._off_until = 0.0
        # Failures in a row, and when the last of them was seen.
        self._failures = 0
        self._failed_at = float("-inf")
        self._lock = threading.Lock()
        # The embed client itself refuses a call past its in-flight cap.
        self._embeds = concurrent.futures.ThreadPoolExecutor(2, thread_name_prefix="xoxd-local-embed")

    def _run(self, sql: str, params: dict[str, t.Any], deadline: float) -> list[tuple] | None:
        """The rows of one leg inside the deadline, or None on any failure."""
        started = self._clock()
        left = deadline - started
        if left < MIN_LEG_SECONDS or started < self._off_until:
            return None
        try:
            with bounded(self.pool, left) as conn:
                if sql == TYPO_SQL:
                    conn.execute(
                        "SELECT set_config('pg_trgm.strict_word_similarity_threshold', %s, true)", (str(TYPO_FLOOR),)
                    )
                rows = conn.execute(sql, params).fetchall()
            self._failures = 0
            return rows
        except Exception as exc:  # pylint: disable=broad-except
            name = exc.__class__.__name__
            if sql == TYPO_SQL and name.startswith("Undefined"):
                # Installed, but not where this role looks for functions.
                self._trgm, self._trgm_at = False, self._clock()
            elif name == "QueryCanceled":
                self._failures = 0  # slow, and the server itself said so
            elif name.startswith("Undefined"):
                self._rest(ERROR_PAUSE, name)  # no table yet
            elif left >= POOL_SECONDS:  # a shorter wait says nothing
                self._failed(started, name)
            return None

    def _failed(self, started: float, name: str) -> None:
        """Count one failure of a leg that began at ``started``. Legs that were
        under way together fail together, and that is one failure: a single
        stall must not take the events and the news off every page."""
        with self._lock:
            if started < self._failed_at:
                return
            self._failures += 1
            self._failed_at = self._clock()
            failures = self._failures
        if failures > 1:
            # No database, or one that says nothing: do not ask, and do not
            # wait, on every search.
            self._rest(min(FIRST_PAUSE * 2 ** min(failures - 2, 10), ERROR_PAUSE), name)

    def _rest(self, seconds: float, name: str) -> None:
        self._off_until = self._clock() + seconds
        log.warning("local index off for %.0f seconds: %s", seconds, name)

    def _has_trgm(self, deadline: float) -> bool:
        if self._trgm or (self._trgm is False and self._clock() - self._trgm_at < TRGM_RECHECK):
            return bool(self._trgm)
        rows = self._run(TRGM_SQL, {}, deadline)
        if rows is None:
            return False
        if not rows and self._trgm is None:
            log.warning("pg_trgm is not installed: local search runs without typing-mistake matching")
        self._trgm, self._trgm_at = bool(rows), self._clock()
        return self._trgm

    def _embed(self, query: str) -> list[float] | None:
        vectors = self._vectors()
        vec = vectors.get(query) if vectors is not None else None
        if vec is None and self.embedder is not None:
            vec = self.embedder.embed(query)
            if vec is not None and vectors is not None:
                vectors.put(query, vec)
        return vec

    def _vector(self, query: str, deadline: float) -> list[float] | None:
        left = deadline - self._clock() - NEAR_SQL_MARGIN
        if self.embedder is None or left <= 0 or self._clock() < self._off_until:
            return None
        call = self._embeds.submit(self._embed, query)
        try:
            return call.result(left)
        except Exception as exc:  # pylint: disable=broad-except
            # Late: a call that runs ends on its own thread under its own
            # timeout, and one that still waits is dropped.
            call.cancel()
            log.debug("local neighbours skipped: %s", exc.__class__.__name__)
            return None

    def items(self, query: str, limit: int, deadline_s: float) -> list[LocalItem]:
        deadline = self._clock() + deadline_s
        ask = read_query(query, self._now())
        params = {"q": ask.words, "kind": ask.kind, "since": ask.since, "until": ask.until, "after": None}
        if limit < 1:
            return []
        if not ask.words:
            return self._listing(ask, params, limit, deadline)
        found = self._matches(query, ask, params, limit, deadline)
        if not found and ask.until is not None:
            # Nothing on those days: the next ones, and none of them strong.
            later = self._matches(query, ask, {**params, "since": None, "until": None}, limit, deadline)
            found = [dataclasses.replace(item, score=min(item.score, sum(LOOSE))) for item in later]
        return found

    def _matches(
        self, query: str, ask: Ask, params: dict[str, t.Any], limit: int, deadline: float
    ) -> list[LocalItem]:
        hits: dict[int, _Hit] = {}

        def add(rows: t.Iterable[tuple]) -> None:
            for rank, row in enumerate(rows, 1):
                hits.setdefault(row[0], _Hit(row)).fused += 1.0 / (RRF_K + rank)

        add([row for row in self._run(WORDS_SQL, params, deadline) or [] if _keep(ask.words, row)])
        # Three letters share trigrams with half the dictionary.
        if len(ask.words) >= 4 and self._has_trgm(deadline):
            add(self._run(TYPO_SQL, {**params, "longest": max(ask.words.split(), key=len)}, deadline) or [])
        rules = max(min(local.MATCH_SECONDS, deadline - self._clock()), MIN_LEG_SECONDS)
        for row_id in _strong(query, ask, [hit.row for hit in hits.values()], time.monotonic() + rules):
            hits[row_id].strong = True
        if (ask.kind or ask.near or ask.borrow) and not any(h.strong for h in hits.values()):
            vec = self._vector(normalize_query(query), deadline)
            if vec is not None:
                near = {**params, "vec": vector_literal(vec), "model": self.space}
                rows = self._run(NEAR_SQL, near, deadline) or []
                add([row for row in rows if row[9] <= self.near_distance])
        meeting = is_meeting(ask.words)
        for hit in hits.values():
            _, _, kind, title = hit.row[:4]
            if kind == "event" and not meeting and _IS_MEETING.search(title):
                # After every public event: the last of 40 in one leg keeps
                # 0.2 of the most a hit can have.
                hit.fused *= 0.15
            elif kind == "news" and not _IS_NEAR.search(title):
                hit.fused *= 0.5
            if other_city(ask.cities, _item(hit.row, 0.0)):
                hit.fused *= 0.15
        ranked = sorted(hits.values(), key=lambda h: (-h.score, h.row[0]))
        # Closings answer by date, the first one on top.
        at = [n for n, h in enumerate(ranked) if h.strong and h.row[2] == "notice" and h.row[7] and is_closure(h.row[3])]
        scores = [h.score for h in ranked]
        for n, hit in zip(at, sorted((ranked[n] for n in at), key=lambda h: h.row[7])):
            ranked[n] = hit
        return [_item(h.row, score) for h, score in zip(ranked[:limit], scores)]

    def cached_vector(self, key: str, deadline_s: float) -> list[float] | None:
        """The vector stored in the cache row ``key``, of this space only."""
        rows = self._run(CACHED_VECTOR_SQL, {"key": key, "model": self.space}, self._clock() + deadline_s)
        return json.loads(rows[0][0]) if rows else None

    def _listing(self, ask: Ask, params: dict[str, t.Any], limit: int, deadline: float) -> list[LocalItem]:
        if ask.kind is None:
            return []
        params = {
            **params,
            "limit": limit,
            "music": MUSIC_TITLE if ask.music else None,
            "city": "|".join(CITIES[city] for city in ask.cities),
            "cities": "|".join(CITIES.values()),
            "nearby": NEARBY,
        }
        rows = self._run(LIST_SQL, params, deadline) or []
        # "the weekend" and "tonight" alone may mean a song or a show.
        low, span = SURE if ask.named else LOOSE
        if ask.kind == "news":
            rows.sort(key=lambda row: row[9], reverse=True)
            rows.sort(key=lambda row: row[11])
            return [_item(row, low + span * (1 - at / len(rows))) for at, row in enumerate(rows)]

        def in_order(some: list[tuple]) -> list[tuple]:
            return sorted(some, key=lambda row: (row[11], row[10], row[7]))

        sure = in_order([row for row in rows if not row[11]])
        rest = in_order([row for row in rows if row[11]])
        if ask.until is not None and (not sure or len(rows) < limit):
            # The next ones, each with its date. They follow those days, or
            # today when there is nothing on them.
            later = self._run(LIST_SQL, {**params, "since": None, "until": None, "after": ask.until if sure else None}, deadline)
            listed = {(row[1], row[3]) for row in rows}
            rest = in_order([*(row for row in later or [] if (row[1], row[3]) not in listed), *rest])
        low_rest, span_rest = LOOSE
        out = [_item(row, low + span * (1 - at / len(sure))) for at, row in enumerate(sure)]
        out += [_item(row, low_rest + span_rest * (1 - at / len(rest))) for at, row in enumerate(rest)]
        return out[:limit]


# --- the process's index ------------------------------------------------------

_LOCK = threading.Lock()
_INDEX: LocalIndex | None = None


def near_distance(env: t.Mapping[str, str] | None = None) -> float:
    """``XOXD_LOCAL_NEAR_DISTANCE``: the cosine distance past which a
    neighbour is not shown."""
    value = _config._float(os.environ if env is None else env, "XOXD_LOCAL_NEAR_DISTANCE", NEAR_DISTANCE)
    if not 0.0 < value < 1.0:
        raise ValueError("XOXD_LOCAL_NEAR_DISTANCE must be a cosine distance between 0 and 1")
    return value


def _index() -> LocalIndex | None:
    global _INDEX  # pylint: disable=global-statement
    from . import runtime  # pylint: disable=import-outside-toplevel

    pool = runtime.pool()
    if pool is None:
        return None

    def vectors() -> VectorCache | None:
        cache = runtime.result_cache()
        return cache.vectors if cache is not None else None

    with _LOCK:
        if _INDEX is None or _INDEX.pool is not pool:
            _INDEX = LocalIndex(pool, runtime.embedder(), runtime.config().embed_space, vectors, near_distance())
        return _INDEX


def stored_items(query: str, lang: str, limit: int, deadline_s: float) -> list[LocalItem]:
    """The provider over ``local_docs``. Empty without a database. ``lang`` is
    not used: the stored text is English and the neighbours cross languages."""
    index = _index()
    return [] if index is None else index.items(query, limit, deadline_s)


def near_tools(vec: t.Sequence[float] | None, key: str | None, deadline_s: float) -> list[LocalItem]:
    """The listed tools of the kind whose example searches are nearest to
    ``vec``, or to the vector of the cache row ``key``, and none when that is
    near a dangerous search of ``tool_dangers.py``. It never asks the
    embedder, and none is strong. Empty while ``XOXD_LOCAL_TOOL_NEAR`` is off
    and when the time is up."""
    from . import runtime  # pylint: disable=import-outside-toplevel

    cfg = runtime.config()
    if not cfg.local_tool_near:
        return []
    until = time.monotonic() + deadline_s
    if vec is None and key is not None:
        index = _index()
        vec = index.cached_vector(key, deadline_s) if index is not None else None
    tools = local.listed_tools() if vec is not None else []
    if not tools:
        return []
    danger = tool_dangers.load(cfg.embed_space).near(vec, until)
    if danger is None or tool_dangers.near_danger(danger):
        return []
    near = tool_examples.load(cfg.embed_space).near(vec, until)
    if near is None:
        return []
    names = [tool.title for tool in tools]
    numbers = (cfg.local_tool_floor, cfg.local_tool_gap)
    shown = tool_examples.chosen(near, names, *numbers, cfg.local_tool_langs, cfg.local_tool_kinds)
    return [tools[at] for at in shown]


# --- the status ---------------------------------------------------------------

STATUS_PATH = "/local/status.json"
STATUS_SECONDS = 1.0


def status_reply() -> tuple[int, bytes, dict[str, str]]:
    """Status code, JSON body and headers of ``STATUS_PATH``: when each source
    last answered. 503 when the state cannot be read. It names public sources
    and holds no query, address or setting."""
    from . import ingest, runtime  # pylint: disable=import-outside-toplevel

    headers = {"Cache-Control": "public, max-age=60", "X-Content-Type-Options": "nosniff"}
    try:
        with bounded(runtime.pool(), STATUS_SECONDS) as conn:
            reply = ingest.status(conn, dt.datetime.now(when.UTC))
    except Exception as exc:  # pylint: disable=broad-except
        log.warning("local status not read: %s", exc.__class__.__name__)
        return 503, b'{"ok": false, "error": "the local index cannot be read"}', {**headers, "Cache-Control": "no-store"}
    return 200, json.dumps(reply).encode(), headers
