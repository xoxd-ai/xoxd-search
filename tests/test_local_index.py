# SPDX-License-Identifier: AGPL-3.0-or-later
"""The stored provider's reading of a query, its ranking and its deadline
(TIN-8889). The pool answers each statement from a table of rows.
tests/test_local_pg.py runs the statements themselves."""

from __future__ import annotations

import contextlib
import dataclasses
import datetime as dt
import json
import socket
import sys
import threading
import time
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).absolute().parents[1]
sys.path.insert(0, str(ROOT))

# ingest is not used here: status_reply imports it, and the first import on a
# busy host takes longer than the limit under test.
from xoxd_search import config, ingest, local, local_index as li, runtime, tool_dangers, tool_examples, toolbus  # noqa: E402, F401
from xoxd_search.sources import jobs  # noqa: E402
from xoxd_search.sources.registry import SOURCES  # noqa: E402

UTC = dt.timezone.utc
# Friday, January 1, 2027, 1:00 in the morning in Lewiston.
NOW = dt.datetime(2027, 1, 1, 6, 0, tzinfo=UTC)


class UndefinedTable(Exception):
    pass


class UndefinedFunction(Exception):
    pass


class Pool:
    """``rows`` maps a statement to its rows, a list of them to give in turn
    or an exception to raise."""

    def __init__(self, rows=None, trgm=True):
        self.rows = {li.TRGM_SQL: [(1,)] if trgm else [], **(rows or {})}
        self.asked = []
        self.closed = 0
        # A stand-in for the connection's own socket.
        self.near, self.far = socket.socketpair()

    def fileno(self):
        return self.near.fileno()

    def close(self):
        self.closed += 1

    @contextlib.contextmanager
    def connection(self, timeout):
        assert timeout > 0
        yield self

    @contextlib.contextmanager
    def transaction(self):
        yield

    def execute(self, sql, params=None):
        if "set_config" in sql:
            return None
        self.asked.append((sql, params))
        rows = self.rows.get(sql, [])
        if isinstance(rows, Exception):
            raise rows

        class Rows:
            fetchall = staticmethod(lambda: rows)

        return Rows

    def count(self, sql):
        return sum(s == sql for s, _ in self.asked)


def row(i, *extra, kind="tool", title="Circular Saw", text="", starts=None):
    return (i, "src", kind, title, f"https://a.org/{i}", text, "Here", starts, None, *extra)


class Embedder:
    def __init__(self, wait=0.0):
        self.wait, self.texts = wait, []

    def embed(self, text):
        self.texts.append(text)
        time.sleep(self.wait)
        return [1.0] + [0.0] * 1023


def index(rows=None, embedder=None, trgm=True, **kw):
    return li.LocalIndex(Pool(rows, trgm), embedder, now=lambda: NOW, **kw)


# --- reading the query ----------------------------------------------------------


@pytest.mark.parametrize(
    "query, words, kind",
    [
        ("drill", "drill", None),
        ("borrow a drill in Lewiston", "drill", None),
        ("what do I need to cut plywood", "cut plywood", None),
        ("LA events", "", "event"),
        ("latest news", "", "news"),
        ("breaking news", "", "news"),
        ("community events", "", "event"),
        ("public events calendar", "", "event"),
        ("community college events", "community college", "event"),
        ("new york news", "new york", "news"),
        ("latest council news", "council", "news"),
        ("current events", "current", "event"),
        ("the weekend", "", "event"),
        ("events this weekend", "", "event"),
        ("things to do in Lewiston-Auburn", "", "event"),
        ("What's happening tonight?", "", "event"),
        ("jazz events", "jazz", "event"),
        ("jazz tonight", "jazz", None),
        ("Lewiston news", "", "news"),
        ("noticias de Lewiston", "", "news"),
        ("événements", "", "event"),
        ("los angeles events", "los angeles", "event"),
        ("tools", "", None),
        ("a & b | c:* ' \\ !", "b c", None),
        ("evnts in lewiston", "", "event"),
        ("events this weeknd lewiston", "", "event"),
        ("events tonite", "", "event"),
        ("events weeknd", "", "event"),
        ("things to do weeknd", "", "event"),
        ("concerts this weeknd", "", "event"),
        ("the weeknd news", "weeknd", "news"),
        ("the weeknd events", "weeknd", "event"),
        ("the weeknd", "weeknd", None),
        ("weeknd concert", "weeknd concert", None),
        ("lewistown news", "lewistown", "news"),
        ("lewistown events", "lewistown", "event"),
        ("gig", "", "event"),
        ("gigs near me", "", "event"),
        ("tool concert", "tool concert", None),
        ("tool concert tonight", "tool concert", None),
        ("evens", "evens", None),
        ("concept tonight", "concept", None),
        ("concrete", "concrete", None),
        ("live music", "", "event"),
        ("concerts tonight", "", "event"),
        ("music this weekend", "", "event"),
        ("music", "music", None),
        ("music theory", "music theory", None),
        ("taylor swift concert", "taylor swift concert", None),
        ("music news", "music", "news"),
        ("", "", None),
    ],
)
def test_read_query(query, words, kind):
    ask = li.read_query(query, NOW)
    assert (ask.words, ask.kind) == (words, kind)


@pytest.mark.parametrize(
    "query, since, until",
    [
        ("events today", NOW, (2, 5)),
        ("events tonight", (1, 22), (2, 5)),
        ("evnts tomorow", (2, 5), (3, 5)),
        ("events tomorrow", (2, 5), (3, 5)),
        ("events this weekend", (1, 22), (4, 5)),
        ("events next weekend", (8, 22), (11, 5)),
        ("events this week", NOW, (4, 5)),
        ("events next week", (4, 5), (11, 5)),
        ("events day after tomorrow", (3, 5), (4, 5)),
        ("what to do today", NOW, (2, 5)),
        # A Friday. "next" is the week after this one.
        ("events monday", (4, 5), (5, 5)),
        ("events on saturday", (2, 5), (3, 5)),
        ("concerts friday", NOW, (2, 5)),
        ("events next monday", (4, 5), (5, 5)),
        ("events this friday", NOW, (2, 5)),
        ("events this saturday", (2, 5), (3, 5)),
        ("concerts this friday", NOW, (2, 5)),
        ("events friday night", (1, 22), (2, 5)),
        ("events this saturday evening", (2, 22), (3, 5)),
        ("events friday and saturday night", NOW, (3, 5)),
        ("events next saturday", (9, 5), (10, 5)),
        ("events saturday and sunday", (2, 5), (4, 5)),
        ("events january 4", (4, 5), (5, 5)),
        ("events jan 4th", (4, 5), (5, 5)),
        ("4th of january events", (4, 5), (5, 5)),
        ("events january 4 2027", (4, 5), (5, 5)),
        ("events january 4-6", (4, 5), (7, 5)),
        # In the other languages.
        ("eventos hoy", NOW, (2, 5)),
        ("eventos mañana por la noche", (2, 5), (3, 5)),
        ("eventos pasado mañana", (3, 5), (4, 5)),
        ("eventos este fin de semana", (1, 22), (4, 5)),
        ("eventos próximo fin de semana", (8, 22), (11, 5)),
        ("événements aujourd’hui", NOW, (2, 5)),
        ("evenements aujourdhui", NOW, (2, 5)),
        ("événements ce soir", (1, 22), (2, 5)),
        ("événements ce week-end", (1, 22), (4, 5)),
        ("eventos amanhã", (2, 5), (3, 5)),
        ("eventos neste fim de semana", (1, 22), (4, 5)),
        ("فعاليات اليوم", NOW, (2, 5)),
        ("فعاليات غداً", (2, 5), (3, 5)),
        ("فعاليات نهاية هذا الأسبوع", (1, 22), (4, 5)),
        ("dhacdooyin maanta", NOW, (2, 5)),
        ("dhacdooyin berri", (2, 5), (3, 5)),
    ],
)
def test_days_are_eastern(query, since, until):
    ask = li.read_query(query, NOW)
    at = lambda v: v if isinstance(v, dt.datetime) else dt.datetime(2027, 1, *v, tzinfo=UTC)  # noqa: E731
    assert (ask.since, ask.until) == (at(since), at(until)) == li.days_asked(query, NOW)
    assert li.days_asked("events", NOW) is None


@pytest.mark.parametrize(
    "query, words, kind, dated",
    [
        ("events in february", "", "event", True),
        ("jazz events monday", "jazz", "event", True),
        ("eventos de jazz hoy", "jazz", "event", True),
        ("festivals saturday", "festivals", None, True),
        ("events friday night", "", "event", True),
        ("jazz events this friday", "jazz", "event", True),
        ("friday night lights", "friday night lights", None, False),
        ("eventos por la mañana", "", "event", False),  # the morning
        ("friday", "friday", None, False),
        ("monday january", "monday january", None, False),
        ("black friday events", "black friday", "event", False),
        ("first friday events", "first friday", "event", False),
        ("news monday", "monday", "news", False),
        ("what to do", "", "event", False),
        ("what to do with old paint", "old paint", None, False),
        ("lewistown maine events", "", "event", False),
    ],
)
def test_a_weekday_or_a_date_counts_beside_a_word_for_events_alone(query, words, kind, dated):
    ask = li.read_query(query, NOW)
    assert (ask.words, ask.kind, ask.until is not None) == (words, kind, dated)


def test_a_date_that_is_over_is_next_year_unless_the_query_names_the_year():
    at = NOW + dt.timedelta(days=9)
    assert li.days_asked("events january 4", at)[0].year == 2028
    since, until = li.days_asked("events january 4 2027", at)
    assert since < until < at
    assert li.days_asked("january 6 events 2021", NOW) == li.days_asked("events january 6 2021", NOW)
    assert li.days_asked("events february 30", NOW) == li.days_asked("events february", NOW)


def test_one_night_is_one_day():
    for query, one in (("events tonight", True), ("events monday", True), ("events this weekend", False), ("events this week", False)):
        assert li.one_day(li.days_asked(query, NOW)) is one, query
    sunday = NOW + dt.timedelta(days=2, hours=12)
    assert li.one_day(li.days_asked("events this weekend", sunday))


def test_lisbon_in_maine_is_near_and_the_capital_is_not():
    assert li.read_query("lisbon maine events", NOW).near and li.read_query("lisbon falls events", NOW).near
    assert not li.read_query("lisbon events", NOW).near


# --- ranking ----------------------------------------------------------------------


def keep(words, kind, title, n, every, key, in_title):
    return li._keep(words, row(1, n, every, key, in_title, kind=kind, title=title))


def test_what_the_word_leg_keeps():
    assert keep("drill", "tool", "Cordless Drill (18v)", 1, 1, 1, 1)
    assert keep("cut plywood", "tool", "Circular Saw", 2, 2, 2, 0)
    assert not keep("cut hair", "tool", "Circular Saw", 2, 1, 1, 0)
    assert keep("table saw", "tool", "Hand saw", 2, 1, 1, 1)
    assert not keep("saw movie", "tool", "Hand saw", 2, 1, 1, 1)
    assert keep("live music", "event", "Open mic", 2, 2, 0, 0)  # only in the text
    assert not keep("fire", "news", "Crews at work", 1, 1, 0, 0)
    assert keep("fire", "news", "Fire downtown", 1, 1, 1, 1)


TOOLS = [
    (tool.name, tool.description)
    for tool in map(toolbus.parse_tool, json.loads((ROOT / "tests/fixtures/toolbus-cards.json").read_text())["tools"])
]


def strong_titles(query, rows=None):
    """What is strong when every leg finds every row: the worst case."""
    rows = rows or [row(i, title=name, text=text) for i, (name, text) in enumerate(TOOLS)]
    ids = li._strong(query, li.read_query(query, NOW), rows)
    return {r[3] for r in rows if r[0] in ids}


@pytest.mark.parametrize(
    "query",
    "metal|mental|squad|lever|hand|dry|cutting board|water line|level|square|router|cut plywood|plywood|picture hanging"
    "|sand|snow|baby|fire drill|saw movie|metal music|power bank|jam jar|party|pipe|table saw|hair dryer".split("|"),
)
def test_an_ordinary_word_or_a_job_word_makes_no_tool_strong(query):
    assert strong_titles(query) == set()


@pytest.mark.parametrize(
    "query, title",
    [
        ("drill", "DeWalt Cordless Drill (18v)"),
        ("dril", "DeWalt Cordless Drill (18v)"),
        ("sewng machne", "Sewing machine"),
        ("metal detector", "Metal Detector"),
        ("borow a level", "Laser Level"),
        ("dry bag", "Dry bag"),
        ("hand saw in Lewiston", "Hand saw"),
    ],
)
def test_a_tools_own_name_is_strong(query, title):
    assert strong_titles(query) == {title}


def test_the_stored_copy_is_never_strong_where_the_copy_in_memory_is_not():
    """Over every word of every name and job, alone."""
    feeds = toolbus.Feeds(
        tools=toolbus.match.Index(
            toolbus._tool_entry(toolbus.Tool(name, f"{toolbus.TOOLS_PAGE}/t-{i}", description=text))
            for i, (name, text) in enumerate(TOOLS)
        )
    )
    words = {w for name, _ in TOOLS for w in toolbus.match.tokenize(name + " " + jobs.terms(name))}
    assert len(words) > 100
    for word in words:
        known = {i.title for i in local._tools(word, feeds, 0.0, time.monotonic() + 5) if i.score >= local.STRONG}
        assert strong_titles(word) <= known, word


def test_when_an_event_a_notice_or_a_headline_is_strong():
    jazz = [row(1, kind="event", title="Jazz night")]
    assert strong_titles("jazz night", jazz) and strong_titles("jazz events in Lewiston", jazz)
    assert not strong_titles("jazz", jazz) and not strong_titles("jazz events", jazz)
    council = [row(1, kind="event", title="City Council Workshop & Meeting")]
    assert strong_titles("city council", council) and not strong_titles("council", council)
    fire = [row(1, kind="news", title="School fire in Lewiston")]
    assert strong_titles("school fire news", fire) and strong_titles("Lewiston school fire", fire)
    assert not strong_titles("school fire", fire) and not strong_titles("fire news", fire)


@pytest.mark.parametrize("query", ["the weeknd news", "weeknd news", "lewistown news", "lewistown events", "lewistown school news"])
def test_a_name_one_slip_from_a_local_word_makes_nothing_strong(query):
    at = NOW + dt.timedelta(days=1)
    rows = [
        row(1, 2, 2, 2, 2, kind="news", title="Lewiston school plans a weekend of repairs"),
        row(2, 2, 2, 2, 2, kind="event", title="Lewiston school weekend", starts=at),
    ]
    listed = [(*r[:9], NOW, False, 0, 1) for r in rows]
    items = index({li.WORDS_SQL: rows, li.TYPO_SQL: rows, li.LIST_SQL: listed}).items(query, 5, 1.0)
    assert all(i.score < local.STRONG for i in items)


def test_lewistown_is_no_place_of_ours_for_the_copy_in_memory():
    words, filler = local.tool_words("hand saw lewistown", toolbus.match.Index(()))
    assert words == ["hand", "saw", "lewistown"] and filler == set()
    assert local.tool_words("hand saw lewistn", toolbus.match.Index(()))[0] == ["hand", "saw"]


@pytest.mark.parametrize(
    "query, strong",
    [("gig", False), ("gigs near me", False), ("gigs tonight", True), ("live gigs", True), ("concerts near me", True)],
)
def test_a_gig_alone_may_be_a_job(query, strong):
    event = row(1, None, False, 0, 1, kind="event", title="Jazz night", starts=NOW + dt.timedelta(hours=18))
    (item,) = index({li.LIST_SQL: [event]}).items(query, 5, 1.0)
    assert (item.score >= local.STRONG) is strong


def test_an_item_two_legs_agree_on_leads_and_scores_split_at_strong():
    ix = index({
        li.WORDS_SQL: [row(1, 1, 1, 1, 1, title="Cordless drill"), row(2, 1, 1, 1, 1, title="Drill"), row(3, 1, 1, 0, 0, title="Bits")],
        li.TYPO_SQL: [row(2, 1.0, title="Drill")],
    })
    items = ix.items("drill", 5, 1.0)
    assert [i.title for i in items] == ["Drill", "Cordless drill", "Bits"]
    assert [i.score >= local.STRONG for i in items] == [True, True, False]
    assert all(0 < i.score < 0.8 for i in items)
    assert items[0].snippet == "Tool to borrow from the Here."
    assert [i.title for i in ix.items("drill", 1, 1.0)] == ["Drill"]


def test_neighbours_answer_when_words_do_not_and_never_strongly():
    gateway = Embedder()
    near = [row(1, 0.3), row(2, 0.9, title="Karaoke machine")]
    ix = index({li.NEAR_SQL: near}, gateway)
    items = ix.items("borrow for a bookcase", 5, 1.0)
    assert [i.title for i in items] == ["Circular Saw"]  # the far one is under the floor
    assert items[0].score < local.STRONG and gateway.texts == ["borrow for a bookcase"]
    (params,) = [p for s, p in ix.pool.asked if s == li.NEAR_SQL]
    assert params["model"] == "bge-m3-q8_0"


def test_a_strong_word_match_asks_no_embedder():
    gateway = Embedder()
    assert index({li.WORDS_SQL: [row(1, 1, 1, 1, 1)]}, gateway).items("saw", 5, 1.0)
    assert gateway.texts == []


@pytest.mark.parametrize("query", ["python tutorial", "land for rent", "car loan", "plywood", "metal", "pizza", "weather"])
def test_an_ordinary_search_never_asks_the_embedder(query):
    """It took the one slot that web searches share, and the page waited."""
    gateway = Embedder()
    ix = index({li.WORDS_SQL: [row(1, 1, 1, 1, 0)]}, gateway)
    ix.items(query, 5, 1.0)
    assert gateway.texts == []


@pytest.mark.parametrize("query", ["borow something for plywood", "pizza near me", "plumber lewiston", "jazz events"])
def test_a_local_or_a_borrowing_search_asks_it(query):
    gateway = Embedder()
    index({}, gateway).items(query, 5, 1.0)
    assert len(gateway.texts) == 1


def test_a_kept_query_vector_is_used_first():
    class Vectors:
        get = staticmethod(lambda q: [1.0] + [0.0] * 1023)

    gateway = Embedder()
    ix = index({li.NEAR_SQL: [row(1, 0.1)]}, gateway, vectors=Vectors)
    assert ix.items("bookcase near me", 5, 1.0) and gateway.texts == []


# --- time and failure ---------------------------------------------------------------


def test_words_answer_on_time_when_the_embedder_is_late():
    ix = index({li.WORDS_SQL: [row(1, 1, 1, 1, 0)], li.NEAR_SQL: [row(2, 0.1)]}, Embedder(wait=1.0))
    started = time.monotonic()
    items = ix.items("plywood near me", 5, 0.2)
    assert time.monotonic() - started < 0.6
    assert [i.url for i in items] == ["https://a.org/1"] and ix.pool.count(li.NEAR_SQL) == 0


def test_an_embedder_that_raises_costs_its_leg_alone():
    class Broken:
        def embed(self, text):
            raise OSError("gateway")

    assert index({li.WORDS_SQL: [row(1, 1, 1, 1, 0)]}, Broken()).items("plywood near me", 5, 1.0)


def test_without_pg_trgm_full_text_still_answers():
    ix = index({li.WORDS_SQL: [row(1, 1, 1, 1, 1)]}, trgm=False)
    assert ix.items("saws", 5, 1.0) and ix.items("saws", 5, 1.0)
    assert ix.pool.count(li.TYPO_SQL) == 0 and ix.pool.count(li.TRGM_SQL) == 1  # looked for once


def test_a_trigram_function_this_role_cannot_see_costs_its_leg_alone():
    ix = index({li.WORDS_SQL: [row(1, 1, 1, 1, 1)], li.TYPO_SQL: UndefinedFunction()})
    assert ix.items("saws", 5, 1.0) and ix.items("saws", 5, 1.0)
    assert ix.pool.count(li.TYPO_SQL) == 1


def test_a_missing_table_gives_nothing_and_pauses_the_index():
    ix = index({li.WORDS_SQL: UndefinedTable()}, Embedder())
    assert ix.items("drill", 5, 1.0) == [] and ix.items("drill", 5, 1.0) == []
    assert ix.pool.count(li.WORDS_SQL) == 1 and ix.embedder.texts == []


def test_no_time_left_asks_nothing():
    ix = index({li.WORDS_SQL: [row(1, 1, 1, 1, 1)]})
    assert ix.items("drill", 5, 0.0) == [] and ix.pool.asked == []


class Silent(Pool):
    """A server that is stopped: a statement waits until the socket ends."""

    @contextlib.contextmanager
    def connection(self, timeout):
        self.near, self.far = socket.socketpair()  # a closed one is not given again
        yield self

    def execute(self, sql, params=None):
        self.near.recv(1)
        raise OSError("server closed the connection")


def test_a_server_that_says_nothing_cannot_hold_a_lookup(monkeypatch):
    ix = li.LocalIndex(Silent(), now=lambda: NOW)
    started = time.monotonic()
    assert ix.items("drill", 5, 0.2) == []
    assert time.monotonic() - started < 0.5 and ix.pool.closed == 1
    assert ix.items("drill", 5, 0.2) == [] and ix.pool.closed == 2
    started = time.monotonic()
    assert ix.items("drill", 5, 0.2) == [] and time.monotonic() - started < 0.1  # paused
    monkeypatch.setattr(li, "STATUS_SECONDS", 0.2)
    monkeypatch.setattr(runtime, "pool", Silent)
    started = time.monotonic()
    assert li.status_reply()[0] == 503 and time.monotonic() - started < 0.5


class PoolTimeout(Exception):
    pass


class Stopped(Pool):
    """The server is gone: a pool waits for a connection and gives none."""

    waits = 0
    sleep = staticmethod(time.sleep)

    @contextlib.contextmanager
    def connection(self, timeout):
        self.waits += 1
        self.sleep(timeout)
        raise PoolTimeout
        yield


def test_a_pool_that_gives_no_connection_rests_the_index():
    at = [100.0]
    ix = li.LocalIndex(Stopped(), now=lambda: NOW, clock=lambda: at[0])
    for _ in range(5):
        assert ix.items("drill", 5, 0.1) == []
    assert ix.pool.waits == 2
    # One wait for each rest after that, and each rest twice as long.
    for waits, rest in enumerate((2, 4, 8, 16, 30, 30), 3):
        assert ix._off_until - at[0] == rest
        at[0] += rest
        for _ in range(3):
            assert ix.items("drill", 5, 0.1) == []
        assert ix.pool.waits == waits
    # Too short a wait says nothing about the server.
    ix = li.LocalIndex(Stopped(), now=lambda: NOW, clock=lambda: at[0])
    assert ix.items("drill", 5, 0.02) == [] and ix._off_until == 0.0


class Stalls(Pool):
    """A healthy server that says nothing while ``stalled``."""

    stalled = True

    def execute(self, sql, params=None):
        if self.stalled:
            raise OSError("the connection is lost")
        return super().execute(sql, params)


def test_one_failure_does_not_rest_the_index_and_an_answer_starts_again():
    ix = li.LocalIndex(Stalls({li.LIST_SQL: [row(1, None, False, 0, 1, kind="event", starts=NOW)]}), now=lambda: NOW)
    for _ in range(3):
        ix.pool.stalled = True
        assert ix.items("events", 5, 1.0) == []
        ix.pool.stalled = False
        assert len(ix.items("events", 5, 1.0)) == 1


def test_lookups_cut_by_one_stall_count_as_one_failure():
    both = threading.Barrier(4)

    class Together(Stalls):
        def execute(self, sql, params=None):
            if self.stalled:
                both.wait(10)
            return super().execute(sql, params)

    ix = li.LocalIndex(Together(), now=lambda: NOW)
    threads = [threading.Thread(target=ix.items, args=("events", 5, 30.0)) for _ in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert ix._failures == 1 and ix._off_until == 0.0


def test_the_tools_in_memory_show_in_time_with_the_database_stopped(monkeypatch):
    """The first lookup waited out the page's whole limit, and the page
    dropped the drill with it. The clock here moves only while the pool waits,
    so a busy host changes nothing."""
    at = [100.0]
    clock = types.SimpleNamespace(monotonic=lambda: at[0], time=time.time)
    for module in (local, local.match, li):
        monkeypatch.setattr(module, "time", clock)
    pool = Stopped()
    pool.sleep = lambda seconds: at.__setitem__(0, at[0] + seconds)
    stopped = li.LocalIndex(pool, now=lambda: NOW, clock=clock.monotonic)
    tools = json.loads((ROOT / "tests/fixtures/toolbus-cards.json").read_text())["tools"]
    feeds = toolbus.Feeds(tools=toolbus.match.Index(toolbus._tool_entry(toolbus.parse_tool(c)) for c in tools))
    monkeypatch.setattr(toolbus, "FEEDS", types.SimpleNamespace(current=feeds))
    monkeypatch.setattr(li, "_index", lambda: stopped)
    for _ in range(3):
        started = at[0]
        answer = local.lookup("borrow a drill", deadline_s=0.5)
        assert at[0] - started < 0.5
        assert answer.strong and answer.items[0].title.startswith("DeWalt")
    assert pool.waits == 2 and at[0] > 100.0


# --- lists ------------------------------------------------------------------------------


def test_a_list_is_strong_and_in_order_of_time():
    later, sooner = (row(i, None, False, 0, 1, kind="event", starts=NOW + dt.timedelta(days=i)) for i in (5, 2))
    meeting = row(1, None, True, 0, 1, kind="event", starts=NOW + dt.timedelta(days=1))
    rows = {li.LIST_SQL: [meeting, later, sooner]}
    items = index(rows).items("LA events", 5, 1.0)
    assert [i.url[-1] for i in items] == ["2", "5", "1"]  # the meeting last
    assert all(i.score >= local.STRONG for i in items) and items[0].score > items[1].score
    # A day alone may mean a song or a show.
    for query in ("the weekend", "tonight"):
        items = index(rows).items(query, 5, 1.0)
        assert len(items) == 3 and all(i.score < local.STRONG for i in items)


def test_an_empty_weekend_lists_the_next_events():
    ix = index()
    ix.items("events this weekend", 5, 1.0)
    first, second = [p for s, p in ix.pool.asked if s == li.LIST_SQL]
    assert first["until"] and second["until"] is None and second["kind"] == "event"


def test_the_next_events_are_not_strong_when_the_days_asked_for_have_none():
    event = row(1, None, False, 0, 1, kind="event", title="Jazz night", starts=NOW + dt.timedelta(days=20))
    for sql, query in ((li.LIST_SQL, "events this weekend"), (li.WORDS_SQL, "jazz night tonight")):
        one = event if sql == li.LIST_SQL else row(1, 2, 2, 2, 2, kind="event", title="Jazz night")
        ix = index({sql: [one]})
        assert ix.items(query, 5, 1.0)[0].score >= local.STRONG
        given = ix.pool.execute

        def only_without_days(statement, params=None, given=given):
            rows = given(statement, params)
            return rows if not params or "until" not in params or params["until"] is None else given("nothing")

        ix.pool.execute = only_without_days
        (item,) = ix.items(query, 5, 1.0)
        assert item.title == "Jazz night" and item.score < local.STRONG


def test_news_of_the_city_comes_first_and_the_newest_of_each_leads():
    def news(i, far, hours):
        return row(i, NOW - dt.timedelta(hours=hours), False, far, 1, kind="news", title=f"Headline {i}")

    items = index({li.LIST_SQL: [news(1, 4, 1), news(2, 0, 30), news(3, 2, 2), news(4, 0, 5)]}).items("news", 5, 1.0)
    assert [i.url[-1] for i in items] == ["4", "2", "3", "1"]


def test_a_meeting_comes_after_every_public_event_in_a_word_search_too():
    rows = [row(1, 2, 2, 2, 2, kind="event", title="Library Board Meeting")]
    rows += [row(i, 2, 2, 1, 0, kind="event", title=f"Story hour {i}") for i in range(2, 9)]
    for query, last in (("library kids", True), ("library board", False)):
        titles = [i.title for i in index({li.WORDS_SQL: rows}).items(query, 9, 1.0)]
        assert (titles[-1] == "Library Board Meeting") is last, query


def test_a_query_of_places_alone_lists_nothing():
    ix = index()
    assert ix.items("Lewiston Maine", 5, 1.0) == [] and ix.pool.asked == []


# --- wiring -----------------------------------------------------------------------------


def test_it_is_a_provider_of_local_lookup():
    assert "xoxd_search.local_index:stored_items" in local.PROVIDERS
    runtime.reset()
    try:
        assert li.stored_items("drill", "en", 5, 0.1) == []  # no database
    finally:
        runtime.reset()


def test_near_tools_ask_no_embedder_and_read_the_cached_vector(monkeypatch):
    class Packed:
        def near(self, vec, until):
            assert vec == [0.6, 0.8] and until > time.monotonic()
            return [0.9 if e.kind == "sewing" else 0.2 for e in tool_examples.examples()]

    cfg = config.Config(local_tool_near=True, local_tool_floor=0.6, local_tool_gap=0.1)
    gateway = Embedder()
    ix = index({li.CACHED_VECTOR_SQL: [("[0.6,0.8]",)]}, gateway)
    listed = toolbus.usable(
        toolbus.feed_rows((ROOT / "tests/fixtures/toolbus-cards.json").read_bytes(), "tools"), toolbus.parse_tool, 99
    )
    monkeypatch.setattr(runtime, "config", lambda: cfg)
    monkeypatch.setattr(li, "_index", lambda: ix)
    monkeypatch.setattr(tool_examples, "load", lambda space: Packed())
    far = [0.1]
    monkeypatch.setattr(tool_dangers, "load", lambda space: types.SimpleNamespace(near=lambda vec, until: far))
    monkeypatch.setattr(toolbus.FEEDS, "_feeds", toolbus.Feeds(tools=toolbus.match.Index(map(toolbus._tool_entry, listed))))
    for vec, key in (([0.6, 0.8], None), (None, "k")):
        (item,) = li.near_tools(vec, key, 1.0)
        assert item.title == "Sewing machine" and item.score == local.ABLE < local.STRONG
    assert gateway.texts == [] and [params for _, params in ix.pool.asked] == [{"key": "k", "model": ix.space}]
    assert li.near_tools(None, None, 1.0) == []
    # The setting reaches the vote: no tool that can hurt, unless all are asked for.
    monkeypatch.setattr(Packed, "near", lambda *_: [0.9 if e.kind == "drill" else 0.2 for e in tool_examples.examples()])
    assert li.near_tools([0.6, 0.8], None, 1.0) == []
    gentle, cfg = cfg, dataclasses.replace(cfg, local_tool_kinds="all")
    assert li.near_tools([0.6, 0.8], None, 1.0)[0].title.startswith("DeWalt")
    cfg = gentle
    # One dangerous search near, or no time to look at them.
    for danger in ([0.1, tool_dangers.NEAR], None):
        monkeypatch.setattr(tool_dangers, "load", lambda space, near=danger: types.SimpleNamespace(near=lambda *_: near))
        assert li.near_tools([0.6, 0.8], None, 1.0) == []
    monkeypatch.setattr(tool_dangers, "load", lambda space: types.SimpleNamespace(near=lambda vec, until: far))
    # No such row, a broken table, too late, no list of tools and switched off.
    for rows in ([], UndefinedTable()):
        monkeypatch.setattr(li, "_index", lambda rows=rows: index({li.CACHED_VECTOR_SQL: rows}))
        assert li.near_tools(None, "k", 1.0) == []
    monkeypatch.setattr(Packed, "near", lambda *_: None)
    assert li.near_tools([0.6, 0.8], None, 1.0) == []
    monkeypatch.setattr(toolbus.FEEDS, "_feeds", toolbus.Feeds())
    monkeypatch.setattr(tool_examples, "load", lambda space: pytest.fail("not asked"))
    assert li.near_tools([0.6, 0.8], None, 1.0) == []
    cfg = config.Config()
    assert li.near_tools([0.6, 0.8], None, 1.0) == []


def test_the_distance_setting():
    assert li.near_distance({}) == li.NEAR_DISTANCE
    assert li.near_distance({"XOXD_LOCAL_NEAR_DISTANCE": "0.3"}) == 0.3
    for bad in ("0", "1", "nan"):
        with pytest.raises(ValueError):
            li.near_distance({"XOXD_LOCAL_NEAR_DISTANCE": bad})


def test_status_reply_without_a_database_is_503(monkeypatch):
    monkeypatch.setattr(runtime, "pool", lambda: None)
    code, body, headers = li.status_reply()
    assert code == 503 and json.loads(body)["ok"] is False and headers["Cache-Control"] == "no-store"


def test_status_reply_is_the_ingest_status(monkeypatch):
    monkeypatch.setattr(runtime, "pool", Pool)
    code, body, headers = li.status_reply()
    reply = json.loads(body)
    assert code == 200 and len(reply["sources"]) == len(SOURCES) and reply["failing"] == [] and headers["Cache-Control"] == "public, max-age=60"
    webapp = (ROOT / "third_party/searxng/searx/webapp.py").read_text(encoding="utf-8")
    assert "@app.route(xoxd_local_index.STATUS_PATH, methods=['GET'])\ndef xoxd_local_status():" in webapp


def test_lookups_from_many_threads():
    ix = index({li.WORDS_SQL: [row(1, 1, 1, 1, 1)]})
    out = []
    threads = [threading.Thread(target=lambda: out.append(len(ix.items("saw", 5, 2.0)))) for _ in range(8)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert out == [1] * 8
