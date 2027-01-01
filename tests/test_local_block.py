# SPDX-License-Identifier: AGPL-3.0-or-later
"""The local block, the slim strip and the plugin that adds them (TIN-8889).

The source is a fake with the shape of ``xoxd_search.local``:
``lookup(query, lang, limit, deadline_s) -> LocalAnswer(items, strong)``."""

from __future__ import annotations

import concurrent.futures
import dataclasses
import datetime as dt
import importlib.util
import logging
import re
import sys
import threading
import time
import types
from pathlib import Path

import jinja2
import pytest

from xoxd_search import config, local_block, place, runtime, tool_dangers, tool_examples
from xoxd_search.cache import ResultCache, SearchParams

ROOT = Path(__file__).absolute().parents[1]
SEARX = ROOT / "third_party/searxng/searx"
CSS = (ROOT / "theme/searxng-xoxd.css").read_text()
WEBAPP = (SEARX / "webapp.py").read_text()
RESULTS = (SEARX / "templates/simple/results.html").read_text()
NOW = dt.datetime(2027, 1, 6, 17, 0, tzinfo=dt.timezone.utc)  # noon in Lewiston
LONG = 5.0


@dataclasses.dataclass
class Item:
    kind: str
    title: str
    url: str
    source: str = "fake"
    snippet: str = ""
    place: str = ""
    starts_at: object = None
    ends_at: object = None
    score: float = 1.0


@dataclasses.dataclass
class Answer:
    items: list
    strong: bool


DRILL = Item("tool", "Cordless drill", "https://tools.example.org/drill", snippet="Drills holes.")
SOON = Item("event", "Art walk", "https://events.example.org/1", place="Lisbon Street", starts_at="2027-01-08T18:30:00-05:00")
LATER = Item("event", "Ice festival", "https://events.example.org/2", starts_at=dt.date(2027, 1, 16))
OVER = Item("event", "New year", "https://events.example.org/0", starts_at="2027-01-01T10:00", ends_at="2027-01-01T12:00")


class Source:
    """Answers by query and writes down what it was asked."""

    def __init__(self, **answers):
        self.answers, self.asked = answers, []

    def __call__(self, query, lang, limit, deadline_s):
        self.asked.append((query, lang))
        return self.answers.get(query, Answer([], False))


def build(query, source, lang="en", locale="en", seconds=LONG, strip=None, **kw):
    return local_block.build(
        place.read(query, lang, **kw), locale, seconds, find=source, now=NOW, strip=strip or local_block.StripEvents()
    )


def titles(view):
    return [i["title"] for i in view["items"]]


# --- block or strip ------------------------------------------------------------


def test_a_strong_match_shows_the_block():
    view = build("drill", Source(drill=Answer([DRILL], True)))
    assert view["mode"] == "block" and titles(view) == ["Cordless drill"]
    assert view["w"]["title"] == "Near you in Lewiston-Auburn"


def test_weak_items_of_a_strong_answer_stay_out():
    weak = Item("tool", "Driver bits", "https://tools.example.org/bits", score=0.3)
    assert titles(build("drill", Source(drill=Answer([DRILL, weak], True)))) == ["Cordless drill"]


def test_a_weak_match_shows_the_strip_with_the_next_events_soonest_first():
    view = build("python tutorial", Source(**{"python tutorial": Answer([DRILL], False), "events": Answer([LATER, OVER, DRILL, SOON], True)}))
    assert view["mode"] == "strip" and titles(view) == ["Art walk", "Ice festival"]
    assert view["items"][0]["date"] == "Fri, Jan 8"  # the day, with no hour
    assert view["tools_url"] == "https://greatfallstoolbus.org/tools"


def test_no_events_leave_the_tools_link():
    view = build("python tutorial", Source())
    assert view["mode"] == "strip" and view["items"] == []


def test_a_search_for_events_takes_any_event_that_is_not_over():
    view = build("events", Source(events=Answer([OVER, SOON, DRILL], False)))
    assert view["mode"] == "block" and titles(view) == ["Art walk"] and view["note"] == ""


MEETING = Item("event", "City Council Workshop & Meeting", "https://city.example.org/1", starts_at="2027-01-07T18:00:00-05:00")
SUNDAY = Item("event", "Skate day", "https://events.example.org/5", starts_at="2027-01-10T13:00:00-05:00")


def test_days_with_no_event_say_so_and_offer_the_next_ones():
    """Noon on a Wednesday. The weekend is January 8 from 5 PM to 10."""
    ask = "events this weekend"
    view = build(ask, Source(**{ask: Answer([MEETING, LATER], False)}))
    assert view["mode"] == "block" and titles(view) == ["Ice festival", "City Council Workshop & Meeting"]
    assert view["note"] == "Nothing is listed for those days. The next events:" and all(i["date"] for i in view["items"])
    assert '<p class="xoxd-local-note">Nothing is listed for those days.' in html(view)
    view = build(ask, Source(**{ask: Answer([MEETING, LATER, SUNDAY, SOON], True)}))
    assert titles(view) == ["Art walk", "Skate day", "Ice festival", "City Council Workshop & Meeting"] and view["note"] == ""
    # The next ones stand under a line of their own.
    assert [i.get("line") for i in view["items"]] == [None, None, "The next events:", None]
    page = html(view)
    assert page.count("The next events:") == 1 and page.index("Skate day") < page.index("The next events:") < page.index("Ice festival")


def test_the_line_says_nothing_is_listed_only_for_events_of_any_sort_in_both_cities():
    for ask in ("concerts tomorrow", "events in auburn tomorrow"):
        view = build(ask, Source(**{place.read(ask, "en").local_query: Answer([LATER], False)}))
        assert titles(view) == ["Ice festival"] and view["note"] == "The next events:"


def test_the_city_a_query_names_leads_its_list():
    council = dataclasses.replace(MEETING, title="Auburn City Council", url="https://a.example.org/", source="auburn", starts_at="2027-01-20T18:00:00-05:00")
    story = dataclasses.replace(SOON, title="Storytime", source="lewiston-library")
    both = Answer([story, council], True)
    for ask, first in (("auburn events", "Auburn City Council"), ("lewiston events", "Storytime"), ("events auburn january 8", "Auburn City Council")):
        view = build(ask, Source(**{place.read(ask, "en").local_query: both}))
        assert titles(view) == [first], ask
    # With none of its own, the other city's are better than none.
    assert titles(build("auburn events", Source(**{"auburn events": Answer([story], False)}))) == ["Storytime"]


def test_a_month_shows_two_of_each_calendar():
    library = [
        Item("event", f"Craft {n}", f"https://l.example.org/{n}", source="lewiston-library", starts_at=f"2027-02-0{n}T10:00:00-05:00") for n in range(1, 7)
    ]
    concert = Item("event", "Concert", "https://d.example.org/", source="dla-events", starts_at="2027-02-13T19:00:00-05:00")
    for ask in ("events in february", "february events"):
        view = build(ask, Source(**{ask: Answer([*library, concert], True)}))
        assert titles(view) == ["Craft 1", "Craft 2", "Concert"]
        assert titles(build(ask, Source(**{ask: Answer(library, True)}))) == ["Craft 1", "Craft 2", "Craft 3", "Craft 4"]


@pytest.mark.parametrize(
    "query, locale, asked, note",
    [
        ("eventos hoy", "es", "events today", "No hay nada anunciado para ese día."),
        ("eventos mañana", "en", "events tomorrow", "Nothing is listed for that day."),
        ("événements ce week-end", "fr", "events weekend", "Rien n'est annoncé pour ces jours-là."),
        ("eventos hoje", "pt", "events today", "Não há nada anunciado para esse dia."),
        ("فعاليات اليوم", "ar", "events today", "لا يوجد شيء مدرج لذلك اليوم."),
        ("dhacdooyin berri", "so", "events tomorrow", "Waxba looma qorin maalintaas."),
        ("events tonight", "en", "events tonight", "Nothing is listed for that day."),
        ("events monday", "en", "events monday", "Nothing is listed for that day."),
        ("events january 11", "en", "events january 11", "Nothing is listed for that day."),
        ("what to do today", "en", "what to do today", "Nothing is listed for that day."),
        ("events next week", "en", "events next week", ""),
    ],
)
def test_a_day_with_nothing_says_so_in_every_language(query, locale, asked, note):
    """Noon on Wednesday, January 6. The one event is on January 16."""
    source = Source(**{asked: Answer([LATER], False)})
    view = build(query, source, lang="all", locale=locale)
    assert source.asked[0][0] == asked and view["mode"] == "block" and titles(view) == ["Ice festival"]
    assert view["note"].startswith(note) and bool(view["note"]) is bool(note)


def test_the_events_of_a_weekday_come_first():
    view = build("events on friday", Source(**{"events on friday": Answer([LATER, SOON], True)}))
    assert titles(view) == ["Art walk", "Ice festival"] and view["items"][1]["line"] == "The next events:" and view["note"] == ""


@pytest.mark.parametrize("query", ["events this friday", "events friday night", "events this friday night"])
def test_this_friday_and_friday_night_open_the_block(query):
    view = build(query, Source(**{query: Answer([LATER, SOON], True)}))
    assert view["mode"] == "block" and titles(view) == ["Art walk", "Ice festival"] and view["note"] == ""


@pytest.mark.parametrize(
    "query",
    ["events of september 11 2001", "january 6 2021 events", "march 2020 events", "concerts september 2019", "september 11 events"],
)
def test_events_of_the_past_show_the_strip_and_are_not_looked_up(query):
    source = Source(**{query: Answer([SOON], True)}, events=Answer([SOON], True))
    assert build(query, source)["mode"] == "strip"
    assert source.asked == [("events", "en")]


def test_the_strip_and_the_block_show_events_in_one_order():
    answer = Answer([MEETING, LATER, SOON], True)
    block, strip = build("events", Source(events=answer)), build("python", Source(events=answer))
    assert titles(block) == ["Art walk", "Ice festival", "City Council Workshop & Meeting"]
    assert titles(strip) == titles(block)[: local_block.STRIP_EVENTS]


def test_a_feed_event_with_no_hour_shows_its_day():
    at = lambda *a: dt.datetime(*a, tzinfo=dt.timezone.utc)  # noqa: E731
    for starts, ends, date in (
        (at(2027, 1, 9, 5), None, "Sat, Jan 9"),
        (at(2027, 1, 9, 5), at(2027, 1, 10, 4, 59), "Sat, Jan 9"),
        (at(2027, 7, 10, 4), None, "Sat, Jul 10"),
        (at(2027, 1, 9, 5), at(2027, 1, 9, 7), "Sat, Jan 9, 12:00 AM"),
    ):
        event = dataclasses.replace(SOON, starts_at=starts, ends_at=ends)
        (row,) = build("events", Source(events=Answer([event], True)))["items"]
        assert row["date"] == date and ("T" in row["iso"]) == ("M" in date)


SAW = Item("tool", "Circular Saw", "https://tools.example.org/saw", score=0.3)


def test_a_job_shows_its_tools_under_a_plain_title():
    pliers = Item("tool", "Metal Detector", "https://tools.example.org/metal", score=0.3)
    for query in ("cut plywood", "what do I need to cut plywood"):
        view = build(query, Source(**{query: Answer([pliers, SAW], False)}))
        assert view["mode"] == "block" and titles(view) == ["Circular Saw"]
        assert view["title"] == "Tools that may help" and ">Tools that may help</h2>" in html(view)


@pytest.mark.parametrize(
    "query",
    "cut hair|cutting board|plywood|plywood prices|saw movie|cut|drill sergeant|sand dunes|hang seng index|mount everest"
    "|best cordless drill|slow cooker recipe|round table|make a hole in one|water line|cut plywood boston|sew what|metal|python tutorial|cut costs|screw it".split("|"),
)
def test_an_ordinary_search_shows_no_tools_for_a_job(query):
    every = [Item("tool", name, f"https://tools.example.org/{n}", score=0.3) for n, name in enumerate(
        ["Circular Saw", "Cordless Drill", "Palm sander", "Laser Level", "Sewing machine", "PEX Expansion Tool", "Carpenter square"]
    )]  # fmt: skip
    assert build(query, Source(**{query: Answer(every, False)}))["mode"] == "strip"


NEAR = Item("tool", "Cordless Drill", "https://tools.example.org/drill", score=0.45)


def by_meaning(query, near, source=None, seconds=LONG, lang="all"):
    return local_block.build(
        place.read(query, lang), "en", seconds, find=source or Source(), now=NOW, strip=local_block.StripEvents(), near=near
    )


def test_tools_by_meaning_open_the_block_when_no_word_does():
    asked = []

    def near(seconds):
        asked.append(seconds)
        return [NEAR, dataclasses.replace(NEAR, title="cordless drill", url="https://tools.example.org/2"), SOON]

    view = by_meaning("taladro", near)
    assert view["mode"] == "block" and titles(view) == ["Cordless Drill"] and view["title"] == "Tools that may help"
    assert len(asked) == 1 and 0 < asked[0] <= local_block.NEAR_SHARE * LONG


@pytest.mark.parametrize(
    "query, answer",
    [
        ("drill", Answer([DRILL], True)),  # words have answered
        ("cut plywood", Answer([SAW], False)),
        ("fix a gas leak", None),
        ("warm the tent with a stove inside", None),
        ("hire someone to hang a tv", None),
        ("events", None),  # an intent of its own
        ("taladro boston", None),
        ("LA plumber", None),  # the vector is of other words
    ],
)
def test_tools_by_meaning_are_not_asked_for(query, answer):
    asked = []
    by_meaning(query, lambda seconds: asked.append(seconds) or [NEAR], Source(**({query: answer} if answer else {})))
    assert asked == []


def test_late_or_failed_tools_by_meaning_leave_the_strip():
    def fails(seconds):
        raise OSError("database")

    assert by_meaning("taladro", fails)["mode"] == "strip" and by_meaning("taladro", lambda _: [])["mode"] == "strip"
    # The lookup ends only after the page is built. A page that waited for it
    # would show the drill.
    built = threading.Event()
    try:
        assert by_meaning("taladro", lambda _: built.wait(30) or [NEAR], seconds=0.2)["mode"] == "strip"
    finally:
        built.set()


def test_a_long_title_in_the_strip_is_shortened_at_a_word():
    title = "Androscoggin Valley Winter Farmers Market and Community Potluck with Live Fiddle Music"
    (row,) = build("python", Source(events=Answer([dataclasses.replace(SOON, title=title)], True)))["items"]
    assert row["title"] == "Androscoggin Valley Winter Farmers Market and…"
    assert len(row["title"]) <= local_block.STRIP_TITLE_MAX


def test_a_named_other_place_never_gets_the_block():
    view = build("events in boston", Source(**{"events in boston": Answer([SOON], True)}))
    assert view["mode"] == "strip"


@pytest.mark.parametrize("query", ["lewiston idaho", "events in boston", "lewistown news", "LA Lakers news"])
def test_a_query_for_another_place_is_not_looked_up(query):
    """Its page can only show the strip, so nothing waits for the embedder."""
    source = Source(events=Answer([SOON], True))
    assert titles(build(query, source)) == ["Art walk"]
    assert source.asked == [("events", "en")]


def test_a_query_in_another_language_asks_in_english():
    source = Source(plumber=Answer([Item("business", "A plumber", "https://p.example.org/")], True))
    assert build("plombier près de moi", source, lang="fr", locale="fr")["mode"] == "block"
    assert source.asked == [("plumber", "en")]


def test_a_bang_or_another_tab_shows_the_strip_and_sends_no_query():
    source = Source(drill=Answer([DRILL], True))
    assert build("drill", source, plain=True)["mode"] == "strip"
    assert source.asked == [("events", "en")]


def test_which_tabs_read_a_query():
    read = local_block.for_search
    assert read("plumber", "en", ["general"], False, None).web_query == "plumber Lewiston Maine"
    assert read("plumber", "en", ["general"], False, "any").web_query == "plumber"
    images = read("plumber", "en", ["images"], False, None)
    assert images.web_query == "plumber" and not images.block
    assert read("plumber", "en", ["onions"], False, None) is None
    assert read(None, "en", ["general"], False, None) is None


def test_bad_items_drop_out():
    bad = [
        Item("tool", "Script", "javascript:alert(1)"),
        Item("tool", "Login", "https://user:pw@x.example.org/"),
        Item("tool", "", "https://x.example.org/"),
        Item("person", "Unknown kind", "https://x.example.org/p"),
        DRILL,
        DRILL,
    ]
    assert titles(build("drill", Source(drill=Answer(bad, True)))) == ["Cordless drill"]


@pytest.mark.parametrize(
    "starts, ends, over",
    [
        ("2027-01-06", None, False),
        ("2027-01-05", None, True),
        ("2027-01-06T08:00", None, False),
        ("2027-01-05", "2027-01-06", False),
        ("2027-01-06T08:00", "2027-01-06T11:00", True),
        ("2027-01-06T16:00:00Z", "2027-01-06T18:00:00Z", False),
        ("soon", None, False),
    ],
)
def test_when_an_event_is_over(starts, ends, over):
    assert local_block.ended(Item("event", "x", "https://x.example.org/", starts_at=starts, ends_at=ends), NOW) is over


def test_the_block_and_the_strip_leave_out_events_that_are_over_or_have_no_time():
    undated = Item("event", "Some day", "https://events.example.org/3")
    unread = Item("event", "Soon", "https://events.example.org/4", starts_at="soon")
    answer = Answer([OVER, undated, unread, SOON], True)
    block = build("events", Source(events=answer))
    strip = build("python", Source(events=answer))
    assert (block["mode"], titles(block)) == ("block", ["Art walk"])
    assert (strip["mode"], titles(strip)) == ("strip", ["Art walk"])


def test_dates_are_lewiston_time():
    row = build("events", Source(events=Answer([dataclasses.replace(SOON, starts_at="2027-01-08T23:30:00Z"), LATER], True)))["items"]
    assert [(r["date"], r["iso"]) for r in row] == [
        ("Fri, Jan 8, 6:30 PM", "2027-01-08T18:30-05:00"),
        ("Sat, Jan 16", "2027-01-16"),
    ]


# --- off on any error, and the time limit ------------------------------------------


def test_an_error_shows_nothing_and_logs_no_query(caplog):
    def broken(query, lang, limit, deadline_s):
        raise RuntimeError(f"no answer for {query}")

    with caplog.at_level(logging.DEBUG):
        assert build("secret words", broken) is None
    assert "RuntimeError" in caplog.text and "secret" not in caplog.text


def test_no_source_shows_nothing(monkeypatch):
    monkeypatch.setattr(local_block, "lookup", lambda: None)
    assert local_block.build(place.read("drill"), "en", LONG) is None


def test_hung_lookups_cost_the_limit_and_then_nothing():
    gate = threading.Event()

    def hung(query, lang, limit, deadline_s):
        gate.wait(30)
        return Answer([DRILL], True)

    try:
        for _ in range(local_block.WORKERS):
            assert build("drill", hung, seconds=0.02) is None
        # Every place is held, so the next search does not wait at all.
        asked = []
        assert build("drill", lambda *a: asked.append(a), seconds=LONG) is None
        assert asked == []
    finally:
        gate.set()
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if (build("drill", Source(drill=Answer([DRILL], True))) or {}).get("mode") == "block":
            return
        time.sleep(0.01)
    raise AssertionError("the pool places did not come back")


def test_the_strip_asks_once_per_period_and_waits_after_a_failure():
    clock = [0.0]
    strip = local_block.StripEvents(clock=lambda: clock[0])
    source = Source(events=Answer([SOON], True))
    for _ in range(3):
        assert titles(build("python", source, strip=strip)) == ["Art walk"]
    assert source.asked.count(("events", "en")) == 1

    def down(query, lang, limit, deadline_s):
        if query == "events":
            source.asked.append("down")
            raise OSError
        return Answer([], False)

    clock[0] = local_block.STRIP_TTL
    assert titles(build("python", down, strip=strip)) == ["Art walk"]  # the last good events stay
    assert titles(build("python", down, strip=strip)) == ["Art walk"]
    assert source.asked.count("down") == 1


# --- the plugin ------------------------------------------------------------------


def load_plugin(monkeypatch):
    class Plugin:
        def __init__(self, plg_cfg):
            pass

    plugins = types.ModuleType("searx.plugins")
    plugins.Plugin, plugins.PluginInfo = Plugin, lambda **kw: kw
    searx = types.ModuleType("searx")
    searx.plugins = plugins
    dates = types.ModuleType("babel.dates")
    dates.format_skeleton = lambda skeleton, at, locale: f"{locale}:{at:%d}"
    dates.format_time = lambda at, style, locale: f"{at:%H:%M}"
    babel = types.ModuleType("babel")
    babel.dates = dates
    for name, mod in (("searx", searx), ("searx.plugins", plugins), ("babel", babel), ("babel.dates", dates)):
        monkeypatch.setitem(sys.modules, name, mod)
    spec = importlib.util.spec_from_file_location("xoxd_local_under_test", SEARX / "plugins/xoxd_local.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.SXNGPlugin(None)


class Sealed:
    """A result container that refuses every touch but the redirect check."""

    redirect_url = None

    def __getattr__(self, name):
        raise AssertionError(f"the plugin touched the container: {name}")


def search_for(query):
    return types.SimpleNamespace(result_container=Sealed(), after_close=[], xoxd_place=place.read(query, "en"))


REQUEST = types.SimpleNamespace(preferences=types.SimpleNamespace(get_value=lambda key: "es"))


def test_the_plugin_works_after_close_and_leaves_the_container_alone(monkeypatch):
    plugin = load_plugin(monkeypatch)
    monkeypatch.setattr(runtime, "config", lambda: config.Config(local_timeout=1.0))
    event = dataclasses.replace(SOON, starts_at="2099-01-08T18:30:00-05:00")
    monkeypatch.setattr(local_block, "lookup", lambda: Source(events=Answer([event], True)))
    search = search_for("events")
    assert plugin.post_search(REQUEST, search) is None
    assert not hasattr(search, "xoxd_local")  # nothing before every plugin has answered
    for work in search.after_close:
        work()
    assert search.xoxd_local["lang"] == "es"
    assert search.xoxd_local["items"][0]["date"] == "es:08, 18:30"


def test_the_plugin_hands_over_the_vector_the_cache_has_and_starts_no_embed(monkeypatch):
    plugin = load_plugin(monkeypatch)
    on = config.Config(local_tool_near=True, local_tool_floor=0.5, local_tool_gap=0.1)
    cache = ResultCache(None, None, on)  # an embed call would raise
    monkeypatch.setattr(runtime, "result_cache", lambda: cache)
    asked = []
    monkeypatch.setattr(local_block.local_index, "near_tools", lambda vec, key, seconds: asked.append((vec, key)) or [NEAR])
    monkeypatch.setattr(local_block, "lookup", Source)
    late, done = concurrent.futures.Future(), concurrent.futures.Future()
    done.set_result(([0.5], None))

    def page(cfg, **has):
        asked.clear()
        monkeypatch.setattr(runtime, "config", lambda: cfg)
        search = search_for("drywall holes")
        search.search_query = types.SimpleNamespace(
            query="drywall holes", categories=["general"], lang="all", pageno=1, safesearch=0, engineref_list=[]
        )
        for name, value in has.items():
            setattr(search, name, value)
        plugin.post_search(REQUEST, search)
        for work in search.after_close:
            work()
        return search.xoxd_local["mode"], [*asked]

    assert page(on, _xoxd_embed_tried=True, _xoxd_embedding=[1.0]) == ("block", [([1.0], None)])
    assert page(on, _xoxd_embed_tried=True, _xoxd_pending=done) == ("block", [([0.5], None)])
    # Still under way: the page goes on. No lookup, as for a site search: nothing to use.
    assert page(on, _xoxd_embed_tried=True, _xoxd_pending=late) == ("strip", [])
    assert page(on) == ("strip", [])
    # An exact hit asks for no vector. Its row has one.
    mode, ((vec, key),) = page(on, _xoxd_embed_tried=False)
    assert mode == "block" and vec is None and key == SearchParams("drywall holes", "general", "all", 1, 0).key
    assert page(config.Config(), _xoxd_embed_tried=True, _xoxd_embedding=[1.0]) == ("strip", [])
    # A search in a language that nobody has reviewed is not asked.
    monkeypatch.setattr(tool_examples, "may_open", lambda query, lang, langs: (query, lang, langs) != ("drywall holes", "all", ("en",)))
    assert page(on, _xoxd_embed_tried=True, _xoxd_embedding=[1.0]) == ("strip", [])


def test_tools_by_meaning_are_off_and_need_both_numbers_and_the_vectors(monkeypatch, tmp_path):
    assert config.Config.from_env({}).local_tool_near is False
    env = {
        "XOXD_LOCAL_TOOL_NEAR": "true",
        "XOXD_LOCAL_TOOL_FLOOR": "0.5",
        "XOXD_LOCAL_TOOL_GAP": "0.1",
    }
    cfg = config.Config.from_env(env)
    assert (cfg.local_tool_near, cfg.local_tool_floor, cfg.local_tool_gap) == (True, 0.5, 0.1)
    assert cfg.local_tool_kinds == "gentle"
    assert config.Config.from_env({**env, "XOXD_LOCAL_TOOL_KINDS": "all"}).local_tool_kinds == "all"
    assert cfg.local_tool_langs == ("en",)
    for name, bad in (("FLOOR", ""), ("GAP", ""), ("GAP", "1")):
        with pytest.raises(ValueError, match="XOXD_LOCAL_TOOL_" + name):
            config.Config.from_env({**env, "XOXD_LOCAL_TOOL_" + name: bad})
    # The process reads its settings through runtime and stops there.
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(tool_examples, "VECTORS", tmp_path / "none.vec")
    tool_examples.load.cache_clear()
    runtime.reset()
    try:
        with pytest.raises(ValueError, match="none.vec"):
            runtime.config()
        # Nor without the dangerous searches.
        monkeypatch.setattr(tool_examples, "load", lambda space: None)
        monkeypatch.setattr(tool_dangers, "VECTORS", tmp_path / "no-dangers.vec")
        tool_dangers.load.cache_clear()
        with pytest.raises(ValueError, match="no-dangers.vec"):
            runtime.config()
    finally:
        runtime.reset()


def test_the_plugin_skips_a_search_with_no_reading(monkeypatch):
    plugin = load_plugin(monkeypatch)
    search = search_for("events")
    search.xoxd_place = None  # JSON, page 2, or the visitor turned it off
    plugin.post_search(REQUEST, search)
    assert search.after_close == []


def test_one_setting_turns_it_off(monkeypatch):
    plugin = load_plugin(monkeypatch)
    for env, on in (({}, True), ({"XOXD_LOCAL": "false"}, False)):
        cfg = config.Config.from_env(env)
        monkeypatch.setattr(runtime, "config", lambda cfg=cfg: cfg)
        assert plugin.init(None) is on
    for bad in ("0", "1.5", "nan"):
        with pytest.raises(ValueError):
            config.Config.from_env({"XOXD_LOCAL_TIMEOUT": bad})


def test_the_webapp_reads_the_place_before_the_cache_and_orders_after_it():
    body = WEBAPP[WEBAPP.index("def search():") : WEBAPP.index("def search_stream():")]
    steps = [
        "if output_format == 'html' and xoxd_local_block.PLUGIN_ID in sxng_request.user_plugins:",
        "search_query.query = xoxd_place.web_query",
        "searx.search.SearchWithPlugins(search_query",
        "search_obj.xoxd_place = xoxd_place if search_query.pageno == 1 else None",
        "results = result_container.get_ordered_results()",
        "results = xoxd_places.order(results, xoxd_place)",
        "for result in results:",
        "xoxd_local = getattr(search_obj, 'xoxd_local', None)",
    ]
    at = [body.index(step) for step in steps]
    assert at == sorted(at)


# --- the page --------------------------------------------------------------------

ENV = jinja2.Environment(
    loader=jinja2.FileSystemLoader(str(SEARX / "templates")), autoescape=True, trim_blocks=True, lstrip_blocks=True
)


def html(view=None, read=None, locale="en", **extra):
    from urllib.parse import urlencode

    return ENV.get_template("simple/elements/xoxd_local.html").render(
        xoxd_local=view,
        xoxd_place_note=local_block.note(read, locale),
        selected_categories=["general"],
        current_language="auto",
        time_range="",
        url_for=lambda endpoint, **kw: f"/{endpoint}?" + urlencode({k: v for k, v in kw.items() if v is not None}),
        **extra,
    )


def test_the_block_is_a_named_region_with_escaped_text_and_no_script():
    item = dataclasses.replace(DRILL, title="<b>Drill</b>", snippet="<script>x</script>")
    page = html(build("drill", Source(drill=Answer([item], True))))
    assert '<section class="xoxd-local" id="xoxd-local" aria-labelledby="xoxd-local-title" lang="en" dir="ltr">' in page
    assert '<h2 id="xoxd-local-title">Near you in Lewiston-Auburn</h2>' in page
    assert "&lt;b&gt;Drill&lt;/b&gt;" in page and "<script" not in page and " on" + "click" not in page


def test_the_strip_links_events_and_tools():
    page = html(build("python", Source(events=Answer([SOON], True))))
    assert 'class="xoxd-local-strip"' in page and '<time datetime="2027-01-08T18:30-05:00">' in page
    assert re.search(r'href="https://greatfallstoolbus.org/tools"[^>]*>Borrow tools</a>', page)


def test_the_note_links_the_other_reading():
    la = html(read=place.read("LA events", "en"))
    assert 'href="/search?q=Los+Angeles+events&amp;categories=general&amp;language=auto">Search Los Angeles instead</a>' in la
    here = html(read=place.read("plumber", "en"))
    assert "q=plumber&amp;place=any&amp;" in here and "Search everywhere instead" in here
    assert html(read=place.read("python", "en")).strip() == ""


def test_nothing_local_leaves_no_markup():
    assert html().strip() == ""


@pytest.mark.parametrize("locale, direction", [("ar", "rtl"), ("fr", "ltr"), ("de", "ltr")])
def test_the_page_names_its_language_and_direction(locale, direction):
    view = build("python", Source(), locale=locale)
    lang = "en" if locale == "de" else locale
    assert f'lang="{lang}" dir="{direction}"' in html(view)


def test_every_string_has_six_languages_and_the_drafts_are_marked():
    for key, by in local_block.STRINGS.items():
        assert list(by) == ["en", "so", "fr", "pt", "ar", "es"] and all(by.values()), key
    assert {k for k, v in local_block.REVIEW.items() if v == "needs native review"} == {"so", "fr", "pt", "ar", "es"}


def test_the_results_page_holds_it_above_the_web_results():
    at = RESULTS.index("{% include 'simple/elements/xoxd_local.html' %}")
    # Before the sidebar, whose Wikipedia box stood over it on a phone.
    assert RESULTS.index("elements/answers.html") < at < RESULTS.index('<div id="sidebar">') < RESULTS.index('<div id="urls"')
    macro = RESULTS[RESULTS.index("macro engine_data_form") : RESULTS.index("endmacro")]
    assert 'name="place" value="any"' in macro
    assert ".xoxd-local-strip" in CSS and ".xoxd-local {" in CSS


def test_the_local_part_has_a_row_of_its_own_in_every_layout():
    assert "#xoxd-local-area {\n\tgrid-area: local;" in CSS
    areas = re.findall(r"grid-template-areas: ('corrections[^;]*);\n\tgrid-template-rows: ([^;]*);", CSS.replace("\t\t", "\t"))
    assert len(areas) == 4
    for names, rows in areas:
        names = re.findall(r"'([^']*)'", names)
        assert len(names) == len(re.findall(r"min-content|1fr", rows))
        order = [n.split()[0] for n in names]
        assert order.index("local") < order.index("urls")
        # One column: the sidebar comes after. Two: it is beside.
        assert ("sidebar" in order and order.index("local") < order.index("sidebar")) or names[order.index("local")] == "local sidebar"
        assert rows.split()[order.index("urls")] == "1fr"


def test_a_phone_wraps_the_event_title_and_shows_few_rows():
    strip = CSS[CSS.index("On a phone the strip is its name") : CSS.index("--- the pilot banner")]
    both = CSS[CSS.index(".xoxd-local-strip {\n\tdisplay: flex") : CSS.index("--- the pilot banner")]
    assert "@media (max-width: 50em)" in strip
    for cut in ("line-clamp", "ellipsis", "nowrap", "overflow: hidden"):
        assert cut not in both
    hidden = strip[strip.index(".xoxd-local-strip .xoxd-local-event ~ .xoxd-local-event") :]
    assert ".xoxd-local li:nth-child(n + 3)" in hidden[: hidden.index("display: none")]
