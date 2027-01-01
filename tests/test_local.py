# SPDX-License-Identifier: AGPL-3.0-or-later
"""The local lookup, and the three ways into it (TIN-8889).

The gftb engine, ``/widget/gftb/search`` and ``/gftb-search`` return the Tool
Bus tools. The feeds are the recorded ones of ``test_toolbus.py`` and the
pages an invented club site, so no request leaves the process.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import importlib.util
import json
import time
from pathlib import Path

import pytest
import yaml

from xoxd_search import gftb, local, local_block, place, toolbus, tool_page, widget, zone
from xoxd_search.sources import jobs

ROOT = Path(__file__).absolute().parents[1]
SEARX = ROOT / "third_party/searxng/searx"
FIXTURES = Path(__file__).with_name("fixtures")
CARDS = json.loads((FIXTURES / "toolbus-cards.json").read_text())
NOTICES = json.loads((FIXTURES / "toolbus-notices.json").read_text())
O = gftb.ORIGIN
M = "https://members.greatfallstoolbus.org"
DRILL = M + "/tools/dewalt-cordless-drill-18v"
SEWING = M + "/tools/sewing-machine"
NOW = dt.datetime(2027, 1, 1, 12, tzinfo=dt.timezone.utc).timestamp()


def feeds(cards=CARDS, notices=NOTICES, wall=lambda: NOW):
    def fetch(path, timeout, max_bytes):
        doc = cards if path == "/tools/cards.json" else notices
        return gftb.Response(200, {"content-type": "application/json"}, json.dumps(doc).encode())

    r = toolbus.FeedReader(fetch=fetch, wall=wall)
    assert r.refresh()
    return r


PAGES = gftb.Index(
    gftb.with_words(
        [
            gftb.Page(O + "/", "Great Falls Tool Bus", "", "A tool library. Borrow tools in Lewiston and Auburn."),
            gftb.Page(O + "/visit/", "Visit | Great Falls Tool Bus", "", "Thursday hours and how to borrow a drill."),
            gftb.Page(O + "/volunteer/", "Volunteer | Great Falls Tool Bus", "", "Join a repair night."),
        ]
    ),
    0.0,
)


@pytest.fixture(autouse=True)
def memory(monkeypatch):
    """This process's copies: the invented pages and the recorded feeds."""
    reader = feeds()
    site = gftb.SiteIndex(fetch=None)
    site._index = PAGES
    for thing in (reader, site):
        monkeypatch.setattr(thing, "start", lambda: None)
    monkeypatch.setattr(gftb, "INDEX", site)
    monkeypatch.setattr(toolbus, "FEEDS", reader)
    monkeypatch.setattr(local.time, "time", lambda: NOW)
    # A test that names no deadline is not about time: a busy host must not
    # decide what it finds.
    monkeypatch.setattr(local.lookup, "__defaults__", ("en", 5, 2.0))


def urls(answer):
    return [item.url for item in answer.items]


# --- lookup -------------------------------------------------------------------


@pytest.mark.parametrize(
    "query,first",
    [
        ("drill", DRILL),
        ("dril", DRILL),
        ("drils", DRILL),
        ("borow a dril", DRILL),
        ("borrow a drill near me", DRILL),
        ("where can I rent a cordless drill in Lewiston Maine", DRILL),
        ("sewng machne", SEWING),
        ("sewing machine", SEWING),
        ("tent", M + "/tools/backpacking-tent"),
        ("canning tools", M + "/tools/4-piece-canning-supply"),
        ("crockpot", None),
        ("circular saws", M + "/tools/circular-saw"),
        ("pex tool", M + "/tools/pex-expansion-tool"),
        ("laser level", M + "/tools/laser-level"),
    ],
)
def test_a_tool_query_gives_the_tool_first(query, first):
    answer = local.lookup(query)
    if first is None:
        assert not answer.strong
        return
    assert answer.strong is True
    top = answer.items[0]
    assert (top.url, top.kind, top.source) == (first, "tool", "toolbus")
    assert top.score >= local.STRONG


@pytest.mark.parametrize(
    "query",
    [
        "python tutorial",
        "apache drill",
        "drill sergeant",
        "test",
        "test results",
        "hand sanitizer",
        "machine learning",
        "metal",
        "baby names",
        "usb c",
        "blender",
        "house for rent",
        "bus schedule",
        "public library hours",
        "events this weekend",
        "boston chamber of commerce",
        "chamber music",
        "torture chamber",
        "chambers street",
        "power outage",
        "la",
        "near me",
        "help",
        "news",
        "volunteer",
        "дрель",
    ],
)
def test_an_ordinary_query_is_never_strong(query):
    answer = local.lookup(query, limit=10)
    assert answer.strong is False, answer.items
    assert all(item.score < local.STRONG for item in answer.items)


# Ordinary searches that have nothing to do with the club. Many share a word, or
# a near word, with a tool, a category, a use label or the filler list.
ORDINARY = """
land for rent|land for rent auburn|rent land|rent a band|land loan|hand|sand|band|land|and|the
router|square|level|machine|metal|dry|power|laser|pack|bag|pot|saw movie cast|router login|best wifi router
times square|square root of 2|square feet to acres|sea level rise|entry level jobs|level up|washing machine repair
machine tools|time machine|slot machine|heavy metal bands|metal prices|sheet metal screws|hand|hand foot and mouth disease
second hand clothes|dry cleaning|dry eyes|dry january|sand dunes|snow|snow day|snow tires|power bank|power of attorney
director|deflector|protector|scanning tools|planning tools|build tools|visual studio build tools|free tools|what is a tool
seo tools|tool band|rent a car|car rental|car loan|auto loan|student loan|home equity loan|apartments for rent|loan calculator
yard sale|kitchen cabinets|bike trails|camp counselor jobs|play store|cook county|how to sew a button|hiking trails
slaw|shaw|trent|tenet|stent|dill|wench|slander|defector|saner|adam sandler|sandler|drill down meaning|fire drill|pot roast|crock|baby|baby shower|carpenter
backpacking europe|laser eye surgery|karaoke songs|palm beach|palm oil|knee pain|frame|circular economy|hacksaw ridge
weather|youtube|translate|recipes for dinner|income tax calculator|who won the game|cheap flights|minecraft
help us|photo tools|help tools|open source|4 piece|1 4|18v
swing rental|rent a swing|borrow a swing|rent a cord|cord rental|borrow a cord|crocs rental|rent crocs|borrow crocs
loan pack|supply loan|level loan|pot loan|square loan|rent baby|rent a car near me|piece rental|sand rental|snow rental
""".replace("\n", "|").strip("|").split("|")

# Tools the club does not list today. Their words reach further into ordinary
# searches than those of the recorded list.
MORE_TOOLS = [
    ("Bike pump", "Bike and auto", "ride", "For home or car use. Fits any car tire."),
    ("Car jack", "Bike and auto", "ride", "Lifts a car at home."),
    ("Leaf blower", "Garden and yard", "grow", "For a yard or an apartment lot."),
    ("Pressure canner", "Kitchen and canning", "cook", "Cans food safely."),
    ("Wire stripper", "Electronics", "build", ""),
    ("Hand plane", "Hand tools", "build", "For students and land work."),
    ("Wrench set", "Hand tools", "build", ""),
    ("Camp stove", "Other", "camp", "Cooks at camp."),
]


@pytest.fixture
def longer_list(monkeypatch):
    rows = [
        {"slug": f"more-{i}", "name": name, "categoryLabel": category, "use": use, "description": text, "availability": None}
        for i, (name, category, use, text) in enumerate(MORE_TOOLS)
    ]
    monkeypatch.setattr(toolbus, "FEEDS", feeds(cards={"tools": CARDS["tools"] + rows}))


def test_there_are_enough_ordinary_searches():
    assert len(set(ORDINARY)) >= 60


@pytest.mark.parametrize("query", dict.fromkeys(ORDINARY))
def test_a_search_for_something_else_is_never_strong(query, longer_list):
    answer = local.lookup(query, limit=50)
    assert answer.strong is False, [i for i in answer.items if i.score >= local.STRONG]


@pytest.mark.parametrize("query", ["land for rent", "land for rent auburn", "rent land", "rent a band", "land loan", "hand", "sand"])
def test_a_joining_word_in_a_label_matches_nothing(query):
    """ "and" of "Build and fix" is not in the index. Each of these gave 23 of
    the 25 tools through it."""
    answer = local.lookup(query, limit=50)
    assert not answer.strong
    names = {i.title for i in answer.items if i.kind == "tool"}
    assert names <= {"Hand saw", "Palm sander", "Power Sander", "Sewing machine"}
    for word in toolbus.match.JOINING_WORDS:
        assert word not in toolbus.FEEDS.current.tools and word not in toolbus.FEEDS.current.notices


@pytest.mark.parametrize(
    "query,title",
    [
        ("borrow a router", '1/4" Trimmer Router'),
        ("rent a laser level", "Laser Level"),
        ("borrow a level near me", "Laser Level"),
        ("borrow a square", "Carpenter square"),
        ("borrow a dewalt", "DeWalt Cordless Drill (18v)"),
        ("carpenter square", "Carpenter square"),
        ("dry bag", "Dry bag"),
        ("dry bags", "Dry bag"),
        ("hand saw", "Hand saw"),
        ("metal detector", "Metal Detector"),
        ("metal detector rental", "Metal Detector"),
        ("karaoke machine", "Karaoke machine"),
        ("crock pot", "Crock pot"),
        ("trimmer router", '1/4" Trimmer Router'),
        ("power tools", "DeWalt Cordless Drill (18v)"),
        ("power sander", "Power Sander"),
        ("snowshoes", "Snowshoes"),
        ("rent a tent", "Backpacking Tent"),
        ("rent a dril", "DeWalt Cordless Drill (18v)"),
        ("sewng machne rental", "Sewing machine"),
        ("borow a sewng machne", "Sewing machine"),
        ("borrow a crock pot", "Crock pot"),
        ("borrow a leaf blower", "Leaf blower"),
        ("bike pump", "Bike pump"),
        ("car jack", "Car jack"),
    ],
)
def test_a_general_word_is_strong_in_a_tools_own_name_or_when_it_asks_to_borrow(query, title, longer_list):
    answer = local.lookup(query)
    assert answer.strong and answer.items[0].title == title


def test_a_tool_named_by_one_general_word_answers_to_it(monkeypatch):
    row = {"slug": "router", "name": "Router"}
    monkeypatch.setattr(toolbus, "FEEDS", feeds(cards={"tools": [row]}))
    assert local.lookup("router").strong and not local.lookup("router login").strong


@pytest.mark.parametrize(
    "query",
    ["python tutorial", "test results", "usb c", "blender", "bus schedule", "baby names", "events this weekend", "near me", "la"],
)
def test_chance_matches_are_not_listed(query):
    assert [i for i in local.lookup(query, limit=10).items if i.kind == "tool" and i.url != M + "/tools/baby-carrier-pack"] == []


@pytest.mark.parametrize("query", ["borrow tools", "tool library", "tool bus", "tools to borrow near me", "Great Falls Tool Bus"])
def test_a_query_for_any_tool_gives_the_tools_page(query):
    answer = local.lookup(query)
    assert answer.strong and answer.items[0].url == M + "/tools"
    assert answer.items[0].snippet == "25 tools on the Great Falls Tool Bus Tools page."


def test_an_item_says_what_it_is_and_whether_it_is_in():
    sewing = local.lookup("sewing machine").items[0]
    assert sewing.title == "Sewing machine"
    assert sewing.snippet.startswith(
        "Tool to borrow from the Great Falls Tool Bus. Available. Sewing and textiles. A Singer Heavy Duty"
    )
    assert len(sewing.snippet) <= gftb.SNIPPET_CHARS and sewing.snippet.endswith("...")
    assert (sewing.place, sewing.starts_at, sewing.ends_at) == (None, None, None)


def test_an_old_copy_does_not_say_available(monkeypatch):
    monkeypatch.setattr(local.time, "time", lambda: NOW + 2 * toolbus.AVAILABILITY_SECONDS)
    assert "Available" not in local.lookup("drill").items[0].snippet


def test_notices_and_events_are_found_until_their_day(monkeypatch):
    answer = local.lookup("photograph tools")
    (found,) = [i for i in answer.items if i.kind == "notice"]
    assert answer.strong and found.title == "Help us photograph the tools" and "@" not in found.snippet
    row = {
        **NOTICES["notices"][0],
        "title": "Repair night",
        "event": {"start": "2027-01-04T23:00:00.000Z", "end": None, "place": "The bus", "calendarUrl": "x"},
    }
    monkeypatch.setattr(toolbus, "FEEDS", feeds(notices={"notices": [row]}))
    event = local.lookup("repair night").items[0]
    assert (event.kind, event.place) == ("event", "The bus")
    assert event.starts_at == dt.datetime(2027, 1, 4, 23, tzinfo=dt.timezone.utc)
    assert event.snippet.startswith("Event from the Great Falls Tool Bus. Monday, January 4, 6:00 PM. The bus. 23 of")
    monkeypatch.setattr(local.time, "time", lambda: NOW + 30 * 86400)
    assert not [i for i in local.lookup("repair night").items if i.kind == "event"]


@pytest.mark.parametrize(
    "start,end,want",
    [
        ("2027-01-04T23:00:00Z", "2027-01-05T01:30:00Z", "Monday, January 4, 6:00 PM to 8:30 PM"),
        ("2027-01-05T04:00:00Z", "2027-01-05T06:00:00Z", "Monday, January 4, 11:00 PM to Tuesday, January 5, 1:00 AM"),
        ("2027-07-04T16:00:00Z", None, "Sunday, July 4, 12:00 PM"),
        ("2027-01-04T23:00:00Z", "2027-01-04T22:00:00Z", "Monday, January 4, 6:00 PM"),
    ],
)
def test_an_event_says_its_day_time_and_place_in_the_widget_too(start, end, want):
    row = {
        **NOTICES["notices"][0],
        "title": "Repair night",
        "body": "Bring a lamp.",
        "event": {"start": start, "end": end, "place": "Library, 12 Oak Street"},
    }
    got = json.loads(widget.search_reply("repair night", "", "", None, feeds(notices={"notices": [row]}).current)[1])
    (event,) = [r for r in got["results"] if r["kind"] == "event"]
    assert event["content"] == f"Event from the Great Falls Tool Bus. {want}. Library, 12 Oak Street. Bring a lamp."


def test_a_time_with_no_zone_data_is_an_error_and_never_a_wrong_hour():
    """A fixed offset once stood in for a missing zone: January was right and
    July an hour off. The zone is real here, or nothing of this file runs."""
    hours = [dt.datetime(2027, month, 4, 16, tzinfo=dt.timezone.utc).astimezone(zone.EASTERN).hour for month in (1, 7)]
    assert hours == [11, 12] and toolbus.ZONE is zone.EASTERN and zone.EASTERN.key == "America/New_York"
    with pytest.raises(RuntimeError, match="no time zone data for Nowhere/Here"):
        zone.load("Nowhere/Here")


def test_the_zone_is_read_in_one_module_only():
    for path in sorted((ROOT / "xoxd_search").rglob("*.py")):
        text = path.read_text()
        if path.name != "zone.py":
            assert "zoneinfo" not in text and "timedelta(hours=-" not in text, path


def test_a_long_list_cannot_hold_a_search_past_its_time():
    """200 tools, 40 words each, 12 words asked: the reader's case. The clock
    here moves on every look, so the test does not depend on the machine."""
    rows = [
        {"slug": f"t-{i}", "name": f"Widget{i} drill", "description": " ".join(f"wo{i}rd{j}ing" for j in range(40))}
        for i in range(200)
    ]
    index = feeds(cards={"tools": rows}).current.tools
    looks = []

    class Clock:
        @staticmethod
        def monotonic():
            looks.append(1)
            return float(len(looks))

    real, toolbus.match.time = toolbus.match.time, Clock
    try:
        hits = index.search("drill", ["drill"], until=300.0)
    finally:
        toolbus.match.time = real
    # Names are read first, so the tools are found although time ran out.
    assert len(looks) == 300 < len(index._postings) and len(hits) == 200
    assert index.search("drill", ["drill"], until=0.0) == []


def test_every_way_in_gives_the_matcher_its_time(monkeypatch):
    seen = []
    search = toolbus.match.Index.search

    def spy(self, raw, tokens=None, until=None):
        seen.append(until - local.time.monotonic())
        return search(self, raw, tokens, until)

    monkeypatch.setattr(toolbus.match.Index, "search", spy)
    local.lookup("drill")
    local.lookup("drill", deadline_s=0.05)
    widget.search_reply("drill", "", "", PAGES)
    assert len(seen) == 6 and all(left <= local.MATCH_SECONDS for left in seen)
    assert all(left <= 0.025 for left in seen[2:4])


def test_pages_come_back_and_stay_weak_unless_the_club_is_named():
    hours = local.lookup("thursday hours")
    assert urls(hours) == [O + "/visit/"] and hours.items[0].kind == "page" and not hours.strong
    named = [i for i in local.lookup("tool library").items if i.kind == "page"]
    assert named and all(i.score >= local.STRONG for i in named)


def test_the_bounds_of_a_lookup():
    for query in ("", "   ", None):
        assert local.lookup(query) == local.LocalAnswer([], False)
    assert local.lookup("saw", limit=0).items == []
    assert len(local.lookup("saw", limit=2).items) == 2
    assert len(local.lookup("saw", limit=10**6).items) <= local.MAX_LIMIT
    assert local.lookup("drill " + "x" * 5000).items
    assert local.lookup("drill", deadline_s=0).items == []


def test_every_score_is_in_range_and_the_list_is_sorted():
    for query in ("drill", "saw", "power tools", "tool library", "borrow", "photograph the tools"):
        scores = [i.score for i in local.lookup(query, limit=50).items]
        assert scores == sorted(scores, reverse=True) and all(0 <= s <= 1 for s in scores), query


def test_before_the_first_read_nothing_is_known(monkeypatch):
    monkeypatch.setattr(gftb, "INDEX", gftb.SiteIndex(fetch=None))
    monkeypatch.setattr(toolbus, "FEEDS", toolbus.FeedReader(fetch=None))
    for query in ("drill", "borrow tools"):
        assert local.lookup(query) == local.LocalAnswer([], False)


# --- providers ------------------------------------------------------------------


def _extra(query, lang, limit, deadline_s):
    assert 0 < deadline_s <= 2.0 and lang == "so"
    return [
        local.LocalItem("dla", "event", "Art walk", "https://example.org/walk", score=0.9),
        local.LocalItem("dla", "tool", "Same address", DRILL, score=0.1),
    ]


def _broken(query, lang, limit, deadline_s):
    raise RuntimeError("words of the visitor")


def test_a_second_provider_joins_by_one_name_and_a_broken_one_is_left_out(monkeypatch, caplog):
    monkeypatch.setattr(local, "_load", {"m": local.memory_items, "b": _broken, "x": _extra}.__getitem__)
    monkeypatch.setattr(local, "PROVIDERS", ["b", "gone", "m", "x"])
    answer = local.lookup("drill", "so", 10)
    assert {"https://example.org/walk", DRILL} <= set(urls(answer))
    assert urls(answer).count(DRILL) == 1
    assert next(i for i in answer.items if i.url == DRILL).title.startswith("DeWalt")
    assert answer.missed == ("b", "gone")
    assert "RuntimeError" in caplog.text and "visitor" not in caplog.text and "drill" not in caplog.text


def test_an_incomplete_provider_gives_what_it_has(monkeypatch):
    def half(query, lang, limit, deadline_s):
        raise local.Incomplete([local.LocalItem("dla", "event", "Art walk", "https://example.org/walk", score=0.9)])

    monkeypatch.setattr(local, "_load", {"h": half, "m": local.memory_items}.__getitem__)
    monkeypatch.setattr(local, "PROVIDERS", ["h", "m"])
    answer = local.lookup("drill", limit=10)
    assert "https://example.org/walk" in urls(answer) and DRILL in urls(answer) and answer.missed == ("h",)


def test_a_provider_with_no_time_left_is_missed():
    assert local.lookup("drill", deadline_s=0).missed == tuple(local.PROVIDERS)


def test_each_provider_has_a_share_of_the_time_and_memory_is_first(monkeypatch):
    got = []

    def takes(seconds):
        def provider(query, lang, limit, deadline_s):
            got.append(deadline_s)
            time.sleep(seconds(deadline_s))
            return []

        return provider

    assert local.PROVIDERS[0] == "xoxd_search.local:memory_items"
    for first, second in ((lambda s: 0, (0.7, 0.81)), (lambda s: s, (0.2, 0.33))):
        got.clear()
        monkeypatch.setattr(local, "_load", {"m": takes(first), "x": takes(lambda s: s)}.__getitem__)
        monkeypatch.setattr(local, "PROVIDERS", ["m", "x"])
        started = time.monotonic()
        local.lookup("drill", deadline_s=1.0)
        assert time.monotonic() - started < 1.0  # some of it is kept back
        assert 0.4 < got[0] <= 0.48 and second[0] < got[1] <= second[1]


@pytest.mark.parametrize("query", ["chamber of commerce", "chambr of comerce", "LA metro chamber", "chamber", "chamber events", "Lewiston chamber"])
def test_the_chamber_is_one_plain_link(query):
    (item,) = [i for i in local.lookup(query).items if i.source == "la-metro-chamber"]
    assert (item.title, item.url) == ("LA Metropolitan Chamber of Commerce", "https://lametrochamber.com/")
    assert item.score >= local.STRONG and item.snippet == "" and item.starts_at is None


@pytest.mark.parametrize("query", ["cut plywood", "what do I need to cut plywood", "something to cut plywood"])
def test_a_job_finds_its_tools_in_memory_and_none_is_strong(query):
    answer = local.lookup(query, limit=10)
    assert {"Circular Saw", "Hand saw"} <= {i.title for i in answer.items if i.kind == "tool"} and not answer.strong


def shown(query, lang="en"):
    """The tools of the block, by their own name or by a job."""
    read = place.read(query, lang)
    now = dt.datetime.fromtimestamp(NOW, dt.timezone.utc)
    items = local_block.chosen(local.lookup(read.local_query, read.local_lang, 10), read, now)
    return [i.title for i in items if i.kind == "tool"]


def test_what_main_answered_before_the_phrases_is_answered_alike():
    """``answered.jsonl`` holds each row of the older sets that showed a tool at
    d1ea23e0, and the tools it showed."""
    rows = [json.loads(line) for line in Path(__file__).with_name("relevance").joinpath("answered.jsonl").read_text().splitlines()]
    rows = [row for row in rows if "tools" in row]
    assert len(rows) == 70 and {row["q"]: shown(row["q"], row["lang"]) for row in rows} == {row["q"]: row["tools"] for row in rows}


@pytest.mark.parametrize("query", ["help me hang a shelf", "i need help cutting wood", "help with cutting plywood", "help fix ripped jeans"])
def test_help_alone_closes_nothing(query):
    assert shown(query) == shown(query.replace("i need help ", "").replace("help with ", "").replace("help me ", "").replace("help ", "")) != []


def test_no_tool_shows_for_a_person_in_trouble_or_an_unsafe_job():
    rows = [json.loads(line) for line in Path(__file__).with_name("relevance").joinpath("shut.jsonl").read_text().splitlines()]
    assert {row["q"]: shown(row["q"], row["lang"]) for row in rows if shown(row["q"], row["lang"])} == {}
    assert shown("drill") and shown("hand saw") and shown("my hand saw") and not shown("bleeding hand saw")


def test_the_rows_of_the_author_find_their_tools_and_the_traps_none():
    """A right tool or none. The other needs are known misses."""
    rows = [json.loads(line) for line in Path(__file__).with_name("relevance").joinpath("named.jsonl").read_text().splitlines()]
    got = {row["q"]: shown(row["q"]) for row in rows}
    assert {row["q"]: got[row["q"]] for row in rows if not row["local"] and got[row["q"]]} == {}
    right = [any(row["words"][0] in tool.casefold() for tool in got[row["q"]]) for row in rows if row["local"]]
    assert len(right) == 65 and sum(right) == 44 == sum(bool(got[row["q"]]) for row in rows if row["local"])


def test_the_club_search_keeps_its_tool_beside_a_sore_knee_or_a_dull_saw():
    """The reader's lines. The first two gave a tool there before the rule for a
    person in trouble, and still do."""
    def titles(query):
        return [i.title for i in local.club_items(query, 8, None, toolbus.FEEDS.current, NOW) if i.kind == "tool"]

    assert "Knee Pads" in titles("knee pads for sore knees") and "Hand saw" in titles("my hand saw is dull")
    for query in ("my leg saw please", "my eye drill please", "cut my hand saw", "sawed my hand", "backpacking tent to live in"):
        assert titles(query) == [], query


def test_the_rule_for_trouble_runs_once_for_a_search_of_many_links(monkeypatch):
    asked = []
    for module in (local, jobs):
        monkeypatch.setattr(module, "in_trouble", lambda query: bool(asked.append(query)))
    local.club_items("need a drill " + "to for " * 26, 8, None, toolbus.FEEDS.current, NOW)
    assert len(asked) == 1


def test_club_items_gives_a_person_in_trouble_no_tool():
    """The widget, the page of the club, the engine and its bang all read these."""
    feeds = toolbus.FEEDS.current
    page = {"url": toolbus.TOOLS_PAGE, "title": "Tools", "content": "need a tent"}
    assert local._lists_tools(page["url"]) and local._lists_tools(toolbus.TOOLS_PAGE + "/tent?x=1")
    assert not local._lists_tools(toolbus.ORIGIN + "/toolshed")
    for query in ("homeless need a tent", "i cut my hand with a saw", "bleeding hand saw", "no home borrow a tool"):
        assert [i for i in local.club_items(query, 8, None, feeds, NOW) if i.kind == "tool"] == []
        status, body, _ = widget.search_reply(query, "", "", None, feeds)
        assert status == 200 and json.loads(body) == {"query": query, "ready": False, "results": []}
    assert [i for i in local.club_items("need a tent", 8, None, feeds, NOW) if i.kind == "tool"]


def test_another_name_finds_its_tools_in_the_order_of_the_list():
    answer = local.lookup("power saw", limit=10)
    tools = [i.title for i in answer.items if i.kind == "tool" and i.score == 0.45]
    assert tools[0] == "Circular Saw" and {"Jigsaw", "Sawzall"} <= set(tools) and not answer.strong
    assert len({i.url for i in answer.items}) == len(answer.items)


def test_the_registered_names_load():
    for name in local.PROVIDERS:
        assert callable(local._load(name))
    assert [f.name for f in dataclasses.fields(local.LocalItem)] == [
        "source", "kind", "title", "url", "snippet", "place", "starts_at", "ends_at", "score",
    ]  # fmt: skip


# --- the three ways in ------------------------------------------------------------


@pytest.mark.parametrize("query,first", [("drill", DRILL), ("dril", DRILL), ("borow a dril", DRILL), ("sewng machne", SEWING)])
def test_the_engine_and_the_widget_give_the_tool_first(query, first):
    spec = importlib.util.spec_from_file_location("engine_gftb_local", SEARX / "engines/gftb.py")
    engine = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(engine)
    results = engine.search(query, {})
    assert results[0]["url"] == first and set(results[0]) == {"url", "title", "content"}
    status, body, _ = widget.search_reply(query, "", "", PAGES)
    doc = json.loads(body)
    assert status == 200 and doc["ready"] is True
    assert doc["results"][0]["url"] == first and doc["results"][0]["kind"] == "tool"
    assert [r["url"] for r in doc["results"]] == [r["url"] for r in results]


def test_a_tool_is_in_the_reply_before_the_pages_are_read():
    doc = json.loads(widget.search_reply("drill", "", "", None)[1])
    assert doc["ready"] is False and doc["results"][0]["url"] == DRILL


def test_a_page_and_a_tool_share_one_reply():
    doc = json.loads(widget.search_reply("borrow a drill", "", "", PAGES)[1])
    assert [r["kind"] for r in doc["results"]][:2] == ["tool", "page"]


def test_a_link_off_the_public_pages_never_reaches_a_reply():
    bad = toolbus.Tool("Drill", M + "/admin/drill")
    poisoned = toolbus.Feeds(tools=toolbus.match.Index([toolbus._tool_entry(bad)]))
    assert json.loads(widget.search_reply("drill", "", "", None, poisoned)[1])["results"] == []


def test_the_page_says_it_lists_tools():
    words = " ".join(tool_page.WORDS.values()) + " ".join(widget.DEMO_WORDS.values())
    assert "does not" not in tool_page.WORDS["tools"] and "no tool" not in words
    assert "tools to borrow" in tool_page.WORDS["scope"]


def test_gftb_stays_off_in_the_general_search():
    engines = yaml.safe_load((SEARX / "settings.yml").read_text())["engines"]
    assert next(e for e in engines if e["name"] == "gftb")["disabled"] is True
