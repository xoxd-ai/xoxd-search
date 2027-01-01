# SPDX-License-Identifier: AGPL-3.0-or-later
"""The local block and the slim strip on a result page (TIN-8889).

``Near you in Lewiston-Auburn`` sits above the web results when a local item
is a strong match. Any other search gets one slim strip with the next local
events and a link to borrow tools. Jess, January 1 2027: "Small local strip".

The items come from ``xoxd_search.local.lookup(query, lang, limit, deadline_s)``,
which answers ``LocalAnswer(items, strong)``. This module holds no source. It
asks on a small pool of its own, waits ``Config.local_timeout`` seconds in all
and shows nothing when the answer is late or the lookup raises. A lookup that
hangs holds one pool place, and a search that finds none free does not ask.
The typeahead has places of its own, so typing never takes those of a page.

``searx/plugins/xoxd_local.py`` calls ``build`` after the search and its
cache work. Nothing here touches the result container, so no local item is
ever stored with the web results. The page needs no script.

Every string that is not English is a model draft: ``REVIEW`` marks it.
It imports nothing from ``searx``.
"""

from __future__ import annotations

import concurrent.futures
import datetime as dt
import logging
import threading
import time
import typing as t
from urllib.parse import urlsplit

from . import local_index, zone
from . import place as places
from .place import Place
from .sources import jobs
from .sources.trouble import in_trouble
from .sources.unsafe import unsafe
from .stage import LOCALES, page_code

log = logging.getLogger("xoxd_search.local_block")

PLUGIN_ID = "xoxd_local"
LIMIT = 4  # items in the block
EACH = 2  # of one source in a month
STRIP_EVENTS = 2
ASK = 10  # items asked for, before ended events and bad links drop out
TITLE_MAX = 110
STRIP_TITLE_MAX = 56  # in the strip, where it wraps
SNIPPET_MAX = 160
WORKERS = 4
# The strip's events are the same for every search, so each process keeps
# them for this long. After a failure it waits before it asks again.
STRIP_TTL = 300.0
STRIP_RETRY = 30.0
# Redirects to the club's public tool pages.
TOOLS_URL = "https://greatfallstoolbus.org/tools"
# The score from which an item answers the query itself (``local.STRONG``). A
# strong answer can also carry weaker items, and the block leaves those out.
FLOOR = 0.6
KINDS = ("tool", "event", "business", "news", "page", "notice")
Lookup = t.Callable[[str, str, int, float], t.Any]
# The tools nearest in meaning within so many seconds: ``local_index.near_tools``.
Near = t.Callable[[float], t.Sequence[t.Any]]
# The part of the time left that they may take. The strip gets the rest.
NEAR_SHARE = 0.6
# The time, the language, whether to leave out the hour and whether to give the year.
DateText = t.Callable[[dt.datetime, str, bool, bool], str]

REVIEW = {"en": "drafted for TIN-8889", **{code: "needs native review" for code in ("so", "fr", "pt", "ar", "es")}}
STRINGS: dict[str, dict[str, str]] = {
    "title": {
        "en": "Near you in Lewiston-Auburn",
        "so": "Agagaarkaaga Lewiston-Auburn",
        "fr": "Près de chez vous à Lewiston-Auburn",
        "pt": "Perto de si em Lewiston-Auburn",
        "ar": "بالقرب منك في لويستون-أوبورن",
        "es": "Cerca de ti en Lewiston-Auburn",
    },
    # Over the tools for a job somebody asked about, such as "cut plywood".
    "help": {
        "en": "Tools that may help",
        "so": "Qalab ku caawin kara",
        "fr": "Des outils qui peuvent aider",
        "pt": "Ferramentas que podem ajudar",
        "ar": "أدوات قد تساعد",
        "es": "Herramientas que pueden ayudar",
    },
    # Over the next events, when none is listed for the days of the query.
    "later": {
        "en": "Nothing is listed for those days. The next events:",
        "so": "Waxba looma qorin maalmahaas. Dhacdooyinka xiga:",
        "fr": "Rien n'est annoncé pour ces jours-là. Les prochains événements :",
        "pt": "Não há nada anunciado para esses dias. Os próximos eventos:",
        "ar": "لا يوجد شيء مدرج لتلك الأيام. الفعاليات القادمة:",
        "es": "No hay nada anunciado para esos días. Los próximos eventos:",
    },
    "later_day": {
        "en": "Nothing is listed for that day. The next events:",
        "so": "Waxba looma qorin maalintaas. Dhacdooyinka xiga:",
        "fr": "Rien n'est annoncé pour ce jour-là. Les prochains événements :",
        "pt": "Não há nada anunciado para esse dia. Os próximos eventos:",
        "ar": "لا يوجد شيء مدرج لذلك اليوم. الفعاليات القادمة:",
        "es": "No hay nada anunciado para ese día. Los próximos eventos:",
    },
    # Over the next events, below those of the days of the query, or when the
    # query asked for one sort of event or one city.
    "next": {
        "en": "The next events:",
        "so": "Dhacdooyinka xiga:",
        "fr": "Les prochains événements :",
        "pt": "Os próximos eventos:",
        "ar": "الفعاليات القادمة:",
        "es": "Los próximos eventos:",
    },
    "strip": {
        "en": "In Lewiston-Auburn",
        "so": "Lewiston-Auburn gudaheeda",
        "fr": "À Lewiston-Auburn",
        "pt": "Em Lewiston-Auburn",
        "ar": "في لويستون-أوبورن",
        "es": "En Lewiston-Auburn",
    },
    "tools": {
        "en": "Borrow tools",
        "so": "Amaaho qalab",
        "fr": "Emprunter des outils",
        "pt": "Pedir ferramentas emprestadas",
        "ar": "استعارة أدوات",
        "es": "Pedir herramientas prestadas",
    },
    "note": {
        "en": "Showing results for Lewiston-Auburn, Maine.",
        "so": "Waxaa la muujinayaa natiijooyinka Lewiston-Auburn, Maine.",
        "fr": "Résultats pour Lewiston-Auburn, Maine.",
        "pt": "Resultados para Lewiston-Auburn, Maine.",
        "ar": "نتائج لويستون-أوبورن، مين.",
        "es": "Resultados para Lewiston-Auburn, Maine.",
    },
    "angeles": {
        "en": "Search Los Angeles instead",
        "so": "Taas beddelkeeda ka raadi Los Angeles",
        "fr": "Chercher plutôt à Los Angeles",
        "pt": "Pesquisar antes em Los Angeles",
        "ar": "ابحث في لوس أنجلوس بدلاً من ذلك",
        "es": "Buscar en Los Ángeles",
    },
    "anywhere": {
        "en": "Search everywhere instead",
        "so": "Taas beddelkeeda meel kasta ka raadi",
        "fr": "Chercher plutôt partout",
        "pt": "Pesquisar antes em todo o lado",
        "ar": "ابحث في كل مكان بدلاً من ذلك",
        "es": "Buscar en todas partes",
    },
    "kind.tool": {
        "en": "Tool to borrow",
        "so": "Qalab la amaahdo",
        "fr": "Outil à emprunter",
        "pt": "Ferramenta para empréstimo",
        "ar": "أداة للإعارة",
        "es": "Herramienta para pedir prestada",
    },
    "kind.event": {"en": "Event", "so": "Dhacdo", "fr": "Événement", "pt": "Evento", "ar": "فعالية", "es": "Evento"},
    "kind.business": {
        "en": "Local business",
        "so": "Ganacsi maxalli ah",
        "fr": "Commerce local",
        "pt": "Negócio local",
        "ar": "نشاط تجاري محلي",
        "es": "Negocio local",
    },
    "kind.news": {"en": "News", "so": "War", "fr": "Actualité", "pt": "Notícia", "ar": "خبر", "es": "Noticia"},
    "kind.page": {"en": "Page", "so": "Bog", "fr": "Page", "pt": "Página", "ar": "صفحة", "es": "Página"},
    "kind.notice": {"en": "Notice", "so": "Ogeysiis", "fr": "Avis", "pt": "Aviso", "ar": "إشعار", "es": "Aviso"},
}


def lookup() -> Lookup | None:
    """``xoxd_search.local.lookup``, or None while the image has no such
    module or it does not load."""
    try:
        from . import local  # pylint: disable=import-outside-toplevel
    except ImportError:
        return None
    except Exception as exc:  # pylint: disable=broad-except
        log.warning("local lookup did not load: %s", exc.__class__.__name__)
        return None
    found = getattr(local, "lookup", None)
    return found if callable(found) else None


# The tabs on which a query is read as local. The other tabs show the strip.
READ_CATEGORIES = frozenset({"general", "news"})
# An onion search asks nothing and shows nothing local.
NO_LOCAL = frozenset({"onions"})


def for_search(query: str, lang: str, categories: t.Iterable[str], plain: bool, chosen_place: str | None) -> Place | None:
    """The reading of one result page's query, or None for no local part.

    ``plain`` says a bang picked the engines. ``chosen_place`` is the form's
    ``place`` field: ``any`` after "Search everywhere instead"."""
    try:
        names = set(categories)
        if not names.isdisjoint(NO_LOCAL):
            return None
        plain = plain or names.isdisjoint(READ_CATEGORIES)
        return places.read(query, lang, anywhere=chosen_place == places.ANYWHERE, plain=plain)
    except Exception as exc:  # pylint: disable=broad-except
        log.warning("the query was not read for a place: %s", exc.__class__.__name__)
        return None


# --- items -------------------------------------------------------------------


def when(value: t.Any) -> tuple[dt.datetime, bool] | None:
    """A time in Lewiston and whether it is a day with no hour. Takes a
    datetime, a date or ISO text. A time with no zone is local time."""
    day = False
    if isinstance(value, str):
        text = value.strip()
        day = len(text) == 10
        try:
            value = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    elif isinstance(value, dt.date) and not isinstance(value, dt.datetime):
        value, day = dt.datetime(value.year, value.month, value.day), True
    if not isinstance(value, dt.datetime):
        return None
    there = zone.EASTERN
    return (value.replace(tzinfo=there) if value.tzinfo is None else value.astimezone(there)), day


def ended(item: t.Any, now: dt.datetime) -> bool:
    """An event is over at its end. With no end, it is over when its day is."""
    end, start = when(getattr(item, "ends_at", None)), when(getattr(item, "starts_at", None))
    if end is not None:
        last, day = end
        return (last + dt.timedelta(days=1) if day else last) <= now
    if start is None:
        return False
    return start[0].date() < now.astimezone(start[0].tzinfo).date()


def no_hour(item: t.Any) -> bool:
    """Whether an event names its day and no hour. A feed writes that as a
    start at midnight, with no end or with one at the end of a day."""
    start, end = when(getattr(item, "starts_at", None)), when(getattr(item, "ends_at", None))
    if start is None:
        return False
    at, day = start
    return day or ((at.hour, at.minute) == (0, 0) and (end is None or end[1] or end[0] - at >= dt.timedelta(hours=20)))


def on_days(item: t.Any, days: tuple[dt.datetime, dt.datetime]) -> bool:
    """Whether an event is on between the two times. With no end it counts for
    three hours, or for its day when it names no hour."""
    start, end = when(getattr(item, "starts_at", None)), when(getattr(item, "ends_at", None))
    if start is None:
        return False
    last = end[0] + dt.timedelta(days=end[1]) if end else start[0] + dt.timedelta(hours=24 if no_hour(item) else 3)
    return start[0] < days[1] and last > days[0]


def in_order(events: t.Iterable[t.Any]) -> list[t.Any]:
    """Events as the block and the strip both show them: soonest first, and
    the government's meetings after all others."""
    dated = [(when(getattr(i, "starts_at", None)) or when(getattr(i, "ends_at", None)), i) for i in events]
    return [i for at, i in sorted(dated, key=lambda p: (local_index.is_meeting(str(p[1].title)), p[0][0]))]


def current(event: t.Any, now: dt.datetime) -> bool:
    """Whether an event is known to be still to come or under way. One whose
    times cannot be read may be long over, so it is not."""
    if when(getattr(event, "starts_at", None)) is None and when(getattr(event, "ends_at", None)) is None:
        return False
    return not ended(event, now)


def _clip(text: t.Any, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rsplit(" ", 1)[0].rstrip(" ,.;:") + "…"


def _safe_url(url: t.Any) -> str:
    """The address when it is plain http or https, else nothing."""
    if not isinstance(url, str) or any(c.isspace() for c in url):
        return ""
    try:
        parts = urlsplit(url)
        return url if parts.scheme in ("http", "https") and parts.hostname and not parts.username else ""
    except ValueError:
        return ""


def english_date(at: dt.datetime, _code: str, day: bool, year: bool = False) -> str:
    """``Sat, Jan 9, 6:30 PM``, or ``Mon, Jan 3, 2028, 5:30 PM``."""
    text = f"{at:%a, %b} {at.day}" + (f", {at.year}" if year else "")
    return text if day else f"{text}, {at.hour % 12 or 12}:{at:%M} {'AM' if at.hour < 12 else 'PM'}"


def _usable(items: t.Any, now: dt.datetime) -> list[t.Any]:
    """Items with a title, a known kind and a safe address, once each. Events
    that are over or have no time are out."""
    out, seen = [], set()
    for item in items or ():
        url = _safe_url(getattr(item, "url", None))
        kind = getattr(item, "kind", None)
        if kind not in KINDS or not url or url in seen or not str(getattr(item, "title", "") or "").strip():
            continue
        if kind == "event" and not current(item, now):
            continue
        seen.add(url)
        out.append(item)
    return out


def _row(item: t.Any, code: str, date_text: DateText, now: dt.datetime, slim: bool = False) -> dict[str, str]:
    """What the template shows of one item. ``slim`` leaves the hour out and
    shortens the title more."""
    row = {
        "title": _clip(item.title, STRIP_TITLE_MAX if slim else TITLE_MAX),
        "url": item.url,
        "kind": item.kind,
        "label": STRINGS[f"kind.{item.kind}"][code],
        "site": (urlsplit(item.url).hostname or "").removeprefix("www."),
        "place": _clip(getattr(item, "place", ""), 60),
        "snippet": _clip(getattr(item, "snippet", ""), SNIPPET_MAX),
        "date": "",
        "iso": "",
    }
    start = when(getattr(item, "starts_at", None)) if item.kind in ("event", "notice") else None
    if start is not None:
        at, day = start[0], no_hour(item)
        year = zone.names_year(at, now)
        row["iso"] = at.date().isoformat() if day else at.isoformat(timespec="minutes")
        try:
            row["date"] = date_text(at, code, day or slim, year)
        except Exception:  # pylint: disable=broad-except
            row["date"] = english_date(at, code, day or slim, year)
    return row


def _in_turn(events: list[t.Any]) -> list[t.Any]:
    """``LIMIT`` of them at most, ``EACH`` of a source and meetings last, so a
    month shows more than the calendar with the most days. One source alone
    may fill the block."""
    if len({i.source for i in events}) < 2:
        return events[:LIMIT]
    seen: dict[str, int] = {}
    keyed = []
    for at, item in enumerate(events):
        seen[item.source] = turn = seen.get(item.source, 0) + 1
        if turn <= EACH:
            keyed.append(((local_index.is_meeting(str(item.title)), turn, at), item))
    return in_order(i for _, i in sorted(keyed, key=lambda p: p[0])[:LIMIT])


def _listed(events: list[t.Any], place: Place, now: dt.datetime) -> list[t.Any]:
    """Events for a query that asks for them as such: those of the city it
    names, if there are any. When it names days, the events of those days come
    first and the next ones after them."""
    cities = local_index.read_query(place.local_query, now).cities
    ours = in_order(i for i in events if not local_index.other_city(cities, i)) or in_order(events)
    days = local_index.days_asked(place.local_query, now)
    if not days:
        return ours
    on = [i for i in ours if on_days(i, days)]
    if days[1] - days[0] > dt.timedelta(days=8) and len(on) > LIMIT:
        return _in_turn(on)
    return [*on, *(i for i in ours if not on_days(i, days))]


def chosen(answer: t.Any, place: Place, now: dt.datetime) -> list[t.Any]:
    """The items of the block, or none for the strip.

    The source says when its match is strong. A query that asks for events or
    news as such ("events this weekend") also takes any item of that kind, in
    the order of :func:`_listed`. A query
    for a job ("cut plywood") takes the tools that do all of it, and one that
    asks for a tool by another name ("power drill for saturday") takes that
    tool. A query that names another place takes none."""
    if place.elsewhere or not place.block:
        return []
    items = _usable(getattr(answer, "items", ()), now)
    trouble = in_trouble(place.query)
    if trouble:
        items = [i for i in items if i.kind != "tool"]
    sure = [i for i in items if i.score >= FLOOR] if getattr(answer, "strong", False) else []
    if place.whole_kind:
        asked = [i for i in items if i.kind in place.kinds]
        if "event" in place.kinds:
            asked = _listed(asked, place, now)
        if asked:
            # What was asked for first, then the rest that is sure.
            return [*asked, *(i for i in sure if i.kind not in place.kinds)][:LIMIT]
    if not sure:
        said = jobs.Query(place.query, trouble)
        able = {i.title.casefold(): i for i in reversed(items) if i.kind == "tool" and said.finds(i.title)}
        return list(able.values())[::-1][:LIMIT]  # one of each name
    return sure[:LIMIT]


def may_ask(place: Place) -> bool:
    """Whether a search may be answered with tools by meaning. Not for a job of
    ``sources/unsafe.py``, a search with an intent of its own or one that went
    out with other words than were typed: its vector is of those."""
    here = place.block and not place.elsewhere and not place.intent and place.web_query == place.query
    return here and not unsafe(place.query) and not in_trouble(place.query)


def by_meaning(place: Place, near: Near, seconds: float, now: dt.datetime) -> list[t.Any]:
    """The tools nearest in meaning, for a search no word rule answered. None
    when they are late or fail: the page goes on without them."""
    if seconds <= 0 or not may_ask(place):
        return []
    job = PAGE.submit(lambda: near(seconds))
    if job is None:
        return []
    try:
        items = job.result(timeout=seconds)
    except Exception as exc:  # pylint: disable=broad-except
        log.info("no tools by meaning: %s", exc.__class__.__name__)
        return []
    able: dict[str, t.Any] = {}
    for item in _usable(items, now):
        if item.kind == "tool":
            able.setdefault(item.title.casefold(), item)  # one of each name
    return list(able.values())[:LIMIT]


def heading(items: list[t.Any], place: Place, now: dt.datetime) -> tuple[str, str | None]:
    """The names in ``STRINGS`` of the block's title and of the line under it."""
    if items and all(i.kind == "tool" and i.score < FLOOR for i in items):
        return "help", None
    if place.whole_kind and "event" in place.kinds:
        days = local_index.days_asked(place.local_query, now)
        if days and not any(i.kind == "event" and on_days(i, days) for i in items):
            if not local_index.asks_for_all(place.local_query, now):
                return "title", "next"
            return "title", "later_day" if local_index.one_day(days) else "later"
    return "title", None


def next_from(items: list[t.Any], place: Place, now: dt.datetime) -> int | None:
    """Where the next events begin below those of the days of the query."""
    days = local_index.days_asked(place.local_query, now) if place.whole_kind and "event" in place.kinds else None
    if not days:
        return None
    on = [i.kind == "event" and on_days(i, days) for i in items]
    return next((n for n, i in enumerate(items) if i.kind == "event" and not on[n] and any(on[:n])), None)


# --- the time limit ------------------------------------------------------------


class Places:
    """``WORKERS`` lookups at a time and no queue."""

    def __init__(self, name: str):
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix=name)
        self._free = threading.BoundedSemaphore(WORKERS)

    def submit(self, fn: t.Callable[[], t.Any]) -> concurrent.futures.Future | None:
        """``fn`` on the pool, or None when every place is taken."""
        if not self._free.acquire(blocking=False):
            return None

        def run() -> t.Any:
            try:
                return fn()
            finally:
                self._free.release()

        try:
            return self._pool.submit(run)
        except RuntimeError:  # the process is ending
            self._free.release()
            return None


PAGE = Places("xoxd-local-page")
TYPING = Places("xoxd-local-typing")


class Late(Exception):
    """The lookup did not answer in time, or had no place to run."""


def ask(find: Lookup, query: str, lang: str, limit: int, seconds: float, pool: Places = PAGE) -> t.Any:
    """One lookup that never holds the caller longer than ``seconds``."""
    if seconds <= 0:
        raise Late
    job = pool.submit(lambda: find(query, lang, limit, seconds))
    if job is None:
        raise Late
    try:
        return job.result(timeout=seconds)
    except concurrent.futures.TimeoutError as exc:
        raise Late from exc


class StripEvents:
    """The next events, kept for ``STRIP_TTL`` seconds in each process."""

    def __init__(self, clock: t.Callable[[], float] = time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._items: list[t.Any] = []
        self._next = float("-inf")

    def _load(self, find: Lookup, seconds: float) -> None:
        answer = find("events", "en", ASK, seconds)
        items = [i for i in getattr(answer, "items", ()) or () if getattr(i, "kind", None) == "event"]
        with self._lock:
            self._items, self._next = items, self._clock() + STRIP_TTL

    def get(self, find: Lookup, seconds: float, now: dt.datetime) -> list[t.Any]:
        """Up to ``STRIP_EVENTS`` events that are not over, in the order of
        the block. A late answer is kept for the next search."""
        with self._lock:
            due = self._clock() >= self._next
            if due:
                # One caller asks. The others show what is held.
                self._next = self._clock() + STRIP_RETRY
        if due and seconds > 0:
            job = PAGE.submit(lambda: self._load(find, max(seconds, 0.05)))
            if job is not None:
                try:
                    job.result(timeout=seconds)
                except concurrent.futures.TimeoutError:
                    pass
                except Exception as exc:  # pylint: disable=broad-except
                    log.info("local strip events failed: %s", exc.__class__.__name__)
        with self._lock:
            items = list(self._items)
        return in_order(i for i in _usable(items, now) if when(i.starts_at))[:STRIP_EVENTS]


STRIP = StripEvents()


# --- the page ------------------------------------------------------------------


def words(locale: str) -> dict[str, t.Any]:
    """The strings of one page and the language they are in."""
    code = page_code(locale)
    return {
        "lang": code,
        "dir": LOCALES[code]["dir"],
        **{key.replace(".", "_"): by[code] for key, by in STRINGS.items()},
    }


def note(place: Place | None, locale: str) -> dict[str, t.Any] | None:
    """What the page says when a place was read into the query, and the link
    that undoes it."""
    if place is None or place.reading is None:
        return None
    w = words(locale)
    angeles = place.reading == "la"
    return {
        "lang": w["lang"],
        "dir": w["dir"],
        "text": w["note"],
        "link": w["angeles"] if angeles else w["anywhere"],
        "query": place.other_query,
        # Sent with the link, so "plumber" is not read as local again.
        "place": None if angeles else places.ANYWHERE,
    }


def build(
    place: Place,
    locale: str,
    seconds: float,
    find: Lookup | None = None,
    date_text: DateText = english_date,
    now: dt.datetime | None = None,
    strip: StripEvents | None = None,
    near: Near | None = None,
) -> dict[str, t.Any] | None:
    """What the template shows, or None for nothing.

    None when no source is installed, when the lookup raises and when it is
    late. ``seconds`` covers all lookups together. ``near`` gives tools by
    meaning, and is asked only when no word rule opened the block."""
    find = find or lookup()
    if find is None:
        return None
    started = time.monotonic()
    now = now or dt.datetime.now(dt.timezone.utc)
    try:
        # The page of a query for another place shows the strip alone.
        asks = place.block and not place.elsewhere
        answer = ask(find, place.local_query, place.local_lang, ASK, seconds) if asks else None
        w = words(locale)
        items = chosen(answer, place, now)
        if not items and near is not None:
            items = by_meaning(place, near, NEAR_SHARE * (seconds - (time.monotonic() - started)), now)
        mode = "block" if items else "strip"
        if not items:
            left = seconds - (time.monotonic() - started)
            items = (strip or STRIP).get(find, left, now)
        title, line = heading(items, place, now) if mode == "block" else ("strip", None)
        rows = [_row(i, w["lang"], date_text, now, mode == "strip") for i in items]
        below = next_from(items, place, now) if mode == "block" else None
        if below is not None:
            rows[below]["line"] = w["next"]
    except Late:
        log.info("local lookup missed its %.2f s limit", seconds)
        return None
    except Exception as exc:  # pylint: disable=broad-except
        # The class only: a message could hold the query.
        log.warning("local lookup failed: %s", exc.__class__.__name__)
        return None
    return {
        "mode": mode,
        "w": w,
        "title": w[title],
        "note": w[line] if line else "",
        "lang": w["lang"],
        "dir": w["dir"],
        "items": rows,
        "tools_url": TOOLS_URL,
    }
