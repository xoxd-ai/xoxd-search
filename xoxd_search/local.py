# SPDX-License-Identifier: AGPL-3.0-or-later
"""One lookup over what this service knows about Lewiston-Auburn (TIN-8889).

:func:`lookup` is the one interface. Its providers are the names in
``PROVIDERS``. The first, :func:`memory_items`, answers from memory: the tools
and notices of the Great Falls Tool Bus (``toolbus.py``) and the pages of its
public site (``gftb.py``). A provider with a store of its own lives in its own
file and adds one line to ``PROVIDERS``.

A provider is ``f(query, lang, limit, deadline_s) -> list[LocalItem]``. It
returns within ``deadline_s`` seconds: ``lookup`` runs providers in turn on
the caller's thread and cannot cut one short. One that raises gives nothing
and never stops the others. One that could not finish raises
:class:`Incomplete` with what it did find.

``score`` runs from 0 to 1 and means the same for every provider. At
``STRONG`` or above, the item answers the query itself. Below it the item only
shares words with the query, and a general search should not lead with it.

Nothing here logs or stores a query. It imports nothing from ``searx``.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import functools
import importlib
import logging
import re
import time
import typing as t

from . import gftb, match, toolbus, zone
from .sources import jobs, named
from .sources.trouble import in_trouble

log = logging.getLogger("xoxd_search.local")
log.setLevel(logging.INFO)

Kind = t.Literal["tool", "event", "business", "news", "page", "notice"]

STRONG = 0.6
# The score of a tool found by its job, its other name or its meaning.
ABLE = 0.45
# The score of a tool asked for by its whole name among other words.
NAMED = 0.8
MAX_QUERY_CHARS = 200
MAX_LIMIT = 50
# The most the matcher may take for one search.
MATCH_SECONDS = 0.1
# The part of a deadline no provider gets. The caller stops waiting at the
# deadline, and an answer that comes with it is lost, the tools included.
KEPT_BACK = 0.2
# The part of the time left that one provider may take while another waits.
SHARE = 0.6


@dataclasses.dataclass(frozen=True)
class LocalItem:
    """One result. Every text is plain text, never markup."""

    # Who published it: "toolbus" here.
    source: str
    kind: Kind
    title: str
    url: str
    snippet: str = ""
    place: str | None = None
    # With a time zone, or None.
    starts_at: dt.datetime | None = None
    ends_at: dt.datetime | None = None
    score: float = 0.0


@dataclasses.dataclass(frozen=True)
class LocalAnswer:
    """``items`` best first. ``strong``: at least one is at ``STRONG`` or above."""

    items: list[LocalItem] = dataclasses.field(default_factory=list)
    strong: bool = False
    # The providers that failed, could not finish or had no time left. With
    # any here, an empty ``items`` does not mean that there is nothing.
    missed: tuple[str, ...] = ()


class Incomplete(Exception):
    """A provider's lookup failed in part or whole. ``items`` is what it has."""

    def __init__(self, items: list[LocalItem]):
        super().__init__("the lookup is incomplete")
        self.items = items


Provider = t.Callable[[str, str, int, float], list[LocalItem]]

# "module:function" names, asked in this order. Each loads at the first lookup.
# What is in memory comes first: nothing after it can take its time.
PROVIDERS: list[str] = [
    "xoxd_search.local:memory_items",
    "xoxd_search.links:link_items",
    "xoxd_search.local_index:stored_items",
]


@functools.cache
def _load(name: str) -> Provider:
    module, _, attr = name.partition(":")
    return getattr(importlib.import_module(module), attr)


def start() -> None:
    """Start the refresh threads of the in-memory provider, once a process."""
    gftb.INDEX.start()
    toolbus.FEEDS.start()


def lookup(query: str, lang: str = "en", limit: int = 5, deadline_s: float = 0.2) -> LocalAnswer:
    """What the providers know about ``query``, each address once, best first.
    It never raises. A provider gets ``SHARE`` of the time that is left when its
    turn comes, the last one all of it, and ``KEPT_BACK`` stays over. ``lang``
    is the visitor's language tag, a hint for a provider."""
    text = " ".join((query or "").split())[:MAX_QUERY_CHARS]
    limit = min(limit, MAX_LIMIT)
    if not text or limit < 1:
        return LocalAnswer()
    end = time.monotonic() + deadline_s * (1 - KEPT_BACK)
    best: dict[str, LocalItem] = {}
    missed: list[str] = []
    for at, name in enumerate(PROVIDERS):
        share = (end - time.monotonic()) * (SHARE if at + 1 < len(PROVIDERS) else 1)
        if share <= 0:
            missed += PROVIDERS[at:]
            break
        found: list[LocalItem] = []
        try:
            found = list(_load(name)(text, lang, limit, share))
        except Incomplete as exc:
            found = exc.items
            missed.append(name)
        except Exception as exc:  # pylint: disable=broad-except
            missed.append(name)
            log.warning("local provider %s gave no answer: %s", name, type(exc).__name__)
        for item in found:
            if item.url not in best or item.score > best[item.url].score:
                best[item.url] = item
    items = sorted(best.values(), key=lambda item: -item.score)[:limit]
    return LocalAnswer(items, any(item.score >= STRONG for item in items), tuple(missed))


# --- the in-memory provider ---------------------------------------------------

SOURCE = "toolbus"
CLUB = "Great Falls Tool Bus"


def _stems(text: str) -> frozenset[str]:
    return frozenset(match.singular(word) for word in text.split())


# Words that ask to borrow. They say nothing about which tool.
LENDING = _stems("borrow borrowing borrowed lend lending lender loan loaner loaning rent renting rental tool toolbus")
# Words around the tool's name. Dropped with the joining words of match.py.
FILLER = (
    LENDING
    | match.JOINING_WORDS
    | _stems("i me we you us is are be do does can could would any some there it this that please")
    | _stems("need want get find have use using look looking search where what which who how free")
    | _stems("near nearby nearest here local locally around close by at from library bus")
    | _stems("lewiston auburn maine la great falls")
)
# Of those, the ones that ask for a loan outright, and the ones that say where.
ASKING = LENDING - _stems("tool toolbus")
PLACES = _stems("near nearby nearest library lewiston auburn maine")
# Of ASKING, the ones that mean no shop and no bank. "swing rental" and "pot
# loan" ask somebody else.
BORROWING = ASKING - _stems("rent renting rental loan")
# Words of tool names that mean much else alone. "router" is as often a box for
# the internet, and "hand", "dry" and "metal" name no tool.
GENERAL = _stems(
    "back bag bar base battery bit block board box brush cable camera car card carrier case chain chair clock"
    " compass control cover cutter dry fan file fire frame game garden gas guard hand heat heater home hook iron"
    " jack key kit lamp level light line lock machine mat metal meter mixer monitor mouse pack pad paper picture"
    " piece pipe plane plate play pot power press printer projector pump punch rack roller router rule saddle scale"
    " screen set sheet speaker spring square stand staple steel stick supply switch table tank tap tape test timer"
    " tower track trap tree trimmer vacuum washer water wheel wire wood"
)
# A slip in one of these, such as "borow", is still that word. The list is
# short: "blender" is one letter from "lender".
_MISSPELT = ("borrow", "borrowing", "library", "lewiston", "auburn", "nearby")
_CLUB_NAMED = re.compile(r"\b(?:tool ?bus|tool library|lending library|gftb)\b")


def _is_slip(token: str, word: str) -> bool:
    return match.edit_distance(token, word, 1) == 1 and match.is_sure(token, word, match.FUZZY_ONE)


def tool_words(query: str, known: match.Index) -> tuple[list[str], set[str]]:
    """The words that name a tool, and the filler the query held. Misspelled
    filler is filler too, unless a tool carries that word."""
    words: list[str] = []
    filler: set[str] = set()
    for token in dict.fromkeys(match.tokenize(match.cap_query(query))):
        said = token if token in FILLER else None
        if said is None and len(token) >= 5 and token not in known:
            said = next((w for w in _MISSPELT if _is_slip(token, w)), None)
        if said is None:
            words.append(token)
        else:
            filler.add(said)
    return words, filler


def _surely(word: str, token: str) -> bool:
    return match.is_sure(word, token, match.token_match(word, token))


def _says(word: str, last: str) -> bool:
    """Whether ``word`` is the last word of a name. The start of a longer word
    is not the word, as "snow" of "snowshoes". One letter short is a slip:
    "dril"."""
    return _surely(word, last) and not (last.startswith(word) and len(last) > len(word) + 1)


def tells(token: str) -> bool:
    """False for a word too general to say which tool, and for a number."""
    return token not in GENERAL and token not in FILLER and not token.isdigit()


def is_strong_tool(hit: match.Hit[toolbus.Tool], words: list[str], filler: set[str]) -> bool:
    """True when the query asks for this tool and not for something else that
    shares its words.

    - The tool's own name is always strong, its numbers aside.
    - Every word must be a sure match, and at least one of them in the name.
      What a tool is for ("Bike and car") and its description do not carry a
      query alone, or "rent a car" would give a pump.
    - A query that asks to borrow needs no more than that, but it must name
      the tool: with the word that says what it is, a slip allowed, or with
      another telling word of its name as it is written. "level" and not the
      "car" of a jack, "dewalt" and not "cord" for "cordless".
    - Any other, "rent" and "loan" included, must match the name alone, with
      a word that tells the tool from other things. One word alone must be the
      one that says what the tool is: "drill" and not "cordless".
    - With "tool", a category by its own name is strong: "power tools".
    """
    name = named.words_of(hit.item.name)
    if words == name or words == [word for word in name if not word.isdigit()]:
        return True
    if "tool" in filler and [*words, "tool"] == match.tokenize(hit.item.category):
        return True
    if not all(m is not None and m.sure for m in hit.matches) or not any(m.sure_name for m in hit.matches):
        return False
    last = name[-1] if name else ""
    if filler & BORROWING:
        return any(_says(word, last) or (tells(word) and word in name) for word in words)
    if not all(m.sure_name for m in hit.matches):
        return False
    if len(words) == 1 and "tool" not in filler:
        return tells(last) and _says(words[0], last)
    return any(tells(token) and _surely(word, token) for word in words for token in name)


def is_strong_notice(hit: match.Hit[t.Any], words: list[str]) -> bool:
    """True for two words or more, each a sure match in the title, and one of
    them in the title as typed that is more than a general word."""
    return (
        len(words) > 1
        and all(m is not None and m.sure_name for m in hit.matches)
        and any(m and w != "help" and tells(w) and m.score >= match.NAME for w, m in zip(words, hit.matches))
    )


def _cut(text: str) -> str:
    most = gftb.SNIPPET_CHARS
    return text if len(text) <= most else text[: most - 3].rstrip() + "..."


def _line(*parts: str) -> str:
    return _cut(" ".join(p if p.endswith((".", "!", "?")) else p + "." for p in parts if p))


def _tools(query: str, feeds: toolbus.Feeds, now: float, until: float) -> list[LocalItem]:
    if not len(feeds.tools):
        return []
    words, filler = tool_words(query, feeds.tools)
    if not words:
        if not filler & LENDING:
            return []
        # "borrow a tool", "tool library": the whole list answers. "free
        # tools" and "what is a tool" ask for something else.
        asked = bool(_CLUB_NAMED.search(match.normalize(query)) or ("tool" in filler and filler & (ASKING | PLACES)))
        count = len(feeds.tools)
        snippet = f"{count} tool{'' if count == 1 else 's'} on the {CLUB} Tools page."
        return [LocalItem(SOURCE, "tool", "Tools to borrow", toolbus.TOOLS_PAGE, snippet, score=0.75 if asked else 0.55)]
    out = []
    top = 4.0 * len(words) + match.NAME_EXACT_BONUS
    for at, hit in enumerate(feeds.tools.search(query, words, until)):
        # Best first, so what the time runs out on is the tail.
        if at >= MAX_LIMIT and time.monotonic() >= until:
            break
        # With a word left over, a loose match of the rest is chance.
        if None in hit.matches and not any(m and m.sure_name for m in hit.matches):
            continue
        part = min(hit.score / top, 1.0)
        tool = hit.item
        out.append(
            LocalItem(
                SOURCE,
                "tool",
                tool.name,
                tool.url,
                _line(f"Tool to borrow from the {CLUB}", feeds.availability(tool, now), tool.category, tool.description),
                score=0.8 + 0.2 * part if is_strong_tool(hit, words, filler) else 0.2 + 0.2 * part,
            )
        )
    return out


def _able_tool(tool: toolbus.Tool, feeds: toolbus.Feeds, now: float) -> LocalItem:
    """A tool that fits the search though nobody named it, so never strong."""
    line = _line(f"Tool to borrow from the {CLUB}", feeds.availability(tool, now), tool.category, tool.description)
    return LocalItem(SOURCE, "tool", tool.name, tool.url, line, score=ABLE)


def listed_tools() -> list[LocalItem]:
    """A card of each listed tool in the order of the feed. Empty while no
    list is read."""
    feeds = toolbus.FEEDS.current
    now = time.time()
    return [_able_tool(entry.item, feeds, now) for entry in feeds.tools.entries]


def _job_tools(query: str, feeds: toolbus.Feeds, now: float) -> list[LocalItem]:
    """The tools for the job a query is about, "cut plywood", or that it asks
    for by another name, "power saw", by the table of ``sources/jobs.py``. None
    of these is strong. One that is asked for by its whole listed name is:
    "knee pads for gardening". The caller has closed it for a person in trouble."""
    said = jobs.Query(query, trouble=False)
    out = []
    for entry in feeds.tools.entries:
        if said.names(entry.item.name):
            out.append(dataclasses.replace(_able_tool(entry.item, feeds, now), score=NAMED))
        elif said.finds(entry.item.name):
            out.append(_able_tool(entry.item, feeds, now))
    return out


def _clock(at: dt.datetime) -> str:
    return f"{at.hour % 12 or 12}:{at.minute:02d} {'AM' if at.hour < 12 else 'PM'}"


def _day(at: dt.datetime, now: dt.datetime) -> str:
    return f"{at:%A, %B} {at.day}" + (f", {at.year}" if zone.names_year(at, now) else "")


def _when(notice: toolbus.Notice, now: float) -> str:
    """An event's day and time on the club's clock, in words."""
    if notice.starts_at is None:
        return ""
    today = dt.datetime.fromtimestamp(now, dt.timezone.utc)
    start = notice.starts_at.astimezone(toolbus.ZONE)
    text = f"{_day(start, today)}, {_clock(start)}"
    if notice.ends_at is None or notice.ends_at <= notice.starts_at:
        return text
    end = notice.ends_at.astimezone(toolbus.ZONE)
    day = "" if end.date() == start.date() else f"{_day(end, today)}, "
    return f"{text} to {day}{_clock(end)}"


def _notices(query: str, feeds: toolbus.Feeds, now: float, until: float) -> list[LocalItem]:
    """Notices that hold every word of the query."""
    words = match.query_tokens(query)
    top = 4.0 * len(words) + match.NAME_EXACT_BONUS
    out = []
    for hit in feeds.notices.search(query, words, until):
        notice = hit.item
        if None in hit.matches or not all(m.sure for m in hit.matches) or not toolbus.is_current(notice, now):
            continue
        strong = is_strong_notice(hit, words)
        out.append(
            LocalItem(
                SOURCE,
                "event" if notice.is_event else "notice",
                notice.title,
                notice.url,
                _line(
                    f"{'Event' if notice.is_event else 'Notice'} from the {CLUB}",
                    _when(notice, now),
                    notice.place,
                    notice.body,
                ),
                notice.place or None,
                notice.starts_at,
                notice.ends_at,
                (0.7 if strong else 0.1) + 0.05 * min(hit.score / top, 1.0),
            )
        )
    return out


def _pages(query: str, index: gftb.Index | None, limit: int) -> list[LocalItem]:
    """Pages of the public site, in that index's own order. Strong only when
    the query names the club: its pages use many everyday words."""
    first = 0.65 if _CLUB_NAMED.search(match.normalize(query)) else 0.5
    return [
        LocalItem(SOURCE, "page", page["title"], page["url"], page["content"], score=first - 0.04 * at / limit)
        for at, page in enumerate(gftb.search(index, query, limit))
        if gftb.refusal(page["url"]) is None
    ]


def _lists_tools(url: str) -> bool:
    return f"{url.split('?')[0].rstrip('/')}/".startswith(toolbus.TOOLS_PAGE + "/")


def club_items(
    query: str,
    limit: int,
    index: gftb.Index | None,
    feeds: toolbus.Feeds,
    now: float | None = None,
    deadline_s: float = 2 * MATCH_SECONDS,
) -> list[LocalItem]:
    """Tools, notices and pages that match, best first: sure matches, then
    pages, then tools and notices that share some words. The matcher stops
    after ``MATCH_SECONDS``, or 0.8 of ``deadline_s`` if that is less, and
    the words it has read by then count. A person who is hurt, stuck or
    without a home gets no tool and no page that lists them."""
    now = time.time() if now is None else now
    until = time.monotonic() + min(MATCH_SECONDS, 0.8 * deadline_s)
    # Notices first: they are few, and a long tool list cannot starve them.
    found = _notices(query, feeds, now, until) + _tools(query, feeds, now, until) + _pages(query, index, limit)
    if in_trouble(query):
        found = [item for item in found if item.kind != "tool" and not _lists_tools(item.url)]
        return sorted(found, key=lambda item: -item.score)[:limit]
    # A tool that also shares a word, as "power saw" and "Circular Saw" do,
    # keeps the better of its two scores.
    able = {item.url: item for item in _job_tools(query, feeds, now)}
    found = [item for item in found if item.url not in able or item.score > able[item.url].score]
    listed = {item.url for item in found}
    found += [item for url, item in able.items() if url not in listed]
    found = [item for item in found if item.kind == "page" or toolbus.is_public_link(item.url)]
    return sorted(found, key=lambda item: -item.score)[:limit]


def memory_items(query: str, lang: str, limit: int, deadline_s: float) -> list[LocalItem]:
    """The provider over this process's memory. It waits on nothing. The feeds
    and the site are in English, so ``lang`` changes nothing."""
    return club_items(query, limit, gftb.INDEX.index, toolbus.FEEDS.current, deadline_s=deadline_s)
